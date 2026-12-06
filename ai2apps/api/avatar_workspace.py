"""Mounted avatar workspace routes and revocable read-only local output."""
from __future__ import annotations
import asyncio
import time
import html
from contextlib import suppress
from fastapi import Depends,File,Form,HTTPException,UploadFile,Request,WebSocket,WebSocketDisconnect
from fastapi.responses import Response,StreamingResponse,HTMLResponse
from pydantic import BaseModel,ConfigDict,Field
from ai2apps.avatar.bundle import AvatarBundleError,MAX_BUNDLE_BYTES,MEDIA_TYPE
from ai2apps.avatar.workspace import BUILD_CAPABILITY,LIVE_CAPABILITY,authorize,catalog,workspace
from ai2apps.identity import RequestPrincipal
from ai2apps.studio import StudioCapabilityBroker,StudioCapabilityError
from ai2apps.studio.repository import StudioRepositoryError
from ai2apps.video.tasks import VideoGenerationError

class BuildRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    modelId:str=Field(min_length=1,max_length=255)
class GestureRequest(BuildRequest):
    action:str=Field(min_length=1,max_length=30)
    idempotencyKey:str=Field(min_length=1,max_length=128)
class GesturePlaybackRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    assetId:str=Field(min_length=1,max_length=100)
    gestureId:str=Field(min_length=1,max_length=100)

class RenameRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    name:str=Field(min_length=1,max_length=120)
    expectedRevision:int=Field(ge=1)

class PreviewRequest(BuildRequest):
    assetId:str
    idempotencyKey:str=Field(min_length=1,max_length=128)
    expression:str='neutral'
    intensity:float=.6
    blink:bool=True
    nod:bool=True

class PreviewControlRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    channel:str
    values:dict

class LiveRequest(BuildRequest):
    assetId:str=Field(min_length=1,max_length=100)
    idempotencyKey:str=Field(min_length=1,max_length=128)
    driver:str='idle'
    background:str='green'
    fps:int=30
    refinerId:str|None=None
    bufferMs:int=500
    syncAudio:bool=True
    speechNod:bool=False
    mouthSmoothing:str|None=None
    canvas:str|None=None
    backgroundId:str|None=None
    expression:str='neutral'
    intensity:float=.6


