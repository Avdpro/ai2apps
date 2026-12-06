"""Host-owned avatar construction and live sessions for Studio Mini-Apps."""
from __future__ import annotations
import asyncio
import hashlib
import io
import logging
import json
import secrets
import shutil
import time
import threading
from contextlib import suppress
from pathlib import Path

from ai2apps.avatar.bundle import MAX_BUNDLE_BYTES, MEDIA_TYPE, validate_bundle
from ai2apps.avatar.repository import AvatarRepository
from ai2apps.http_streaming import close_stream
from ai2apps.model_invocation import ModelInvocationContext
from ai2apps.model_providers import list_package_models
from ai2apps.studio.avatar import VIDEO_STUDIO_ID
from ai2apps.studio.repository import StudioRepositoryError

logging.getLogger(__name__).info('Avatar Workspace live presentation v1 loaded from %s', __file__)

BUILD_CAPABILITY='avatar.asset_creation'
LIVE_CAPABILITY='avatar.live'
PROVIDER_SCHEMA='ai2apps.avatar-provider/v1'
LIVE_BOUNDARY=b'ai2apps-avatar-frame'
MAX_FRAME=2*1024*1024
_WORKSPACE_LOCK=threading.RLock()


def providers(runtime,operation):
    return tuple(model for model in list_package_models(runtime)
        if model.model_type=='avatar' and operation in model.capabilities
        and model.metadata.get('avatar',{}).get('schema')==PROVIDER_SCHEMA)


def catalog(broker):
    items=[]
    for model in providers(broker.runtime,'avatar_reconstruction')+providers(broker.runtime,'avatar_live')+providers(broker.runtime,'avatar_animation'):
        if any(x['id']==model.id for x in items):continue
        contract=model.metadata['avatar']
        items.append({'id':model.id,'label':model.display_name,
            'ready':broker._model_stack_ready(broker.runtime,model),
            'reconstruction':'avatar_reconstruction' in model.capabilities,
            'animation':'avatar_animation' in model.capabilities,'live':'avatar_live' in model.capabilities,'drivers':contract.get('drivers',[]),
            'liveComposition':contract.get('live_composition') is True,'mouthSmoothing':contract.get('mouth_smoothing',[]),'speechNod':contract.get('speech_nod') is True,'realtimeAudio':contract.get('realtime_audio'),'audioPipeline':contract.get('host_audio_pipeline',False),'realtimeControls':contract.get('realtime_controls'),'animationControls':contract.get('animation_controls',[]),'outputs':contract.get('outputs',[]),'assetKinds':contract.get('asset_kinds',[])})
    return {'items':items,'assetSchema':'ai2apps.avatar-asset/v1'}


def authorize(broker,studio_id,mount_id,principal,capability=BUILD_CAPABILITY):
    mounted=broker.mounted_mini_app(studio_id,mount_id,principal=principal)
    from ai2apps.studio.capability_broker import StudioCapabilityError
    if studio_id not in {VIDEO_STUDIO_ID,'ai2apps.imagine-studio'} or 'avatar.workspace' not in mounted.capabilities:
        raise StudioCapabilityError('capability_not_declared','Gaussian avatar workspace is not declared',status_code=403)
    instance=(mounted.mount.get('context') or {}).get('studioInstanceId')
    if not isinstance(instance,str) or not instance:
        raise StudioCapabilityError('studio_output_scope_missing','Studio output scope is unavailable',status_code=409)
    scope=dict(actor_id=principal.actor_user_id,installation_id=principal.installation_id,app_instance_id=instance,studio_id=studio_id)
    if capability not in mounted.capabilities:
        from ai2apps.studio.capability_broker import StudioCapabilityError
        raise StudioCapabilityError('capability_not_declared','Avatar capability is not declared',status_code=403)
    return mounted,scope


async def frames(chunks):
    """Bounded binary MJPEG framing; one JPEG, sequence and PTS per frame."""
    buffer=bytearray();previous=-1;previous_pts=-1
    async for chunk in chunks:
        buffer.extend(chunk)
        if len(buffer)>MAX_FRAME+8192:raise ValueError('Avatar stream frame exceeds limit')
        while True:
            header_end=buffer.find(b'\r\n\r\n')
            if header_end<0:
                if len(buffer)>4096:raise ValueError('Avatar stream header exceeds limit')
                break
            header=bytes(buffer[:header_end]).split(b'\r\n')
            if header[0]!=b'--'+LIVE_BOUNDARY:raise ValueError('Invalid avatar stream boundary')
            fields={}
            for line in header[1:]:
                key,sep,value=line.partition(b':')
                key=key.strip().lower()
                if not sep or key in fields:raise ValueError('Invalid avatar frame header')
                fields[key]=value.strip()
            try:
                size=int(fields[b'content-length']);index=int(fields[b'x-frame-index']);pts=int(fields[b'x-pts-us'])
            except (ValueError,KeyError) as error:raise ValueError('Missing avatar frame geometry') from error
            if fields.get(b'content-type') not in {b'image/jpeg',b'image/png'} or not 1<=size<=MAX_FRAME or index<=previous or pts<0 or pts<previous_pts:raise ValueError('Invalid avatar frame order')
            end=header_end+4+size
            if len(buffer)<end+2:break
            image=bytes(buffer[header_end+4:end])
            if buffer[end:end+2]!=b'\r\n' or not ((fields[b'content-type']==b'image/jpeg' and image.startswith(b'\xff\xd8') and image.endswith(b'\xff\xd9')) or (fields[b'content-type']==b'image/png' and image.startswith(b'\x89PNG\r\n\x1a\n') and image.endswith(b'IEND\xaeB`\x82'))):raise ValueError('Invalid avatar JPEG')
            del buffer[:end+2];previous=index;previous_pts=pts
            yield index,pts,image
    if buffer and bytes(buffer)!=b'--'+LIVE_BOUNDARY+b'--\r\n':raise ValueError('Truncated avatar stream')


