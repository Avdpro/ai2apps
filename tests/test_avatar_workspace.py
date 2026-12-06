import asyncio
import io
import json
import struct
import zipfile
from types import SimpleNamespace

import pytest
from PIL import Image

from ai2apps.avatar.bundle import AvatarBundleError,validate_bundle
from ai2apps.avatar.repository import AvatarRepository
from ai2apps.avatar.workspace import AvatarWorkspace,authorize,frames,PROVIDER_SCHEMA
from ai2apps.model_worker.avatar import validate_avatar_metadata,validate_avatar_request
from ai2apps.model_worker.protocol import ModelWorkerError
from ai2apps.storage import PlatformDatabase
from ai2apps.studio.capability_broker import StudioCapabilityError
from ai2apps.studio.repository import StudioRepositoryError


def image():
    out=io.BytesIO();Image.new('RGB',(32,32),'red').save(out,format='PNG');return out.getvalue()

def tensor_data(nonfinite=False):
    values={'xyz':([2,3],[0.]*6),'rotation':([2,4],[1.,0,0,0]*2),'scaling':([2,3],[.01]*6),
            'opacity':([2,1],[1.,1.]),'shs':([2,1,3],[.5]*6),'shape':([1,300],[0.]*300)}
    header={};data=b''
    for key,(shape,floats) in values.items():
        if nonfinite and key=='xyz':floats[0]=float('nan')
        block=struct.pack('<'+'f'*len(floats),*floats)
        header[key]={'dtype':'F32','shape':shape,'data_offsets':[len(data),len(data)+len(block)]};data+=block
    encoded=json.dumps(header).encode();return struct.pack('<Q',len(encoded))+encoded+data

def bundle(extra=None,nonfinite=False):
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as z:
        z.writestr('manifest.json',json.dumps({'schema':'ai2apps.avatar-asset/v1','kind':'lam-gaussian-head','modelId':'test/model'}))
        z.writestr('avatar.safetensors',tensor_data(nonfinite))
        for name in ['portrait.png','preview.png']:z.writestr(name,image())
        if extra:z.writestr(extra,b'escape')
    return out.getvalue()

@pytest.fixture
def store(tmp_path):
    db=PlatformDatabase(tmp_path/'state.db');db.initialize()
    return AvatarRepository(db,tmp_path/'assets'),{'actor_id':'alice','installation_id':'mac'}

def test_bundle_requires_safe_index_and_finite_gaussians():
    metadata,files=validate_bundle(bundle());assert metadata['gaussians']==2 and 'portrait.png' in files
    for name in ['../escape','script.py','/avatar.safetensors']:
        with pytest.raises(AvatarBundleError):validate_bundle(bundle(name))
    with pytest.raises(AvatarBundleError,match='Nonfinite'):validate_bundle(bundle(nonfinite=True))

def test_asset_isolation_and_idempotency(store):
    repo,scope=store
    item,created=repo.create(scope,name='A',model_id='test/model',key='one',fingerprint='photo-a');assert created
    same,created=repo.create(scope,name='A',model_id='test/model',key='one',fingerprint='photo-a');assert same['id']==item['id'] and not created
    with pytest.raises(StudioRepositoryError,match='different photo'):repo.create(scope,name='B',model_id='test/model',key='one',fingerprint='photo-b')
    for foreign in [{'actor_id':'bob','installation_id':'mac'},{'actor_id':'alice','installation_id':'other'}]:
        assert repo.assets(foreign)==[]
        with pytest.raises(StudioRepositoryError):repo.asset(foreign,item['id'])
        with pytest.raises(StudioRepositoryError):repo.delete(foreign,item['id'])

def test_live_pins_revision_deduplicates_and_blocks_delete(store):
    repo,scope=store
    asset,_=repo.create(scope,name='A',model_id='model',key='a',fingerprint='a')
    asset=repo.update(scope,asset['id'],status='ready')
    session,new=repo.create_session(scope,asset=asset,model_id='model',key='live-a',settings={'driver':'idle'})
    assert new and session['assetRevision']==asset['revision']
    again,new=repo.create_session(scope,asset=asset,model_id='model',key='live-a',settings={'driver':'idle'});assert not new and again['id']==session['id']
    with pytest.raises(StudioRepositoryError):repo.create_session(scope,asset=asset,model_id='model',key='live-a',settings={'driver':'audio'})
    with pytest.raises(StudioRepositoryError,match='Stop'):repo.delete(scope,asset['id'])
    repo.recover();assert repo.session(scope,session['id'])['status']=='interrupted'
    repo.delete(scope,asset['id']);assert repo.assets(scope)==[]