def register_avatar_workspace_routes(router,manager,principal_dependency,capability_error):
    def scoped(studio_id,mount_id,principal,capability=BUILD_CAPABILITY):
        runtime,_=manager();broker=StudioCapabilityBroker(runtime)
        mounted,scope=authorize(broker,studio_id,mount_id,principal,capability)
        return broker,workspace(runtime),mounted,scope
    def fail(error):
        if isinstance(error,StudioCapabilityError):return capability_error(error)
        if isinstance(error,(StudioRepositoryError,VideoGenerationError)):return HTTPException(error.status_code,{'code':error.code,'message':str(error)})
        return HTTPException(422,{'code':'avatar_bundle_invalid','message':str(error)})
    prefix='/{studio_id}/mini-app-mounts/{mount_id}/avatar/workspace'
    errors=(StudioCapabilityError,StudioRepositoryError,AvatarBundleError,VideoGenerationError)

    @router.get(prefix)
    def state(studio_id:str,mount_id:str,principal:RequestPrincipal=principal_dependency):
        try:
            broker,service,_,scope=scoped(studio_id,mount_id,principal)
            from ai2apps.avatar.providers import mouth_refiners
            refiners=[{'id':m.id,'label':m.display_name,'liveAudio':m.metadata.get('live_fragmented_output') is True} for m in mouth_refiners(broker.runtime) if not m.metadata.get('source_video_refiner') and 25 in m.video_capabilities['geometry']['framespersecond']]
            return {'refiners':refiners,'providers':catalog(broker)['items'],'assets':service.repository.assets(scope),'sessions':service.repository.sessions(scope)}
        except errors as error:raise fail(error) from error

    @router.post(prefix+'/assets')
    async def draft(studio_id:str,mount_id:str,name:str=Form(...,min_length=1,max_length=120),
                    idempotency_key:str=Form(...,min_length=1,max_length=128),file:UploadFile=File(...),
                    kind:str=Form('photo'),principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal)
            limit=MAX_BUNDLE_BYTES if kind=='bundle' else 20*1024*1024
            data=await file.read(limit+1)
            if len(data)>limit:raise HTTPException(413,'Avatar input exceeds size limit')
            if kind=='photo':return await asyncio.to_thread(service.draft,scope,name=name,image=data,key=idempotency_key)
            if kind=='bundle':return await asyncio.to_thread(service.import_asset,scope,name=name,data=data,key=idempotency_key)
            raise HTTPException(422,'Unknown avatar input type')
        except errors as error:raise fail(error) from error
        finally:await file.close()

    @router.post(prefix+'/assets/{asset_id}/copy-photo')
    async def copy_photo(studio_id:str,mount_id:str,asset_id:str,idempotency_key:str=Form(...),principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal)
            original=service.repository.asset(scope,asset_id)
            data=(service.repository.directory(scope,asset_id)/'portrait.png').read_bytes()
            return await asyncio.to_thread(service.draft,scope,name=original['name'][:110]+' · 新版本',image=data,key=idempotency_key)
        except errors as error:raise fail(error) from error

    @router.post(prefix+'/assets/{asset_id}/build')
    async def build(studio_id:str,mount_id:str,asset_id:str,body:BuildRequest,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,mounted,scope=scoped(studio_id,mount_id,principal)
            return service.build(scope,principal,mounted,asset_id,body.modelId)
        except errors as error:raise fail(error) from error

    @router.patch(prefix+'/assets/{asset_id}')
    def rename(studio_id:str,mount_id:str,asset_id:str,body:RenameRequest,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal)
            return service.repository.rename(scope,asset_id,body.name,body.expectedRevision)
        except errors as error:raise fail(error) from error

    @router.post(prefix+'/previews')
    async def preview_start(studio_id:str,mount_id:str,body:PreviewRequest,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal,LIVE_CAPABILITY)
            return service.start_preview(scope,principal,asset_id=body.assetId,model_id=body.modelId,key=body.idempotencyKey,
                controls=body.model_dump(include={'expression','intensity','blink','nod'}))
        except errors as error:raise fail(error) from error

    @router.post(prefix+'/previews/{session_id}/control')
    async def preview_control(studio_id:str,mount_id:str,session_id:str,body:PreviewControlRequest,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal,LIVE_CAPABILITY)
            return await service.preview_control(scope,session_id,body.channel,body.values)
        except errors as error:raise fail(error) from error

    @router.post(prefix+'/previews/{session_id}/stop')
    async def preview_stop(studio_id:str,mount_id:str,session_id:str,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal,LIVE_CAPABILITY)
            session=service.repository.session(scope,session_id)
            if not session or not session['settings'].get('preview'):raise HTTPException(404,'Preview not found')
            return await service.stop_live(scope,session_id)
        except errors as error:raise fail(error) from error

    @router.delete(prefix+'/assets/{asset_id}')
    async def delete(studio_id:str,mount_id:str,asset_id:str,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal)
            return await service.delete(scope,asset_id)
        except errors as error:raise fail(error) from error

    @router.post(prefix+'/assets/{asset_id}/backgrounds')
    async def background_upload(studio_id:str,mount_id:str,asset_id:str,file:UploadFile=File(...),principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal,LIVE_CAPABILITY)
            service.repository.asset(scope,asset_id)
            data=await file.read(200*1024*1024+1)
            if not data or len(data)>200*1024*1024:raise HTTPException(413,'Background must be between 1 byte and 200 MiB')
            from ai2apps.avatar.presentation import save_background
            return await save_background(service,scope,asset_id,data,file.filename or 'Background')
        except errors as error:raise fail(error) from error
        finally:await file.close()

    @router.post(prefix+'/audio')
    async def save_audio(studio_id:str,mount_id:str,file:UploadFile=File(...),principal:RequestPrincipal=principal_dependency):
        from ai2apps.audio_codecs import AudioCodecError
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal)
            data=await file.read(100*1024*1024+1)
            return await service.save_audio(scope,data,file.filename,file.content_type)
        except errors as error:raise fail(error) from error
        except AudioCodecError as error:raise HTTPException(422,str(error)) from error
        finally:await file.close()
    @router.get(prefix+'/audio/{audio_id}')
    def read_audio(studio_id:str,mount_id:str,audio_id:str,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal)
            metadata,data=service.audio(scope,audio_id)
            return Response(data,media_type='audio/wav',headers={'Cache-Control':'no-store'})
        except errors as error:raise fail(error) from error

    @router.post(prefix+'/videos')
    async def generate_video(studio_id:str,mount_id:str,asset_id:str=Form(...),model_id:str=Form(...),refiner_id:str=Form(...),
        idempotency_key:str=Form(...),background:str=Form('white'),framing:str=Form('auto'),expression:str=Form('neutral'),intensity:float=Form(.6),blink:bool=Form(True),nod:bool=Form(True),audio_id:str|None=Form(None),audio:UploadFile|None=File(None),principal:RequestPrincipal=principal_dependency):
        from ai2apps.audio_codecs import AudioCodecError
        from ai2apps.video.tasks import VideoGenerationError
        try:
            _,service,mounted,scope=scoped(studio_id,mount_id,principal)
            if audio_id and audio:raise HTTPException(422,'Choose a saved audio draft or upload a file')
            if audio_id:
                metadata,data=service.audio(scope,audio_id);filename=metadata['name'];media_type='audio/wav'
            elif audio:
                data=await audio.read(100*1024*1024+1);filename=audio.filename;media_type=audio.content_type
            else:raise HTTPException(422,'Choose driving audio')
            if len(data)>100*1024*1024:raise HTTPException(413,'Audio exceeds size limit')
            return await service.generate_video(scope,principal,mounted,asset_id=asset_id,model_id=model_id,refiner_id=refiner_id,audio=data,
                filename=filename,media_type=media_type,key=idempotency_key,background=background,framing=framing,expression=expression,intensity=intensity,blink=blink,nod=nod)
        except errors as error:raise fail(error) from error
        except (AudioCodecError,VideoGenerationError) as error:raise HTTPException(getattr(error,'status_code',422),str(error)) from error
        finally:
            if audio:await audio.close()

    @router.post(prefix+'/sessions')
    async def start_live(studio_id:str,mount_id:str,body:LiveRequest,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal,LIVE_CAPABILITY)
            return service.start_live(scope,principal,asset_id=body.assetId,model_id=body.modelId,key=body.idempotencyKey,
                settings={**{k:v for k,v in {'canvas':body.canvas,'mouthSmoothing':body.mouthSmoothing,'backgroundId':body.backgroundId}.items() if v is not None},'driver':body.driver,'background':body.background,'fps':body.fps,**({'refinerId':body.refinerId,'bufferMs':body.bufferMs,'syncAudio':body.syncAudio,'speechNod':body.speechNod,'expression':body.expression,'intensity':body.intensity} if body.driver in {'audio','phonetic'} else {})})
        except errors as error:raise fail(error) from error

    @router.get(prefix+'/sessions/{session_id}/input-status')
    def input_status(studio_id:str,mount_id:str,session_id:str,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal,LIVE_CAPABILITY)
            session=service.repository.session(scope,session_id)
            if session is None:raise HTTPException(404,'Live session not found')
            if session['settings'].get('preview'):raise HTTPException(409,'Muted preview does not accept microphone input')
            state=service.live.get(session_id)
            result={'ready':bool(state and state.get('audioReady')),'chunkMs':20 if session['settings']['driver']=='phonetic' else 2000,'status':session['status'],'error':session.get('error')}
            if result['ready'] and session['settings']['driver']=='phonetic':
                result['inputKey']=state.setdefault('inputKey',__import__('secrets').token_urlsafe(32))
            return result
        except errors as error:raise fail(error) from error

    @router.websocket('/avatar-input/{session_id}/stream')
    async def microphone_stream(socket:WebSocket,session_id:str,key:str):
        # Authenticated mounted input-status issues a session-only input key.
        # Never reuse the read-only OBS output key or a Worker credential.
        runtime,_=manager();service=getattr(runtime,'avatar_workspace',None)
        state=service.live.get(session_id) if service else None
        origin=socket.headers.get('origin','')
        from urllib.parse import urlsplit
        valid_origin=urlsplit(origin).netloc==socket.headers.get('host') and urlsplit(origin).scheme in {'http','https'}
        if socket.client is None or socket.client.host not in {'127.0.0.1','::1'} or not valid_origin or not state or not isinstance(key,str) or not state.get('inputKey') or not __import__('secrets').compare_digest(key,state['inputKey']) or state.get('inputConnected'):
            await socket.close(code=1008);return
        pipeline=state.get('pipeline')
        if not getattr(pipeline,'realtime',False):await socket.close(code=1008);return
        state['inputConnected']=True;state['inputKey']=None
        await socket.accept()
        try:
            while not pipeline.closed and service.live.get(session_id) is state:
                data=await asyncio.wait_for(socket.receive_bytes(),5)
                if len(data)!=688:raise ValueError('Invalid realtime input packet')
                sequence=int.from_bytes(data[:4],'little')
                result=await pipeline.push(sequence,data[4:])
                await socket.send_json(result)
        except (WebSocketDisconnect,asyncio.TimeoutError,ValueError,StudioRepositoryError):
            pass
        finally:
            state['inputKey']=None
            await service.stop_live(pipeline.scope,session_id)
            with suppress(Exception):await socket.close()

    @router.post(prefix+'/sessions/{session_id}/audio')
    async def live_audio(studio_id:str,mount_id:str,session_id:str,sequence:int=Form(...),audio:UploadFile=File(...),principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal,LIVE_CAPABILITY)
            session=service.repository.session(scope,session_id)
            if session is None:raise HTTPException(404,'Live session not found')
            if session['settings'].get('preview'):raise HTTPException(409,'Muted preview does not accept microphone input')
            state=service.live.get(session_id)
            if state is None or 'pipeline' not in state:raise HTTPException(409,'Audio live session is not running')
            data=await audio.read(70001)
            result=state['pipeline'].push(sequence,data)
            return await result if __import__('inspect').isawaitable(result) else result
        except errors as error:raise fail(error) from error
        finally:await audio.close()

    @router.post(prefix+'/sessions/{session_id}/stop')
    async def stop_live(studio_id:str,mount_id:str,session_id:str,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal,LIVE_CAPABILITY)
            return await service.stop_live(scope,session_id)
        except errors as error:raise fail(error) from error

    @router.get(prefix+'/gesture-models')
    def gesture_models(studio_id:str,mount_id:str,principal:RequestPrincipal=principal_dependency):
        try:
            broker,_,_,_=scoped(studio_id,mount_id,principal,'video.generation')
            from ai2apps.avatar.gestures import model_catalog,ACTIONS
            return {'items':model_catalog(broker.runtime,principal.actor_user_id),'actions':[{'id':k,'label':v[0]} for k,v in ACTIONS.items()]}
        except errors as error:raise fail(error) from error

    @router.get(prefix+'/assets/{asset_id}/gestures')
    def gestures(studio_id:str,mount_id:str,asset_id:str,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal)
            from ai2apps.avatar.gestures import items
            from ai2apps.studio.avatar import reconcile_outputs
            reconcile_outputs(service.runtime,service.runtime_studio(),scope)
            return {'items':items(service,scope,asset_id)}
        except errors as error:raise fail(error) from error

    @router.post(prefix+'/assets/{asset_id}/gestures')
    async def gesture_generate(studio_id:str,mount_id:str,asset_id:str,body:GestureRequest,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,mounted,scope=scoped(studio_id,mount_id,principal,'video.generation')
            from ai2apps.avatar.gestures import generate
            return await generate(service,scope,principal,mounted,asset_id=asset_id,model_id=body.modelId,action=body.action,key=body.idempotencyKey)
        except errors as error:raise fail(error) from error

    @router.post(prefix+'/assets/{asset_id}/gestures/{gesture_id}/{action}')
    async def gesture_material(studio_id:str,mount_id:str,asset_id:str,gesture_id:str,action:str,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal)
            from ai2apps.avatar.gestures import root_for,record,save,prepare
            asset,root=root_for(service,scope,asset_id);path,value=record(root,gesture_id)
            if action=='prepare':
                lock=service.video_locks.setdefault(service.repository._scope(scope),asyncio.Lock())
                async with lock:return await prepare(service,scope,asset_id,gesture_id)
            if action=='accept':
                if value['status']!='prepared' or value['assetRevision']!=asset['revision']:raise HTTPException(409,'Prepare and preview this gesture first')
                value['accepted']=True;save(path,value);return value
            raise HTTPException(404,'Unknown gesture action')
        except errors as error:raise fail(error) from error

    @router.post(prefix+'/sessions/{session_id}/gesture')
    async def gesture_play(studio_id:str,mount_id:str,session_id:str,body:GesturePlaybackRequest,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal,LIVE_CAPABILITY)
            session=service.repository.session(scope,session_id);live=service.live.get(session_id)
            if session is None or session['assetId']!=body.assetId or live is None:raise HTTPException(404,'Live session not found')
            if session['settings']['driver']!='phonetic':raise HTTPException(409,'Choose fast realtime mouth for body gestures')
            from ai2apps.avatar.gestures import root_for,record,Player
            asset,root=root_for(service,scope,body.assetId);path,value=record(root,body.gestureId)
            if not value['accepted'] or value['status']!='prepared' or value['assetRevision']!=asset['revision']:raise HTTPException(409,'Prepare and confirm this gesture first')
            if live.get('gesture') and not live['gesture'].closed:raise HTTPException(409,'Wait for the current gesture to finish')
            live['gesture']=Player(path.parent,root.parent/'asset.avatar',session['settings']['background']);live['gestureError']=None
            return {'status':'playing','gestureId':body.gestureId}
        except errors as error:raise fail(error) from error

    @router.get(prefix+'/web-renderer')
    def web_renderer(studio_id:str,mount_id:str,principal:RequestPrincipal=principal_dependency):
        from pathlib import Path
        try:
            _,_,mounted,_=scoped(studio_id,mount_id,principal)
            if mounted.declaration.get('id')!='ai2apps.avatar.gaussian3d':
                raise HTTPException(403,'Gaussian workspace required')
            page=Path(__file__).parents[1]/'web/static/vendor/lam-webrender/dock.html'
            return HTMLResponse(page.read_text(),headers={'Cache-Control':'no-store','Content-Security-Policy':
                "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; style-src 'unsafe-inline'; connect-src 'self' blob:; img-src blob: data:; worker-src blob:; frame-ancestors 'self'; base-uri 'none'"})
        except errors as error:raise fail(error) from error

    @router.get(prefix+'/assets/{asset_id}/web/rig.zip')
    def web_rig(studio_id:str,mount_id:str,asset_id:str,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,mounted,scope=scoped(studio_id,mount_id,principal)
            if mounted.declaration.get('id') != 'ai2apps.avatar.gaussian3d':
                raise HTTPException(403,'Gaussian workspace required')
            asset=service.repository.asset(scope,asset_id)
            if asset['status']!='ready':
                raise HTTPException(409,'Avatar is not ready')
            from ai2apps.avatar.web_render import render_bundle
            data=render_bundle(service.repository.directory(scope,asset_id))
            return Response(data,media_type='application/zip',headers={'Cache-Control':'private, no-store'})
        except errors as error:raise fail(error) from error
        except (ValueError,KeyError) as error:raise HTTPException(422,'Unsupported Gaussian avatar geometry') from error

    @router.get(prefix+'/assets/{asset_id}/{resource}')
    def image(studio_id:str,mount_id:str,asset_id:str,resource:str,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal)
            service.repository.asset(scope,asset_id)
            if resource not in {'portrait','preview'}:raise HTTPException(404,'Unknown avatar resource')
            path=service.repository.directory(scope,asset_id)/(resource+'.png')
            if not path.is_file():raise HTTPException(404,'Avatar preview unavailable')
            if resource=='preview':
                from ai2apps.avatar.preview_image import framed_preview
                data=framed_preview(path.parent)
            else:data=path.read_bytes()
            return Response(data,media_type='image/png',headers={'Cache-Control':'no-store'})
        except errors as error:raise fail(error) from error

    @router.get(prefix+'/devices')
    async def device_status(studio_id:str,mount_id:str,principal:RequestPrincipal=principal_dependency):
        try:
            scoped(studio_id,mount_id,principal,LIVE_CAPABILITY)
            from ai2apps.avatar.native_devices import status
            return await status()
        except errors as error:raise fail(error) from error

    @router.post(prefix+'/devices/setup')
    async def device_setup(studio_id:str,mount_id:str,principal:RequestPrincipal=principal_dependency):
        try:
            scoped(studio_id,mount_id,principal,LIVE_CAPABILITY)
            from ai2apps.avatar.native_devices import setup
            return await setup(principal.actor_user_id)
        except errors as error:raise fail(error) from error

    @router.post(prefix+'/sessions/{session_id}/devices/{action}')
    async def device_output(studio_id:str,mount_id:str,session_id:str,action:str,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal,LIVE_CAPABILITY)
            if service.repository.session(scope,session_id) is None:raise HTTPException(404,'Live session not found')
            live=service.live.get(session_id)
            if live is None:raise HTTPException(409,'Live session not active')
            if action not in {'start','stop'}:raise HTTPException(404,'Unknown device operation')
            lock=live.setdefault('nativeLock',asyncio.Lock())
            async with lock:
                output=live.get('nativeOutput')
                if action=='stop':
                    if output:await output.close()
                    return {'status':'stopped'}
                if output and not output.closed:return output.snapshot()
                from ai2apps.avatar.native_devices import NativeOutput
                output=NativeOutput(service.repository.session(scope,session_id),live)
                result=await output.start()
                if service.live.get(session_id) is not live or not live.get('key'):
                    await output.close();raise HTTPException(409,'Live session stopped during device startup')
                live['nativeOutput']=output
                return result
        except errors as error:raise fail(error) from error

    @router.get(prefix+'/sessions/{session_id}/{resource}')
    def live_resource(studio_id:str,mount_id:str,session_id:str,resource:str,principal:RequestPrincipal=principal_dependency):
        try:
            _,service,_,scope=scoped(studio_id,mount_id,principal,LIVE_CAPABILITY)
            session=service.repository.session(scope,session_id)
            if session is None:raise HTTPException(404,'Live session not found')
            live=service.live.get(session_id)
            if not live:raise HTTPException(409,'Live session is not running')
            if resource=='frame':
                if session['settings'].get('preview'):live['pipeline'].touched=time.monotonic()
                if not live['frame']:raise HTTPException(409,'Waiting for the first frame')
                return Response(live['frame'],media_type='image/jpeg',headers={'Cache-Control':'no-store','X-Frame-Index':str(live['index'])})
            if resource=='output':return {'audio':'pipeline' in live and live['pipeline'].session['settings'].get('syncAudio',True),'path':f'/v1/platform/studios/avatar-output/{session_id}/view?key={live["key"]}&clean=1'}
            raise HTTPException(404,'Unknown live resource')
        except errors as error:raise fail(error) from error

    @router.get('/avatar-live-sessions')
    def active_live(surface:str='',principal:RequestPrincipal=principal_dependency):
        runtime,_=manager();service=getattr(runtime,'avatar_workspace',None)
        scope={'actor_id':principal.actor_user_id,'installation_id':principal.installation_id}
        if service is None:return {'items':[]}
        now=time.monotonic();headers=getattr(service,'native_header_presence',{})
        identity=(principal.actor_user_id,principal.installation_id)
        if surface=='native-header':headers[identity]=now;service.native_header_presence=headers
        items=[]
        for session in service.repository.sessions(scope):
            if session['status'] not in {'starting','running','stopping'}:continue
            live=service.live.get(session['id'],{});output=live.get('nativeOutput')
            items.append({**session,'nativeOutput':output.snapshot() if output else None})
        return {'items':items,**({'nativeHeader':True} if now-headers.get(identity,-100)<3 else {})}

    @router.post('/avatar-live-sessions/{session_id}/stop')
    async def shell_stop(session_id:str,principal:RequestPrincipal=principal_dependency):
        runtime,_=manager();service=getattr(runtime,'avatar_workspace',None)
        if service is None:raise HTTPException(404,'Live session not found')
        try:return await service.stop_live({'actor_id':principal.actor_user_id,'installation_id':principal.installation_id},session_id)
        except errors as error:raise fail(error) from error

    @router.get('/avatar-assets/{asset_id}/download')
    def download(asset_id:str,principal:RequestPrincipal=principal_dependency):
        runtime,_=manager();service=workspace(runtime);scope={'actor_id':principal.actor_user_id,'installation_id':principal.installation_id}
        try:
            asset=service.repository.asset(scope,asset_id)
            if asset['status']!='ready':raise HTTPException(409,'Avatar asset is not ready')
            return Response((service.repository.directory(scope,asset_id)/'asset.avatar').read_bytes(),media_type=MEDIA_TYPE,
                headers={'Content-Disposition':'attachment; filename="avatar.avatar"','Cache-Control':'no-store'})
        except errors as error:raise fail(error) from error

    def output_state(request,session_id,key):
        # An OBS address is a read-only, ephemeral local capability. It never
        # contains a Worker credential and is revoked when this session stops.
        if request.client is None or request.client.host not in {'127.0.0.1','::1'}:raise HTTPException(403,'Local output only')
        runtime,_=manager();service=getattr(runtime,'avatar_workspace',None)
        live=service.live.get(session_id) if service else None
        if not live or not isinstance(key,str) or not live['key'] or not __import__('secrets').compare_digest(key,live['key']):raise HTTPException(404,'Output is not available')
        return service,live

    @router.get('/avatar-output/{session_id}/manifest')
    def audio_manifest(request:Request,session_id:str,key:str):
        _,live=output_state(request,session_id,key)
        if 'pipeline' not in live:raise HTTPException(409,'This output has no audio')
        if getattr(live['pipeline'],'realtime',False):return {'transport':'pcm-jpeg-v1','bufferMs':live['pipeline'].session['settings']['bufferMs'],'syncAudio':live['pipeline'].session['settings'].get('syncAudio',True),'latencyMs':live['latencyMs']}
        return {'ready':live['ready'],'first':min(live['segments'],default=0),'latencyMs':live['latencyMs'],'processingMs':live.get('processingMs',0),'bufferMs':live['pipeline'].session['settings']['bufferMs']}

    @router.get('/avatar-output/{session_id}/stream')
    def realtime_stream(request:Request,session_id:str,key:str):
        _,live=output_state(request,session_id,key)
        pipeline=live.get('pipeline')
        if not getattr(pipeline,'realtime',False):raise HTTPException(409,'Realtime output is unavailable')
        from ai2apps.avatar.wire import MEDIA_TYPE as REALTIME_MEDIA_TYPE
        return StreamingResponse(pipeline.output(request.is_disconnected),media_type=REALTIME_MEDIA_TYPE,headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff','Content-Encoding':'identity','X-Accel-Buffering':'no'})

    @router.get('/avatar-output/{session_id}/segments/{sequence}')
    def audio_segment(request:Request,session_id:str,sequence:int,key:str):
        _,live=output_state(request,session_id,key)
        data=live.get('segments',{}).get(sequence)
        if data is None:raise HTTPException(404,'Segment is not available')
        return Response(data,media_type='video/mp4',headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})

    @router.get('/avatar-output/{session_id}/view')
    def view(request:Request,session_id:str,key:str):
        _,live=output_state(request,session_id,key)
        if getattr(live.get('pipeline'),'realtime',False):
            return HTMLResponse('<!doctype html><html><head><meta name="viewport" content="width=device-width"><title>AI2Apps Avatar Realtime</title><style>html,body{margin:0;height:100%;background:#00ff00;color:white}canvas{width:100%;height:100%;object-fit:contain}aside{position:fixed;bottom:10px;left:10px;font:12px system-ui;background:#0009;padding:8px}button{padding:8px}</style></head><body><canvas></canvas><aside><button>启用声音 / Enable audio</button><span role="status">等待实时音画 / Waiting for realtime output</span></aside><script src="/admin/static/js/avatar_realtime_player.js"></script></body></html>',headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer','Content-Security-Policy':"default-src 'none'; script-src 'self'; connect-src 'self'; img-src blob:; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors *"})
        if 'pipeline' in live:
            return HTMLResponse('<!doctype html><html><head><meta name="viewport" content="width=device-width"><title>AI2Apps Avatar Live</title><style>html,body{margin:0;height:100%;background:#000;color:white}video{width:100%;height:100%;object-fit:contain}aside{position:fixed;bottom:10px;left:10px;font:12px system-ui;background:#0009;padding:8px}button{padding:8px}</style></head><body><video autoplay playsinline></video><aside><button>启用声音 / Enable audio</button><span role="status">等待音视频 / Buffering…</span></aside><script src="/admin/static/js/avatar_live_player.js"></script></body></html>',headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer','Content-Security-Policy':"default-src 'none'; script-src 'self'; connect-src 'self'; media-src blob:; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors *"})
        source=html.escape(f'/v1/platform/studios/avatar-output/{session_id}/frames?key={key}',quote=True)
        return HTMLResponse('<!doctype html><html><head><title>AI2Apps Avatar Output</title><style>html,body{margin:0;width:100%;height:100%;background:#00ff00}img{width:100%;height:100%;object-fit:contain}</style></head><body><img alt="Live avatar output" src="'+source+'"></body></html>',
            headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer','Content-Security-Policy':"default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors *"})

    @router.get('/avatar-output/{session_id}/frames')
    async def output_frames(request:Request,session_id:str,key:str):
        service,live=output_state(request,session_id,key)
        async def generate():
            previous=-1
            while service.live.get(session_id) is live and live['key']:
                if await request.is_disconnected():break
                if live['frame'] is not None and live['index']!=previous:
                    image=live['frame'];previous=live['index']
                    yield b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: '+str(len(image)).encode()+b'\r\n\r\n'+image+b'\r\n'
                with suppress(asyncio.TimeoutError):await asyncio.wait_for(live['event'].wait(),timeout=1)
        return StreamingResponse(generate(),media_type='multipart/x-mixed-replace; boundary=frame',headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})