class AvatarWorkspace:
    def __init__(self,runtime):
        self.runtime=runtime
        self.repository=AvatarRepository(runtime.database,runtime.config.paths.artifacts_path/'avatar-assets')
        self.repository.recover()
        shutil.rmtree(self.repository.root/'live-audio',ignore_errors=True)
        self.tasks={};self.live={};self.video_locks={}
        self._recover_asset_runs();self._recover_video_runs()
    def _recover_asset_runs(self):
        with self.runtime.database.transaction() as db:
            rows=db.execute("SELECT r.id,r.actor_id,r.installation_id,r.app_instance_id,r.studio_id FROM studio_runs r JOIN avatar_assets a ON json_extract(r.input_json,'$.assetId')=a.id AND r.actor_id=a.actor_id AND r.installation_id=a.installation_id WHERE json_extract(r.input_json,'$.avatarOperation')='asset_reconstruction' AND r.status IN ('queued','running') AND a.status='interrupted'").fetchall()
        for row in rows:
            self.runtime_studio().update_run(row['id'],**{k:row[k] for k in ['actor_id','installation_id','app_instance_id','studio_id']},status='failed',progress=0,detail='Host restarted; continue reconstruction explicitly',error={'code':'host_restarted','message':'Reconstruction interrupted by Host restart'})
    def _recover_video_runs(self):
        with self.runtime.database.transaction() as db:
            rows=db.execute("SELECT id,actor_id,installation_id,app_instance_id,studio_id FROM studio_runs WHERE json_extract(input_json,'$.avatarOperation')='asset_video_preparation' AND status IN ('queued','running')").fetchall()
        for row in rows:
            self.runtime_studio().update_run(row['id'],**{k:row[k] for k in ['actor_id','installation_id','app_instance_id','studio_id']},status='failed',progress=0,detail='Host restarted; retry explicitly',error={'code':'host_restarted','message':'Video preparation interrupted; inputs retained'})
    def _context(self,principal,scope,identifier):
        return ModelInvocationContext.from_principal(principal,session_id=identifier,
            app_instance_id=scope['app_instance_id'],consumer_app_id=scope['studio_id'])
    def _provider(self,model_id,operation):
        model=next((m for m in providers(self.runtime,operation) if m.id==model_id),None)
        if model is None or not model.checkpoint_ready:
            raise StudioRepositoryError('avatar_provider_not_ready','Configure the selected avatar provider first',status_code=409)
        return model
    @staticmethod
    def _png(data):
        from PIL import Image,ImageOps
        if not data or len(data)>20*1024*1024:raise StudioRepositoryError('avatar_image_invalid','Portrait must be under 20 MiB')
        try:
            with Image.open(io.BytesIO(data)) as image:
                if image.format not in {'PNG','JPEG','WEBP'} or image.width*image.height>16_000_000:raise ValueError('Unsupported portrait')
                image=ImageOps.exif_transpose(image).convert('RGB');image.load()
                out=io.BytesIO();image.save(out,format='PNG');return out.getvalue()
        except (ValueError,OSError,Image.DecompressionBombError) as error:raise StudioRepositoryError('avatar_image_invalid','Cannot decode portrait') from error
    def draft(self,scope,*,name,image,key):
        png=self._png(image)
        fingerprint=hashlib.sha256(png+name.encode()).hexdigest()
        asset,created=self.repository.create(scope,name=name,model_id='',key=key,fingerprint=fingerprint)
        if created:
            directory=self.repository.directory(scope,asset['id']);directory.mkdir(parents=True,mode=0o700)
            source=directory/'portrait.png';source.write_bytes(png)
        return asset
    def import_asset(self,scope,*,name,data,key):
        metadata,files=validate_bundle(data)
        asset,created=self.repository.create(scope,name=name,model_id=metadata['modelId'],key=key,fingerprint=metadata['sha256'])
        if created:
            directory=self.repository.directory(scope,asset['id']);directory.mkdir(parents=True,mode=0o700)
            for file in ['portrait.png','preview.png']:(directory/file).write_bytes(files[file])
            (directory/'asset.avatar').write_bytes(data)
            asset=self.repository.update(scope,asset['id'],status='ready',metadata=metadata)
        return asset
    def build(self,scope,principal,mounted,identifier,model_id):
        self._provider(model_id,'avatar_reconstruction')
        if not (self.repository.directory(scope,identifier)/'portrait.png').is_file():raise StudioRepositoryError('avatar_photo_not_ready','The portrait is not saved yet',status_code=409)
        if any(s['status'] in {'starting','running','stopping'} for s in self.repository.sessions(scope)):raise StudioRepositoryError('avatar_live_active','Stop live output before reconstructing another avatar',status_code=409)
        if self.repository.admit_build(scope,identifier,model_id):
            task=asyncio.create_task(self._build(scope,principal,mounted,identifier,model_id))
            self.tasks[identifier]=task;task.add_done_callback(lambda _:self.tasks.pop(identifier,None))
        return self.repository.asset(scope,identifier)
    async def _build(self,scope,principal,mounted,identifier,model_id):
        directory=self.repository.directory(scope,identifier);target=directory/'building.avatar'
        run=None
        try:
            run=self.runtime_studio().create_run(**scope,mini_app_id=mounted.declaration['id'],
                mini_app_version=mounted.declaration['version'],placement='inline',title='数字人资产',
                step_label='重建数字人',input_data={'avatarOperation':'asset_reconstruction','assetId':identifier,'modelId':model_id})
            self.repository.update(scope,identifier,status='creating')
            await self.runtime.model_invocations.invoke_background_to_file(model_id,'avatar_reconstruction',
                {'schema':'ai2apps.avatar-reconstruction/v1'},target,
                files={'image':('portrait.png',directory/'portrait.png','image/png')},
                request_id=identifier,context=self._context(principal,scope,identifier))
            if target.stat().st_size>MAX_BUNDLE_BYTES:raise ValueError('Avatar output exceeds size limit')
            data=target.read_bytes();metadata,files=await asyncio.to_thread(validate_bundle,data)
            if metadata['modelId']!=model_id:raise ValueError('Avatar output model does not match request')
            (directory/'preview.png').write_bytes(files['preview.png'])
            target.replace(directory/'asset.avatar')
            # Asset storage is independent of shared-output retention/deletion.
            self.runtime_studio().create_artifact(run['id'],**scope,kind='file',name='avatar.avatar',media_type=MEDIA_TYPE,
                preview_url='',download_url=f'/v1/platform/studios/avatar-assets/{identifier}/download',source_id=identifier,
                metadata={'avatarAssetId':identifier,'format':'ai2apps.avatar-asset/v1'})
            self.repository.update(scope,identifier,status='ready',metadata=metadata)
            self.runtime_studio().update_run(run['id'],**scope,status='succeeded',progress=100,detail='数字人资产已保存')
        except asyncio.CancelledError:
            self.repository.update(scope,identifier,status='cancelled')
            if run:self.runtime_studio().update_run(run['id'],**scope,status='cancelled',progress=0,detail='已取消')
            raise
        except Exception:
            logging.getLogger(__name__).exception('Avatar reconstruction failed (%s)',identifier)
            error={'code':'avatar_reconstruction_failed','message':'Avatar reconstruction failed; inspect the model service status'}
            self.repository.update(scope,identifier,status='failed',error=error)
            if run:self.runtime_studio().update_run(run['id'],**scope,status='failed',progress=0,detail=error['message'],error=error)
        finally:target.unlink(missing_ok=True)
    def runtime_studio(self):
        from ai2apps.studio.repository import StudioRepository
        return StudioRepository(self.runtime.database)
    def _audio_directory(self,scope,identifier):
        if not isinstance(identifier,str) or not identifier.startswith('avaudio_') or len(identifier)!=40 or any(c not in '0123456789abcdef' for c in identifier[8:]):raise StudioRepositoryError('avatar_audio_not_found','Audio draft not found',status_code=404)
        owner=hashlib.sha256(json.dumps(self.repository._scope(scope)).encode()).hexdigest()
        return self.repository.root/'audio-drafts'/owner/identifier
    async def save_audio(self,scope,data,filename,media_type):
        from ai2apps.audio_codecs import decode_audio_to_wav,infer_audio_format
        import wave
        if not data or len(data)>100*1024*1024:raise StudioRepositoryError('avatar_audio_invalid','Choose audio up to 100 MiB')
        wav=await asyncio.to_thread(decode_audio_to_wav,data,input_format=infer_audio_format(filename,media_type),sample_rate=16000,max_duration_seconds=60)
        with wave.open(io.BytesIO(wav),'rb') as audio:duration=audio.getnframes()/audio.getframerate()
        if duration<.2:raise StudioRepositoryError('avatar_audio_invalid','Audio must be at least 0.2 seconds')
        identifier='avaudio_'+hashlib.sha256(wav).hexdigest()[:32];directory=self._audio_directory(scope,identifier);directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        metadata={'id':identifier,'name':Path(filename or 'speech').stem[:120]+'.wav','mediaType':'audio/wav','duration':duration,'bytes':len(wav)}
        temporary=directory/'audio.tmp';temporary.write_bytes(wav);temporary.replace(directory/'audio.wav')
        (directory/'metadata.json').write_text(json.dumps(metadata));return metadata
    def audio(self,scope,identifier):
        directory=self._audio_directory(scope,identifier)
        if not (directory/'metadata.json').is_file() or not (directory/'audio.wav').is_file():raise StudioRepositoryError('avatar_audio_not_found','Audio draft not found',status_code=404)
        return json.loads((directory/'metadata.json').read_text()),(directory/'audio.wav').read_bytes()

    async def generate_video(self,scope,principal,mounted,*,asset_id,model_id,refiner_id,audio,filename,media_type,key,background,framing='auto',expression='neutral',intensity=.6,blink=True,nod=True):
        from ai2apps.model_worker.avatar import normalize_avatar_controls
        from ai2apps.model_worker.protocol import ModelWorkerError
        try:controls=normalize_avatar_controls(dict(expression=expression,intensity=intensity,blink=blink,nod=nod))
        except ModelWorkerError as error:raise StudioRepositoryError('avatar_input_invalid',str(error)) from error
        from ai2apps.studio.avatar import _job
        asset=self.repository.asset(scope,asset_id)
        if asset['status']!='ready':raise StudioRepositoryError('avatar_not_ready','Select a saved avatar first',status_code=409)
        if framing=='auto':framing='body' if asset['metadata'].get('hasBody') else 'head'
        if framing not in {'head','body'} or (framing=='body' and not asset['metadata'].get('hasBody')):raise StudioRepositoryError('avatar_body_missing','This avatar does not contain a body layer')
        if not isinstance(key,str) or not 1<=len(key)<=128 or not audio or len(audio)>100*1024*1024 or background not in {'green','white','black'}:raise StudioRepositoryError('avatar_input_invalid','Invalid avatar video inputs')
        renderer=self._provider(model_id,'avatar_animation')
        supports_controls='expression' in getattr(renderer,'metadata',{}).get('avatar',{}).get('animation_controls',[])
        if not supports_controls and expression!='neutral':raise StudioRepositoryError('avatar_controls_unavailable','Configure an avatar renderer with expression controls',status_code=409)
        identity=hashlib.sha256(json.dumps([*self.repository._scope(scope),key],separators=(',',':')).encode()).hexdigest()
        fingerprint=hashlib.sha256(audio+json.dumps([asset_id,asset['revision'],model_id,refiner_id,background,framing,filename,media_type,controls],separators=(',',':')).encode()).hexdigest()
        repository=self.runtime_studio()
        with self.runtime.database.transaction(write=True) as db:
            existing=db.execute("SELECT id,input_json FROM studio_runs WHERE actor_id=? AND installation_id=? AND json_extract(input_json,'$.avatarRequestId')=?",(scope['actor_id'],scope['installation_id'],identity)).fetchone()
            if existing:
                data=json.loads(existing['input_json'])
                if data.get('requestFingerprint')!=fingerprint:raise StudioRepositoryError('avatar_idempotency_conflict','Request key belongs to another video',status_code=409)
                return _job(repository.get_run(existing['id'],**scope))
            active=db.execute("SELECT count(*) FROM studio_runs WHERE actor_id=? AND installation_id=? AND json_extract(input_json,'$.avatarOperation')='asset_video_preparation' AND status IN ('queued','running')",self.repository._scope(scope)).fetchone()[0]
            if active>=2:raise StudioRepositoryError('avatar_queue_full','Wait for an existing avatar video task',status_code=429)
            run_id=repository.insert_run(db,**scope,mini_app_id=mounted.declaration['id'],mini_app_version=mounted.declaration['version'],placement='inline',title=asset['name'],step_label='数字人渲染与口型对齐',input_data={'avatarOperation':'asset_video_preparation','assetId':asset_id,'assetRevision':asset['revision'],'avatarRequestId':identity,'requestFingerprint':fingerprint,'modelId':refiner_id,'rendererModelId':model_id,'framing':framing,**controls})
        root=self.repository.root/'video-preparation'/identity
        try:
            root.mkdir(parents=True,exist_ok=True,mode=0o700)
            (root/'speech-input').write_bytes(audio);shutil.copy2(self.repository.directory(scope,asset_id)/'asset.avatar',root/'asset.avatar')
            settings={'asset_id':asset_id,'model_id':model_id,'refiner_id':refiner_id,'filename':filename,'media_type':media_type,'key':key,'background':background,'framing':framing,**controls}
            (root/'pending.json').write_text(json.dumps(settings))
        except Exception:
            repository.update_run(run_id,**scope,status='failed',progress=0,detail='Cannot save video inputs');raise
        async def execute():
            try:
                repository.update_run(run_id,**scope,status='running',progress=5,detail='准备已保存的数字人')
                await self._prepare_and_enqueue_video(scope,principal,mounted,**settings,audio=(root/'speech-input').read_bytes(),prepared_run_id=run_id)
            except asyncio.CancelledError:
                repository.update_run(run_id,**scope,status='cancelled',progress=0,detail='已停止数字人视频生成');raise
            except Exception as error:
                repository.update_run(run_id,**scope,status='failed',progress=0,detail=str(error)[:300],error={'code':getattr(error,'code','avatar_video_failed'),'message':str(error)[:300]})
            finally:self.tasks.pop(run_id,None)
        task=asyncio.create_task(execute());self.tasks[run_id]=task
        return _job(repository.get_run(run_id,**scope))
    async def cancel_video(self,scope,run_id):
        run=self.runtime_studio().get_run(run_id,**scope)
        task=self.tasks.get(run_id)
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):await task
            current=self.runtime_studio().get_run(run_id,**scope)
            if current['status'] not in {'cancelled','failed','succeeded','expired'} and not current['input'].get('videoTaskId'):self.runtime_studio().update_run(run_id,**scope,status='cancelled',progress=0,detail='已停止')
        else:
            video_id=run['input'].get('videoTaskId')
            if video_id:await self.runtime.video_tasks.cancel(video_id,actor_id=scope['actor_id'])
            elif run['status'] not in {'cancelled','failed','succeeded','expired'}:self.runtime_studio().update_run(run_id,**scope,status='cancelled',progress=0,detail='已停止')
        return self.runtime_studio().get_run(run_id,**scope)
    async def retry_video(self,scope,principal,mounted,run):
        from uuid import uuid4
        root=self.repository.root/'video-preparation'/run['input']['avatarRequestId']
        settings=json.loads((root/'pending.json').read_text());settings['key']=uuid4().hex
        return await self.generate_video(scope,principal,mounted,**settings,audio=(root/'speech-input').read_bytes())

    async def _prepare_and_enqueue_video(self,scope,principal,mounted,*,asset_id,model_id,refiner_id,audio,filename,media_type,key,background,framing="head",prepared_run_id=None,expression="neutral",intensity=.6,blink=True,nod=True):
        """Render a cached Gaussian asset, then enqueue the existing lip-sync task.

        A stable, owner-scoped preparation folder makes retries reuse identical
        source bytes. The existing video queue supplies durable idempotency and
        owns inference, cancellation, artifacts and shared Output.
        """
        from ai2apps.model_worker.avatar import normalize_avatar_controls
        controls=normalize_avatar_controls(dict(expression=expression,intensity=intensity,blink=blink,nod=nod))
        import wave
        from ai2apps.audio_codecs import decode_audio_to_wav,infer_audio_format
        from ai2apps.avatar.providers import mouth_refiners,refiner_frame_rates
        from ai2apps.studio.avatar import _job,reconcile_outputs
        if not isinstance(key,str) or not 1<=len(key)<=128 or background not in {'green','white','black'}:
            raise StudioRepositoryError('avatar_input_invalid','Invalid avatar video settings')
        asset=self.repository.asset(scope,asset_id)
        if asset['status']!='ready':raise StudioRepositoryError('avatar_not_ready','Select a saved avatar first',status_code=409)
        renderer=self._provider(model_id,'avatar_animation')
        supports_controls='expression' in getattr(renderer,'metadata',{}).get('avatar',{}).get('animation_controls',[])
        if not supports_controls and expression!='neutral':raise StudioRepositoryError('avatar_controls_unavailable','Configure an avatar renderer with expression controls',status_code=409)
        refiner=next((m for m in mouth_refiners(self.runtime) if m.id==refiner_id and not m.metadata.get('source_video_refiner')),None)
        if refiner is None or 25 not in refiner_frame_rates(refiner):raise StudioRepositoryError('refiner_unavailable','Configure a 25 fps source-video lip-sync model first',status_code=409)
        wav=await asyncio.to_thread(decode_audio_to_wav,audio,input_format=infer_audio_format(filename,media_type),sample_rate=16000,max_duration_seconds=60)
        with wave.open(io.BytesIO(wav),'rb') as speech:duration=speech.getnframes()/speech.getframerate()
        if not .2<=duration<=60:raise StudioRepositoryError('avatar_audio_duration','Audio must be between 0.2 and 60 seconds')
        identity=hashlib.sha256(json.dumps([*self.repository._scope(scope),key],separators=(',',':')).encode()).hexdigest()
        fingerprint=hashlib.sha256(wav+json.dumps([asset_id,asset['revision'],model_id,refiner_id,background,framing,controls],separators=(',',':')).encode()).hexdigest()
        # One preprocessing invocation per owner. The GPU scheduler still owns
        # the actual model lease; a live session must be stopped explicitly.
        if any(s['status'] in {'starting','running','stopping'} for s in self.repository.sessions(scope)):
            raise StudioRepositoryError('avatar_live_active','Stop live output before generating a video',status_code=409)
        owner=self.repository._scope(scope)
        lock=self.video_locks.setdefault(owner,asyncio.Lock())
        async with lock:
            root=self.repository.root/'video-preparation'/identity;root.mkdir(parents=True,exist_ok=True,mode=0o700)
            receipt=root/'request.json';source=root/'source.mp4'
            if receipt.exists() and json.loads(receipt.read_text())['fingerprint']!=fingerprint:
                raise StudioRepositoryError('avatar_idempotency_conflict','Request key belongs to another video',status_code=409)
            receipt.write_text(json.dumps({'fingerprint':fingerprint}))
            if not source.exists():
                temporary=root/'rendering.mp4'
                try:
                    await self.runtime.model_invocations.invoke_background_to_file(model_id,'avatar_animation',
                        {'schema':'ai2apps.avatar-animation/v1','duration':duration,'fps':25,'background':background,'framing':framing,**(controls if supports_controls else {})},temporary,
                        files={'asset':('avatar.avatar',root/'asset.avatar' if (root/'asset.avatar').exists() else self.repository.directory(scope,asset_id)/'asset.avatar',MEDIA_TYPE)},
                        progress=lambda value:self.runtime_studio().update_run(prepared_run_id,**scope,status='running',progress=5+int(35*value.get('current',0)/max(1,value.get('total',1))),detail=f"渲染数字人 {value.get('current',0)}/{value.get('total',0)}") if prepared_run_id else None,
                        request_id='avatar-video-'+identity,context=self._context(principal,scope,asset_id))
                    temporary.replace(source)
                finally:temporary.unlink(missing_ok=True)
            defaults=dict(refiner.video_capabilities['defaults'])
            task=await self.runtime.video_tasks.create({'model':refiner.id,**defaults,'content':[
                {'type':'video_url','role':'source_video','video_url':{'url':'multipart://source'}},
                {'type':'audio_url','role':'driving_audio','audio_url':{'url':'multipart://speech'}}]},
                actor_id=principal.actor_user_id,invocation_actor_id=principal.actor_user_id,idempotency_key='avatar-video-'+identity,
                uploads={'source':('source.mp4',source.read_bytes(),'video/mp4'),'speech':('speech.wav',wav,'audio/wav')})
            repository=self.runtime_studio()
            # Queue idempotency has already resolved duplicates. Project one Run
            # even if the browser lost the previous submission response.
            with self.runtime.database.transaction(write=True) as db:
                row=db.execute("SELECT id FROM studio_runs WHERE actor_id=? AND installation_id=? AND app_instance_id=? AND studio_id=? AND json_extract(input_json,'$.videoTaskId')=?",(*[scope[k] for k in ['actor_id','installation_id','app_instance_id','studio_id']],task['id'])).fetchone()
                size=(asset['metadata'].get('composition') or {}).get('size',[512,512]) if framing=='body' else [512,512]
                data={'avatarOperation':'portrait_animation','assetId':asset_id,'assetRevision':asset['revision'],'videoTaskId':task['id'],'modelId':refiner_id,'rendererModelId':model_id,'preset':defaults['preset'],'resolution':f'{size[0]}x{size[1]}','framing':framing,**controls}
                if prepared_run_id:
                    current=db.execute('SELECT input_json FROM studio_runs WHERE id=? AND actor_id=? AND installation_id=?',(prepared_run_id,scope['actor_id'],scope['installation_id'])).fetchone()
                    original=json.loads(current['input_json']);original.update(data)
                    db.execute('UPDATE studio_runs SET input_json=? WHERE id=?',(json.dumps(original),prepared_run_id));run_id=prepared_run_id
                else:
                    run_id=row['id'] if row else repository.insert_run(db,**scope,mini_app_id=mounted.declaration['id'],mini_app_version=mounted.declaration['version'],placement='inline',title=asset['name'],step_label='数字人资产与口型对齐',input_data=data)
            reconcile_outputs(self.runtime,repository,scope)
            # Durable video queue now owns its frozen media. Remove duplicate
            # Gaussian/audio snapshots after successful handoff; failed or
            # cancelled preparations retain them for explicit retry.
            for name in ['asset.avatar','speech-input','pending.json','source.mp4']:(root/name).unlink(missing_ok=True)
            return _job(repository.get_run(run_id,**scope))

    async def delete(self,scope,identifier):
        asset=self.repository.asset(scope,identifier)
        with self.runtime.database.transaction() as db:
            active=db.execute("SELECT 1 FROM studio_runs WHERE actor_id=? AND installation_id=? AND json_extract(input_json,'$.assetId')=? AND json_extract(input_json,'$.avatarOperation')='asset_video_preparation' AND status IN ('queued','running')",(*self.repository._scope(scope),identifier)).fetchone()
        if active:raise StudioRepositoryError('avatar_in_use','Stop the asset video preparation before deleting this avatar',status_code=409)
        if any(s['assetId']==identifier and s['status'] in {'starting','running','stopping'} for s in self.repository.sessions(scope)):
            raise StudioRepositoryError('avatar_in_use','Stop the live session before deleting this asset',status_code=409)
        task=self.tasks.get(identifier)
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):await task
        self.repository.delete(scope,identifier);shutil.rmtree(self.repository.directory(scope,identifier),ignore_errors=True)
        return {'id':asset['id'],'deleted':True}
    def start_preview(self,scope,principal,*,asset_id,model_id,key,controls):
        # Same durable/session admission as Live; never seize an existing output.
        from ai2apps.model_worker.avatar import normalize_avatar_controls
        from ai2apps.model_worker.protocol import ModelWorkerError
        asset=self.repository.asset(scope,asset_id);model=self._provider(model_id,'avatar_live');contract=model.metadata['avatar']
        try:controls=normalize_avatar_controls(controls,expressions=contract.get('expression_presets',['neutral','smile','laugh','angry','sad']))
        except ModelWorkerError as error:raise StudioRepositoryError('avatar_settings_invalid',str(error)) from error
        if any(a['status'] in {'queued','creating'} for a in self.repository.assets(scope)):raise StudioRepositoryError('avatar_build_active','Wait for reconstruction to finish before previewing',status_code=409)
        if asset['status']!='ready':raise StudioRepositoryError('avatar_not_ready','Finish reconstruction first',status_code=409)
        if 'phonetic' not in contract.get('drivers',[]) or not contract.get('realtime_audio'):raise StudioRepositoryError('avatar_preview_unavailable','Configure an updated realtime avatar renderer',status_code=409)
        settings={'preview':True,'driver':'phonetic','background':'white','fps':25,'framing':'body' if asset['metadata'].get('hasBody') else 'head','bufferMs':0,'syncAudio':False,'speechNod':controls['nod'],**controls}
        session,created=self.repository.create_session(scope,asset=asset,model_id=model_id,key=key,settings=settings)
        if created:
            from ai2apps.avatar.preview import PreviewPipeline
            state={'key':secrets.token_urlsafe(32),'frame':None,'index':-1,'pts':0,'started':time.monotonic(),'event':asyncio.Event()}
            self.live[session['id']]=state
            state['pipeline']=PreviewPipeline(self,scope,principal,session,state)
            state['task']=asyncio.create_task(state['pipeline'].run())
        return session

    async def preview_control(self,scope,identifier,channel,values):
        session=self.repository.session(scope,identifier)
        if not session or not session['settings'].get('preview'):raise StudioRepositoryError('avatar_session_not_found','Preview not found',status_code=404)
        state=self.live.get(identifier)
        if not state or not state.get('audioReady'):raise StudioRepositoryError('avatar_not_ready','Wait for preview preparation',status_code=409)
        return await state['pipeline'].control(channel,values)

    def start_live(self,scope,principal,*,asset_id,model_id,key,settings):
        asset=self.repository.asset(scope,asset_id)
        if asset['status']!='ready':raise StudioRepositoryError('avatar_not_ready','Finish avatar reconstruction first',status_code=409)
        model=self._provider(model_id,'avatar_live');contract=model.metadata['avatar']
        if set(settings)-{'driver','background','fps','refinerId','bufferMs','syncAudio','expression','intensity','speechNod','mouthSmoothing','canvas','backgroundId'}:raise StudioRepositoryError('avatar_settings_invalid','Unknown live setting')
        presentation={}
        if contract.get('live_composition') is True and settings.get('driver') in {'phonetic','idle'}:
            from ai2apps.avatar.presentation import CANVASES,resolve_background
            canvas=settings.get('canvas','4:3');smoothing=settings.get('mouthSmoothing','low')
            if canvas not in CANVASES or smoothing not in {'off','low','medium','high'}:raise StudioRepositoryError('avatar_settings_invalid','Invalid canvas or smoothing')
            presentation={'canvas':canvas,'mouthSmoothing':smoothing}
            if settings.get('backgroundId'):
                resolve_background(self,scope,asset_id,settings['backgroundId']);presentation['backgroundId']=settings['backgroundId']
        elif any(settings.get(k) is not None for k in ['canvas','mouthSmoothing','backgroundId']):
            raise StudioRepositoryError('avatar_renderer_update_required','Update LAM and choose fast realtime mouth to use canvas/background controls',status_code=409)
        speech_nod=settings.get('speechNod',False)
        if type(speech_nod)!=bool:raise StudioRepositoryError('avatar_settings_invalid','Invalid speech nod switch')
        if speech_nod and (settings.get('driver')!='phonetic' or contract.get('speech_nod') is not True):raise StudioRepositoryError('avatar_settings_invalid','This renderer does not support speech emphasis nodding')
        audio_settings={}
        if settings.get('driver')=='phonetic':
            from ai2apps.model_worker.avatar import normalize_avatar_controls
            if contract.get('realtime_audio')!={'schema':'ai2apps.avatar-pcm-input/v1','sample_rate':16000,'channels':1,'chunk_samples':320} or settings.get('fps')!=25:raise StudioRepositoryError('avatar_settings_invalid','This renderer does not support realtime speech')
            sync_audio=settings.get('syncAudio',True)
            if type(sync_audio)!=bool:raise StudioRepositoryError('avatar_settings_invalid','Invalid audio synchronization switch')
            buffer=settings.get('bufferMs',200)
            if type(buffer)!=int or not (120 if sync_audio else 0)<=buffer<=5000:raise StudioRepositoryError('avatar_settings_invalid','Invalid realtime playback buffer')
            if not sync_audio:buffer=0
            from ai2apps.model_worker.protocol import ModelWorkerError
            try:controls=normalize_avatar_controls(settings)
            except ModelWorkerError as error:raise StudioRepositoryError('avatar_settings_invalid',str(error)) from error
            audio_settings={'framing':'body' if asset['metadata'].get('hasBody') else 'head','bufferMs':buffer,'syncAudio':sync_audio,'expression':controls['expression'],'intensity':controls['intensity']}
            if contract.get('speech_nod') is True:audio_settings['speechNod']=speech_nod
        if settings.get('driver')=='audio':
            if settings.get('syncAudio',True) is not True:raise StudioRepositoryError('avatar_settings_invalid','Direct video mode requires the fast phonetic driver')
            from ai2apps.avatar.providers import mouth_refiners
            from ai2apps.model_worker.avatar import normalize_avatar_controls
            if not contract.get('host_audio_pipeline') or settings.get('fps')!=25:raise StudioRepositoryError('avatar_settings_invalid','Audio output requires a supported 25 fps avatar renderer')
            refiner=next((m for m in mouth_refiners(self.runtime) if m.id==settings.get('refinerId') and 'wav2lip' in m.id and m.metadata.get('live_fragmented_output') is True and m.checkpoint_ready),None)
            if refiner is None:raise StudioRepositoryError('refiner_unavailable','Install an updated Wav2Lip package with live audio output',status_code=409)
            buffer=settings.get('bufferMs',500)
            if type(buffer)!=int or not 0<=buffer<=5000:raise StudioRepositoryError('avatar_settings_invalid','Invalid live buffer')
            from ai2apps.model_worker.protocol import ModelWorkerError
            try:controls=normalize_avatar_controls(settings)
            except ModelWorkerError as error:raise StudioRepositoryError('avatar_settings_invalid',str(error)) from error
            audio_settings={'framing':'body' if asset['metadata'].get('hasBody') else 'head','refinerId':refiner.id,'bufferMs':buffer,'expression':controls['expression'],'intensity':controls['intensity']}
        settings={'driver':settings.get('driver','idle'),'background':settings.get('background','green'),'fps':settings.get('fps',30),**audio_settings,**presentation}
        if settings['driver'] not in (['audio','phonetic'] if audio_settings else contract.get('drivers',[])) or settings['background'] not in {'green','black','white'} or type(settings['fps'])!=int or settings['fps'] not in {15,24,25,30}:
            raise StudioRepositoryError('avatar_settings_invalid','Selected live mode is not supported by this provider')
        session,created=self.repository.create_session(scope,asset=asset,model_id=model_id,key=key,settings=settings)
        if created:
            state={'key':secrets.token_urlsafe(32),'frame':None,'index':-1,'pts':0,'started':time.monotonic(),'event':asyncio.Event()}
            self.live[session['id']]=state
            if audio_settings:
                if settings['driver']=='phonetic':
                    from ai2apps.avatar.live_phonetic import PhoneticPipeline
                    state['pipeline']=PhoneticPipeline(self,scope,principal,session,state)
                else:
                    from ai2apps.avatar.live_audio import LiveAudioPipeline
                    state['pipeline']=LiveAudioPipeline(self,scope,principal,session,state)
                state['task']=asyncio.create_task(state['pipeline'].run())
            else:state['task']=asyncio.create_task(self._stream(scope,principal,session,state))
        return session
    async def _stream(self,scope,principal,session,state):
        response=None;identifier=session['id'];presentation=None
        try:
            if session['settings'].get('canvas'):
                from ai2apps.avatar.presentation import Presentation,resolve_background
                background=resolve_background(self,scope,session['assetId'],session['settings']['backgroundId']) if session['settings'].get('backgroundId') else None
                presentation=Presentation(session['settings'],background)
            data=(self.repository.directory(scope,session['assetId'])/'asset.avatar').read_bytes()
            response=await self.runtime.model_invocations.invoke_foreground_multipart(session['modelId'],'avatar_live',
                data={'schema':'ai2apps.avatar-live/v1','stream':'true',**{k:v for k,v in session['settings'].items() if k in {'driver','background','fps','framing'}},**({'transparent':'true'} if presentation else {})},
                files={'asset':('asset.avatar',data,MEDIA_TYPE)},request_id=identifier,
                context=self._context(principal,scope,identifier))
            if response.status_code>=400 or b'multipart/x-mixed-replace' not in response.headers.get('content-type','').encode():raise ValueError('Avatar worker rejected live mode')
            async for index,pts,image in frames(response.body_iterator):
                if time.monotonic()-state['started']>3600:break
                if presentation:image=await presentation.compose(image,pts)
                state.update(frame=image,index=index,pts=pts)
                state['event'].set();state['event']=asyncio.Event()
                if index==0:self.repository.update_session(scope,identifier,'running')
            self.repository.update_session(scope,identifier,'stopped')
        except asyncio.CancelledError:
            self.repository.update_session(scope,identifier,'stopped');raise
        except Exception:
            self.repository.update_session(scope,identifier,'failed',{'code':'avatar_live_failed','message':'Live avatar worker stopped unexpectedly'})
        finally:
            if response is not None:await close_stream(response)
            if presentation:await presentation.close()
            state['key']=None;state['event'].set()
            self.live.pop(identifier,None)
    async def stop_live(self,scope,identifier):
        session=self.repository.session(scope,identifier)
        if session is None:raise StudioRepositoryError('avatar_session_not_found','Live session not found',status_code=404)
        state=self.live.get(identifier)
        if state:
            if state.get('nativeOutput'):await state['nativeOutput'].close()
            if state.get('gesture'):state['gesture'].close()
            self.repository.update_session(scope,identifier,'stopping');state['task'].cancel()
            with suppress(asyncio.CancelledError):await state['task']
        return self.repository.session(scope,identifier)
    async def shutdown(self):
        for state in list(self.live.values()):
            if state.get('nativeOutput'):await state['nativeOutput'].close()
        tasks=list(self.tasks.values())+[s['task'] for s in list(self.live.values())]
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)


def workspace(runtime):
    with _WORKSPACE_LOCK:
        if getattr(runtime,'avatar_workspace',None) is None:runtime.avatar_workspace=AvatarWorkspace(runtime)
        return runtime.avatar_workspace