def test_worker_contract_cannot_claim_generic_video_or_unsupported_drivers():
    contract={'schema':PROVIDER_SCHEMA,'asset_kinds':['lam-gaussian-head'],'drivers':['idle'],'outputs':['mjpeg']}
    validate_avatar_metadata({'avatar':contract},['avatar_reconstruction','avatar_live'])
    for caps,value in [(['video_generation'],contract),(['avatar_live'],{**contract,'drivers':['audio']})]:
        with pytest.raises(ValueError):validate_avatar_metadata({'avatar':value},caps)
    model={'id':'a','upstream_id':'up','model_type':'avatar','capabilities':['avatar_live']}
    validate_avatar_request('avatar_live',{'model':'a','schema':'ai2apps.avatar-live/v1','asset':{'part':'asset'}}, {'asset':object()},[model])
    with pytest.raises(ModelWorkerError):validate_avatar_request('avatar_live',{'model':'a','schema':'ai2apps.avatar-live/v1','driver':'audio'}, {'asset':object()},[model])

def test_mount_must_declare_new_capabilities():
    principal=SimpleNamespace(actor_user_id='alice',installation_id='mac')
    mounted=SimpleNamespace(capabilities={'video.avatar_generation'},mount={'context':{'studioInstanceId':'instance'}})
    broker=SimpleNamespace(mounted_mini_app=lambda *a,**k:mounted)
    with pytest.raises(StudioCapabilityError):authorize(broker,'ai2apps.video-studio','mount',principal)
    mounted.capabilities.update({'avatar.workspace','avatar.asset_creation'})
    _,scope=authorize(broker,'ai2apps.video-studio','mount',principal);assert scope['actor_id']=='alice'

@pytest.mark.asyncio
async def test_live_binary_parser_fragmentation_and_out_of_order():
    jpg=b'\xff\xd8test\xff\xd9'
    def frame(index):return b'--ai2apps-avatar-frame\r\nContent-Type: image/jpeg\r\nContent-Length: '+str(len(jpg)).encode()+b'\r\nX-Frame-Index: '+str(index).encode()+b'\r\nX-PTS-Us: '+str(index*33333).encode()+b'\r\n\r\n'+jpg+b'\r\n'
    async def chunks(data):
        for i in range(0,len(data),7):yield data[i:i+7]
    result=[f async for f in frames(chunks(frame(0)+frame(1)))];assert [r[0] for r in result]==[0,1]
    with pytest.raises(ValueError):[f async for f in frames(chunks(frame(0)+frame(0)))]
    with pytest.raises(ValueError):[f async for f in frames(chunks(frame(0)[:-1]))]

@pytest.mark.asyncio
async def test_stopping_live_closes_provider_and_keeps_asset(store,monkeypatch):
    repo,scope=store;scope={**scope,'app_instance_id':'instance','studio_id':'ai2apps.video-studio'}
    runtime=SimpleNamespace(database=repo.database,config=SimpleNamespace(paths=SimpleNamespace(artifacts_path=repo.root)),model_invocations=SimpleNamespace())
    service=AvatarWorkspace(runtime)
    asset=service.import_asset(scope,name='A',data=bundle(),key='asset')
    closed=asyncio.Event()
    async def chunks():
        try:
            while True:await asyncio.sleep(100);yield b''
        finally:closed.set()
    response=SimpleNamespace(status_code=200,headers={'content-type':'multipart/x-mixed-replace; boundary=ai2apps-avatar-frame'},body_iterator=chunks())
    async def close():
        await response.body_iterator.aclose();closed.set()
    response.aclose=close
    async def invoke(*args,**kwargs):return response
    runtime.model_invocations.invoke_foreground_multipart=invoke
    model=SimpleNamespace(metadata={'avatar':{'drivers':['idle'],'outputs':['mjpeg']}},checkpoint_ready=True)
    monkeypatch.setattr(service,'_provider',lambda *a:model)
    monkeypatch.setattr(service,'_context',lambda *a:None)
    session=service.start_live(scope,None,asset_id=asset['id'],model_id='test/model',key='live',settings={})
    await asyncio.sleep(0.01)
    stopped=await service.stop_live(scope,session['id'])
    assert stopped['status']=='stopped' and closed.is_set() and session['id'] not in service.live
    assert service.repository.asset(scope,asset['id'])['status']=='ready'
    await service.shutdown()


@pytest.mark.asyncio
async def test_cached_asset_video_uses_existing_queue_and_deduplicates(store,monkeypatch):
    import wave
    from ai2apps.avatar import providers as provider_module
    repo,scope=store;scope={**scope,'app_instance_id':'instance','studio_id':'ai2apps.video-studio'}
    runtime=SimpleNamespace(database=repo.database,config=SimpleNamespace(paths=SimpleNamespace(artifacts_path=repo.root)),model_invocations=SimpleNamespace(),video_tasks=SimpleNamespace())
    service=AvatarWorkspace(runtime)
    asset=service.import_asset(scope,name='Saved avatar',data=bundle(),key='asset-video')
    wav=io.BytesIO()
    with wave.open(wav,'wb') as out:out.setnchannels(1);out.setsampwidth(2);out.setframerate(16000);out.writeframes(bytes(16000))
    renderer=SimpleNamespace(checkpoint_ready=True,metadata={'avatar':{'animation_controls':['expression','intensity','blink','nod']}})
    refiner=SimpleNamespace(id='lip/model',metadata={},video_capabilities={'defaults':{'preset':'standard','resolution':'512x512','framespersecond':25},'geometry':{'framespersecond':[25]}})
    monkeypatch.setattr(service,'_provider',lambda *a:renderer)
    monkeypatch.setattr(service,'_context',lambda *a:None)
    monkeypatch.setattr(provider_module,'mouth_refiners',lambda runtime:[refiner])
    invoked=[];keys=[]
    async def invoke(model,operation,settings,target,**kwargs):
        invoked.append((model,operation,settings,kwargs));target.write_bytes(b'validated-model-video')
    runtime.model_invocations.invoke_background_to_file=invoke
    async def create(payload,**kwargs):
        keys.append(kwargs['idempotency_key']);assert payload['content'][0]['role']=='source_video'
        assert kwargs['uploads']['source'][1]==b'validated-model-video';return {'id':'vgt_saved'}
    runtime.video_tasks.create=create
    runtime.video_tasks.get=lambda *a,**k:{'id':'vgt_saved','status':'succeeded','progress':{},'result':{'video':{'download_url':'/owned/video.mp4','artifact_id':'art_fixture'}}}
    runtime.video_tasks.artifact_session=lambda:'ses_fixture'
    principal=SimpleNamespace(actor_user_id=scope['actor_id'])
    mounted=SimpleNamespace(declaration={'id':'ai2apps.avatar.photo-speaking','version':'0.1.8'})
    arguments=dict(asset_id=asset['id'],model_id='lam/animation',refiner_id='lip/model',audio=wav.getvalue(),filename='speech.wav',media_type='audio/wav',key='same-click',background='white',expression='smile',intensity=.75,blink=False,nod=True)
    first=await service.generate_video(scope,principal,mounted,**arguments)
    await asyncio.gather(*list(service.tasks.values()))
    second=await service.generate_video(scope,principal,mounted,**arguments)
    assert first['id']==second['id'] and len(invoked)==1 and len(keys)==1
    completed=service.runtime_studio().get_run(first['id'],**scope)
    assert completed['status']=='succeeded' and len(completed['artifacts'])==1,completed.get('error')
    assert completed['artifacts'][0]['downloadUrl']=='/owned/video.mp4'
    assert invoked[0][2]['expression']=='smile' and invoked[0][2]['intensity']==.75 and invoked[0][2]['blink'] is False
    assert completed['input']['expression']=='smile'
    with pytest.raises(StudioRepositoryError,match='another video'):
        await service.generate_video(scope,principal,mounted,**{**arguments,'expression':'sad'})
    assert invoked[0][1]=='avatar_animation' and invoked[0][3]['files']['asset'][1].name=='asset.avatar'
    with pytest.raises(StudioRepositoryError,match='another video'):
        await service.generate_video(scope,principal,mounted,**{**arguments,'background':'green'})
    other={**scope,'actor_id':'different-user'}
    with pytest.raises(StudioRepositoryError,match='not found'):
        await service.generate_video(other,principal,mounted,**arguments)


def test_acpf_avatar_profiles_are_explicit_and_separate():
    from ai2apps.provisioning.profiles import CapabilityProfileRegistry
    registry=CapabilityProfileRegistry()
    for capability,operation in [('avatar.asset_creation','avatar_reconstruction'),('avatar.live','avatar_animation')]:
        config=registry.capability('ai2apps.video-studio',capability)
        assert operation in config['requirements']['operations']
        assert config['profiles'][0]['stack']['provider']['service_key']=='ai2apps.model.lam-mlx'
    refiners=registry.capability('ai2apps.video-studio','video.lip_sync')
    assert [p['stack']['checkpoint']['model_id'] for p in refiners['profiles']]==['ai2apps.model.lipsync-mlx/wav2lip-gan','ai2apps.model.lipsync-mlx/latentsync-1.6']


def test_http_asset_ownership_and_local_output_token_revocation(store,monkeypatch):
    from fastapi import FastAPI,APIRouter,Depends,Request,HTTPException
    from fastapi.testclient import TestClient
    import ai2apps.api.avatar_workspace as api
    repo,scope=store
    runtime=SimpleNamespace(database=repo.database,config=SimpleNamespace(paths=SimpleNamespace(artifacts_path=repo.root)))
    service=AvatarWorkspace(runtime);runtime.avatar_workspace=service
    asset=service.import_asset(scope,name='Private asset',data=bundle(),key='http')
    app=FastAPI();router=APIRouter(prefix='/v1/platform/studios')
    def principal(request:Request):return SimpleNamespace(actor_user_id=request.headers.get('x-test-owner',scope['actor_id']),installation_id=scope['installation_id'])
    api.register_avatar_workspace_routes(router,lambda:(runtime,None),Depends(principal),lambda e:HTTPException(e.status_code,str(e)))
    app.include_router(router)
    session,_=service.repository.create_session(scope,asset=asset,model_id='lam',key='http-live',settings={'driver':'idle'})
    service.live[session['id']]={'key':'ephemeral-key','frame':None,'index':-1,'event':asyncio.Event()}
    with TestClient(app,client=('127.0.0.1',1234)) as client:
        address='/v1/platform/studios/avatar-assets/'+asset['id']+'/download'
        assert client.get(address).status_code==200
        assert client.get(address,headers={'x-test-owner':'intruder'}).status_code==404
        active='/v1/platform/studios/avatar-live-sessions'
        assert len(client.get(active).json()['items'])==1
        assert client.get(active,headers={'x-test-owner':'intruder'}).json()=={'items':[]}
        assert client.post(active+'/'+session['id']+'/stop',headers={'x-test-owner':'intruder'}).status_code==404
        output='/v1/platform/studios/avatar-output/'+session['id']+'/view'
        assert client.get(output,params={'key':'wrong'}).status_code==404
        assert client.get(output,params={'key':'ephemeral-key'}).status_code==200
        service.live[session['id']]['key']=None
        assert client.get(output,params={'key':'ephemeral-key'}).status_code==404
    service.live[session['id']]['key']='ephemeral-key'
    with TestClient(app,client=('192.0.2.1',1234)) as client:
        assert client.get(output,params={'key':'ephemeral-key'}).status_code==403


def test_lam_candidate_declares_only_actual_avatar_operations():
    from pathlib import Path
    import yaml
    from ai2apps.model_providers import validate_package_models
    root=Path(__file__).resolve().parents[1]
    manifest=yaml.safe_load((root/'tests/fixtures/gaussian-avatar/lam-0.1.14-service.yaml').read_text())
    models=validate_package_models(manifest['id'],manifest['models'],runtime_mode='process',protocol='ai2apps-model-worker/v1')
    assert len(models)==4
    components={m['id']:m for m in models if m['model_type']=='component'}
    assert set(components)=={'ai2apps.model.lam-mlx/photo-assets','ai2apps.model.lam-mlx/phonetic-assets'}
    assert all(m['capabilities']==['checkpoint_component'] or m['capabilities']==('checkpoint_component',) for m in components.values())
    animation=next(m for m in models if m['id']=='ai2apps.model.lam-mlx/animation')
    assert animation['metadata']['required_model_ids']==['ai2apps.model.lam-mlx/phonetic-assets']
    assert not any('video_generation' in m['capabilities'] for m in models)
    assert models[0]['metadata']['required_model_ids']==['ai2apps.model.lam-mlx/photo-assets']


@pytest.mark.asyncio
async def test_video_preparation_can_stop_before_queue_and_retry_saved_inputs(store,monkeypatch):
    from ai2apps.studio.repository import StudioRepository
    repo,scope=store;scope={**scope,'app_instance_id':'instance','studio_id':'ai2apps.video-studio'}
    runtime=SimpleNamespace(database=repo.database,config=SimpleNamespace(paths=SimpleNamespace(artifacts_path=repo.root)))
    service=AvatarWorkspace(runtime);runtime.avatar_workspace=service
    asset=service.import_asset(scope,name='A',data=bundle(),key='source')
    monkeypatch.setattr(service,'_provider',lambda *a:object())
    entered=asyncio.Event();closed=asyncio.Event()
    async def slow(*args,**kwargs):
        entered.set()
        try:await asyncio.Future()
        finally:closed.set()
    monkeypatch.setattr(service,'_prepare_and_enqueue_video',slow)
    mounted=SimpleNamespace(declaration={'id':'ai2apps.avatar.photo-speaking','version':'0.2.0'})
    principal=SimpleNamespace(actor_user_id=scope['actor_id'])
    arguments=dict(asset_id=asset['id'],model_id='lam',refiner_id='lip',audio=b'owned audio fixture',filename='speech.wav',media_type='audio/wav',key='stop-test',background='green')
    job=await service.generate_video(scope,principal,mounted,**arguments)
    await entered.wait()
    stopped=await service.cancel_video(scope,job['id'])
    assert stopped['status']=='cancelled' and closed.is_set() and not service.tasks
    identity=stopped['input']['avatarRequestId'];saved=service.repository.root/'video-preparation'/identity
    assert (saved/'speech-input').read_bytes()==arguments['audio'] and (saved/'asset.avatar').is_file()
    next_job=await service.retry_video(scope,principal,mounted,stopped)
    assert next_job['id']!=job['id']
    # Cancellation before the coroutine starts must also leave a terminal Run.
    stopped_again=await service.cancel_video(scope,next_job['id'])
    assert stopped_again['status']=='cancelled'
    pending=StudioRepository(repo.database).create_run(**scope,mini_app_id=mounted.declaration['id'],mini_app_version='0.2.0',placement='inline',title='interrupted',input_data={'avatarOperation':'asset_video_preparation','assetId':asset['id']})
    recovered=AvatarWorkspace(runtime)
    result=recovered.runtime_studio().get_run(pending['id'],**scope)
    assert result['status']=='failed' and result['error']['code']=='host_restarted' and not recovered.tasks
    assert recovered.repository.asset(scope,asset['id'])['status']=='ready'


@pytest.mark.asyncio
async def test_audio_draft_survives_workspace_recreation_and_is_owner_scoped(store):
    import wave
    repo,scope=store
    runtime=SimpleNamespace(database=repo.database,config=SimpleNamespace(paths=SimpleNamespace(artifacts_path=repo.root)))
    service=AvatarWorkspace(runtime);audio=io.BytesIO()
    with wave.open(audio,'wb') as stream:stream.setnchannels(1);stream.setsampwidth(2);stream.setframerate(16000);stream.writeframes(bytes(16000))
    draft=await service.save_audio(scope,audio.getvalue(),'voice.wav','audio/wav')
    recreated=AvatarWorkspace(runtime);meta,content=recreated.audio(scope,draft['id'])
    assert meta['duration']==.5 and content==audio.getvalue()
    for other in [{**scope,'actor_id':'other'},{**scope,'installation_id':'other'}]:
        with pytest.raises(StudioRepositoryError):recreated.audio(other,draft['id'])
    with pytest.raises(StudioRepositoryError):recreated.audio(scope,'../escape')


def test_body_asset_checks_transform_seam_alpha_and_canvas():
    metadata={'schema':'ai2apps.avatar-composition/v1','size':[32,32],'head_to_canvas':[[.0625,0,0],[0,.0625,0]],'neck_seam':[20,25],'body_motion':'static'}
    def make(composition,mode='RGBA'):
        out=io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(bundle())) as source,zipfile.ZipFile(out,'w') as target:
            for name in source.namelist():
                if name!='manifest.json':target.writestr(name,source.read(name))
            target.writestr('manifest.json',json.dumps({'schema':'ai2apps.avatar-asset/v1','kind':'lam-gaussian-head','modelId':'test/model','composition':composition}))
            body=io.BytesIO();Image.new(mode,(32,32)).save(body,format='PNG');target.writestr('body.png',body.getvalue())
        return out.getvalue()
    parsed,_=validate_bundle(make(metadata));assert parsed['hasBody'] and parsed['composition']['size']==[32,32]
    for changed in [{**metadata,'size':[31,32]},{**metadata,'neck_seam':[-1,20]},{**metadata,'head_to_canvas':[[0,0,0],[0,0,0]]}]:
        with pytest.raises(AvatarBundleError):validate_bundle(make(changed))
    with pytest.raises(AvatarBundleError):validate_bundle(make(metadata,'RGB'))


@pytest.mark.parametrize('host',['ai2apps.video-studio','ai2apps.imagine-studio'])
def test_workspace_opens_without_installing_unrelated_photo_video_model(host):
    from pathlib import Path
    import yaml
    from ai2apps.studio.capability_broker import StudioCapabilityBroker
    runtime=SimpleNamespace(extension_manager=None,package_repository=SimpleNamespace(installed=lambda:()))
    definition=yaml.safe_load((Path(__file__).resolve().parents[1]/'packages/ai2apps-avatar-studio-suite/app.yaml').read_text())['mini_apps'][1]
    result=StudioCapabilityBroker(runtime).probe_declaration(host,definition)
    required=[item for item in result['items'] if item['required']]
    assert [item['capability'] for item in required]==['avatar.workspace']
    assert required[0]['ready'] is True
    assert not any(item['capability']=='video.avatar_generation' for item in result['items'])


@pytest.mark.parametrize('values',[{'expression':'invalid expression'},{'intensity':float('nan')},{'intensity':True},{'intensity':1.1},{'blink':'yes'},{'nod':1}])
def test_avatar_controls_reject_invalid_values(values):
    from ai2apps.model_worker.avatar import normalize_avatar_controls
    with pytest.raises(ModelWorkerError):normalize_avatar_controls(values)

def test_avatar_control_form_values_keep_false_and_zero():
    from ai2apps.model_worker.avatar import normalize_avatar_controls
    assert normalize_avatar_controls({'expression':'smile','intensity':'0','blink':'false','nod':'true'})==dict(expression='smile',intensity=0.,blink=False,nod=True)


@pytest.mark.asyncio
async def test_reconstruction_persists_real_studio_artifact_before_success(store, monkeypatch):
    repo,scope=store;scope={**scope,'app_instance_id':'instance','studio_id':'ai2apps.video-studio'}
    async def invoke(model,operation,payload,target,**kwargs):target.write_bytes(bundle())
    runtime=SimpleNamespace(database=repo.database,config=SimpleNamespace(paths=SimpleNamespace(artifacts_path=repo.root)),model_invocations=SimpleNamespace(invoke_background_to_file=invoke))
    service=AvatarWorkspace(runtime);monkeypatch.setattr(service,'_context',lambda *a:None)
    asset,_=service.repository.create(scope,name='A',model_id='test/model',key='reconstruct',fingerprint='photo')
    directory=service.repository.directory(scope,asset['id']);directory.mkdir(parents=True);(directory/'portrait.png').write_bytes(image())
    mounted=SimpleNamespace(declaration={'id':'ai2apps.avatar.photo-speaking','version':'0.2.1'})
    await service._build(scope,None,mounted,asset['id'],'test/model')
    assert service.repository.asset(scope,asset['id'])['status']=='ready'
    with repo.database.transaction() as connection:
        run=connection.execute('SELECT status FROM studio_runs').fetchone()
        artifact=connection.execute('SELECT preview_url,download_url FROM studio_artifacts').fetchone()
    assert run['status']=='succeeded'
    assert artifact['preview_url']=='' and asset['id'] in artifact['download_url']


def test_rename_preserves_content_error_and_requires_owned_current_revision(store):
    repo,scope=store
    asset,_=repo.create(scope,name='A',model_id='lam',key='rename',fingerprint='photo')
    asset=repo.update(scope,asset['id'],status='failed',metadata={'hasBody':True},error={'code':'worker_stopped'})
    directory=repo.directory(scope,asset['id']);directory.mkdir(parents=True);(directory/'asset.avatar').write_bytes(b'original')
    renamed=repo.rename(scope,asset['id'],'  New name  ',asset['revision'])
    assert renamed['name']=='New name' and renamed['revision']==asset['revision']+1
    assert (renamed['status'],renamed['metadata'],renamed['error'])==(asset['status'],asset['metadata'],asset['error'])
    assert (directory/'asset.avatar').read_bytes()==b'original'
    with pytest.raises(StudioRepositoryError) as stale:repo.rename(scope,asset['id'],'stale',asset['revision'])
    assert stale.value.status_code==409
    with pytest.raises(StudioRepositoryError):repo.rename({'actor_id':'bob','installation_id':'mac'},asset['id'],'foreign',renamed['revision'])
    for name in ['  ','x'*121]:
        with pytest.raises(StudioRepositoryError):repo.rename(scope,asset['id'],name,renamed['revision'])
    assert repo.asset(scope,asset['id'])==renamed

@pytest.mark.asyncio
async def test_preview_admission_is_muted_and_cannot_replace_live_session(store,monkeypatch):
    from ai2apps.avatar.preview import PreviewPipeline
    repo,scope=store
    asset,_=repo.create(scope,name='A',model_id='lam',key='preview',fingerprint='photo')
    asset=repo.update(scope,asset['id'],status='ready',metadata={'hasBody':True})
    service=object.__new__(AvatarWorkspace);service.repository=repo;service.live={};service.runtime=SimpleNamespace()
    service._provider=lambda *args:SimpleNamespace(metadata={'avatar':{'drivers':['idle','phonetic'],'realtime_controls':{'channels':{}},'realtime_audio':{'schema':'pcm'}}})
    stopped=asyncio.Event()
    async def run(self):await stopped.wait()
    monkeypatch.setattr(PreviewPipeline,'run',run)
    session=service.start_preview(scope,None,asset_id=asset['id'],model_id='lam',key='new-preview',controls={'expression':'smile','intensity':0,'blink':False,'nod':False})
    assert session['settings']['preview'] is True and session['settings']['syncAudio'] is False
    assert session['settings']['blink'] is False and session['settings']['speechNod'] is False and session['settings']['intensity']==0
    assert service.live[session['id']]['pipeline'].input_started is None
    with pytest.raises(StudioRepositoryError) as active:service.start_preview(scope,None,asset_id=asset['id'],model_id='lam',key='another',controls={})
    assert active.value.code=='avatar_live_active'
    task=service.live[session['id']]['task'];task.cancel();await asyncio.gather(task,return_exceptions=True)

@pytest.mark.asyncio
async def test_preview_control_validates_declaration_and_unknown_is_never_replayed(monkeypatch):
    import httpx
    from ai2apps.avatar.preview import PreviewPipeline
    declaration={'schema':'ai2apps.avatar-controls/v1','channels':{'look.target':{'fields':{'x':{'type':'number','required':True,'min':-1,'max':1},'y':{'type':'number','required':True,'min':-1,'max':1}}}}}
    model=SimpleNamespace(id='lam',metadata={'avatar':{'realtime_controls':declaration}})
    monkeypatch.setattr('ai2apps.model_providers.list_package_models',lambda runtime:[model])
    monkeypatch.setattr('ai2apps.model_invocation._worker_url',lambda *a:'http://worker/control')
    state={};session={'id':'preview','modelId':'lam','settings':{}}
    p=PreviewPipeline(SimpleNamespace(runtime=object()),{},None,session,state);p.worker_headers={}
    calls=[]
    class Client:
        async def post(self,*args,**kwargs):
            calls.append(kwargs);raise httpx.ReadTimeout('uncertain')
    p.client=Client()
    with pytest.raises(StudioRepositoryError):await p.control('look.target',{'x':2,'y':0})
    assert not calls
    with pytest.raises(StudioRepositoryError) as unknown:await p.control('look.target',{'x':.5,'y':0})
    assert unknown.value.code=='avatar_control_unknown' and len(calls)==1
    with pytest.raises(StudioRepositoryError):await p.control('look.target',{'x':.5,'y':0})
    assert len(calls)==1 and p.control_sequence==0


def test_gaussian_shared_assets_keep_actual_mount_and_job_scope(store):
    from pathlib import Path
    from copy import deepcopy
    import yaml
    from ai2apps.studio.capability_broker import StudioCapabilityBroker
    from ai2apps.studio.repository import StudioRepository
    from ai2apps.studio.avatar import jobs_for_mount
    repo,owner=store
    declaration=yaml.safe_load((Path(__file__).resolve().parents[1]/'packages/ai2apps-avatar-studio-suite/app.yaml').read_text())['mini_apps'][1]
    declaration={**declaration,'provider':{'appId':'provider','digest':'current'}}
    mounts={host:{'entry_source':'mini_entry','app_key':'provider','effective_digest':'current','context':{'miniAppId':declaration['id'],'studioId':host,'studioInstanceId':host+'-instance'}} for host in ['ai2apps.video-studio','ai2apps.imagine-studio']}
    extension=SimpleNamespace(mount_entry=lambda key,**kwargs:mounts[key],list_studio_mini_apps=lambda host,**kwargs:[declaration])
    runtime=SimpleNamespace(extension_manager=extension,database=repo.database,video_tasks=None)
    broker=StudioCapabilityBroker(runtime);principal=SimpleNamespace(actor_user_id=owner['actor_id'],installation_id=owner['installation_id'])
    asset,_=repo.create(owner,name='Shared Gaussian',model_id='lam',key='shared-hosts',fingerprint='unchanged')
    repository=StudioRepository(repo.database);runs={}
    for host in mounts:
        mounted,scope=authorize(broker,host,host,principal)
        assert scope['studio_id']==host and scope['app_instance_id']==host+'-instance'
        assert repo.asset(scope,asset['id'])==asset
        runs[host]=repository.create_run(**scope,mini_app_id=mounted.declaration['id'],mini_app_version=mounted.declaration['version'],placement='inline',title='Owned output',input_data={'avatarOperation':'asset_video_preparation','assetId':asset['id']})['id']
    assert len(repo.assets(owner))==1
    for host in mounts:
        assert [r['id'] for r in jobs_for_mount(broker,host,host,principal)['items']]==[runs[host]]
    with pytest.raises(StudioCapabilityError) as mismatch:authorize(broker,'ai2apps.imagine-studio','ai2apps.video-studio',principal)
    assert mismatch.value.code=='mount_scope_mismatch'
    mounts['ai2apps.imagine-studio']['effective_digest']='retired'
    with pytest.raises(StudioCapabilityError) as stale:authorize(broker,'ai2apps.imagine-studio','ai2apps.imagine-studio',principal)
    assert stale.value.code=='mount_provider_changed'
    mounts['ai2apps.imagine-studio']['effective_digest']='current'
    mounts['ai2apps.imagine-studio']['context']['studioInstanceId']=''
    with pytest.raises(StudioCapabilityError) as missing:authorize(broker,'ai2apps.imagine-studio','ai2apps.imagine-studio',principal)
    assert missing.value.code=='studio_output_scope_missing'


def test_gaussian_model_context_and_setup_follow_invoking_studio(monkeypatch):
    from ai2apps.provisioning.profiles import CapabilityProfileRegistry
    from ai2apps.avatar.workspace import ModelInvocationContext
    monkeypatch.setattr(ModelInvocationContext,'from_principal',staticmethod(lambda principal,**kwargs:kwargs))
    service=object.__new__(AvatarWorkspace);profiles=CapabilityProfileRegistry()
    for host in ['ai2apps.imagine-studio','ai2apps.video-studio']:
        context=service._context(object(),{'app_instance_id':'owned-instance','studio_id':host},'asset')
        assert context['consumer_app_id']==host and context['app_instance_id']=='owned-instance'
        for capability in ['avatar.asset_creation','avatar.live','video.lip_sync']:
            assert profiles.capability(host,capability)['profiles']


def test_framed_preview_crops_display_without_altering_asset_coordinates(tmp_path):
    from ai2apps.avatar.preview_image import framed_preview
    from PIL import ImageDraw
    directory=tmp_path/'avatar';directory.mkdir()
    preview=Image.new('RGB',(1200,676),'white');draw=ImageDraw.Draw(preview);draw.rectangle((800,120,1000,600),fill='navy');preview.save(directory/'preview.png')
    original=(directory/'preview.png').read_bytes();data=framed_preview(directory)
    with Image.open(io.BytesIO(data)) as image:assert image.width<300 and 480<image.height<550
    assert (directory/'preview.png').read_bytes()==original

@pytest.mark.asyncio
async def test_legacy_phonetic_renderer_starts_basic_preview_without_realtime_controls(store,monkeypatch):
    from ai2apps.avatar.preview import PreviewPipeline
    repo,scope=store;asset,_=repo.create(scope,name='A',model_id='lam',key='legacy-preview',fingerprint='photo');asset=repo.update(scope,asset['id'],status='ready')
    service=object.__new__(AvatarWorkspace);service.repository=repo;service.live={};service.runtime=SimpleNamespace()
    service._provider=lambda *args:SimpleNamespace(metadata={'avatar':{'drivers':['idle','phonetic'],'realtime_audio':{'schema':'pcm'},'animation_controls':['expression','blink','nod']}})
    async def run(self):await asyncio.Event().wait()
    monkeypatch.setattr(PreviewPipeline,'run',run)
    session=service.start_preview(scope,None,asset_id=asset['id'],model_id='lam',key='old-version',controls={'expression':'smile','blink':False})
    assert session['settings']['preview'] and session['settings']['expression']=='smile' and session['settings']['blink'] is False
    task=service.live[session['id']]['task'];task.cancel();await asyncio.gather(task,return_exceptions=True)
