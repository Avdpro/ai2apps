"""Optional actor-owned body gestures; generated video never replaces live face/audio."""
from __future__ import annotations
import asyncio,hashlib,io,json,os,shutil,subprocess,uuid,zipfile
from pathlib import Path
import av
import numpy as np
from PIL import Image,ImageFilter
from ai2apps.studio.repository import StudioRepositoryError

ACTIONS={
 'point_left':('指左边','抬起一只前臂，伸出食指指向画面左侧'),
 'point_right':('指右边','抬起一只前臂，伸出食指指向画面右侧'),
 'palms_open':('摊手','双手在胸口以下小幅摊开，掌心向上'),
 'wave':('摆手','在胸口以下用一只手小幅摆手'),
 'thumbs_up':('点赞','在胸口以下用一只手做点赞手势'),
 'greeting':('作揖','双手在胸口以下合拢作揖'),
 'clap':('鼓掌','双手在胸口以下轻轻鼓掌两次'),
}

def prompt(action):
    if action not in ACTIONS:raise StudioRepositoryError('gesture_invalid','Choose a supported gesture')
    return ('固定镜头，同一个人、同一服装和背景。脸正对镜头，闭嘴，不说话。头部、颈部、躯干、上臂和肩膀保持原来的位置和角度，灯光不变。只移动前臂和手，手始终在胸口以下，不遮挡脸和脖子。先保持输入图的默认姿势，然后'+ACTIONS[action][1]+'，停顿一下，再把双手放回输入图中的原位置。开始和结束都严格回到同一默认姿势。')

def model_catalog(runtime,actor_id=''):
    from ai2apps.model_providers import list_package_models
    from ai2apps.video_policy import accepts_video_inputs, effective_video_capabilities, is_temporarily_disabled_video_model

    frames = {("text", "prompt"): 1, ("image_url", "first_frame"): 1, ("image_url", "last_frame"): 1}
    items = []
    for model in list_package_models(runtime, model_type="video_generation"):
        if is_temporarily_disabled_video_model(model):
            continue
        caps = effective_video_capabilities(model)
        if any(accepts_video_inputs(combo, frames) for combo in caps.get("content_combinations", ())):
            items.append({"id": model.id, "label": model.display_name, "ready": model.checkpoint_ready,
                          "sourceType": "package", "billingSource": "local_compute",
                          "resolutions": caps["geometry"]["resolutions"]})
    return sorted(items, key=lambda m: (not m["ready"], m["label"]))


def root_for(service,scope,asset_id):
    asset=service.repository.asset(scope,asset_id)
    if asset['status']!='ready' or not asset['metadata'].get('hasBody'):raise StudioRepositoryError('gesture_body_required','Choose a completed avatar with its original body',status_code=409)
    root=service.repository.directory(scope,asset_id)/'gestures';root.mkdir(exist_ok=True,mode=0o700)
    return asset,root

def record(root,identifier):
    if not isinstance(identifier,str) or len(identifier)!=40 or not identifier.startswith('gesture_') or any(c not in '0123456789abcdef' for c in identifier[8:]):raise StudioRepositoryError('gesture_not_found','Gesture not found',status_code=404)
    path=root/identifier/'record.json'
    if not path.is_file():raise StudioRepositoryError('gesture_not_found','Gesture not found',status_code=404)
    return path,json.loads(path.read_text())

def save(path,value):
    temporary=path.with_suffix('.'+uuid.uuid4().hex+'.partial');temporary.write_text(json.dumps(value,ensure_ascii=False));temporary.replace(path)

def items(service,scope,asset_id):
    _,root=root_for(service,scope,asset_id);result=[]
    for path in sorted(root.glob('gesture_*/record.json')):
        value=json.loads(path.read_text());task=service.runtime.video_tasks.get(value['taskId'],actor_id=scope['actor_id'])
        result.append({**value,'task':task})
    return result

async def generate(service,scope,principal,mounted,*,asset_id,model_id,action,key):
    asset,root=root_for(service,scope,asset_id);text=prompt(action)
    if not isinstance(key,str) or not 1<=len(key)<=128:raise StudioRepositoryError('gesture_key_invalid','A request key is required')
    selected=next((m for m in model_catalog(service.runtime,principal.actor_user_id) if m['id']==model_id),None)
    if not selected or not selected['ready']:raise StudioRepositoryError('gesture_model_unavailable','Configure the selected first/last-frame video model',status_code=409)
    if any(s['status'] in {'starting','running','stopping'} for s in service.repository.sessions(scope)):raise StudioRepositoryError('avatar_live_active','Stop live output before generating gestures',status_code=409)
    from ai2apps.video_policy import effective_video_capabilities
    model=service.runtime.video_tasks._model(model_id);caps=effective_video_capabilities(model);defaults=caps['defaults']
    identity=hashlib.sha256(json.dumps([scope['actor_id'],scope['installation_id'],asset_id,key]).encode()).hexdigest()
    fingerprint=hashlib.sha256(json.dumps([asset['revision'],model_id,action]).encode()).hexdigest()
    identifier='gesture_'+identity[:32];folder=root/identifier;folder.mkdir(exist_ok=True,mode=0o700);path=folder/'record.json'
    if path.exists():
        old=json.loads(path.read_text())
        if old['fingerprint']!=fingerprint:raise StudioRepositoryError('gesture_key_conflict','This request key belongs to another gesture',status_code=409)
        return old
    photo=(root.parent/'portrait.png').read_bytes()
    with Image.open(io.BytesIO(photo)) as image:ratio=image.width/image.height
    ratios=caps['geometry']['ratios'];aspect=min(ratios,key=lambda r:abs(float(r.split(':')[0])/float(r.split(':')[1])-ratio)) if ratios else defaults.get('ratio')
    resolution=defaults.get('resolution')
    pixel_sizes=[]
    for value in caps['geometry']['resolutions']:
        parts=str(value).lower().split('x')
        if len(parts)==2 and all(part.isdecimal() for part in parts):pixel_sizes.append((value,int(parts[0]),int(parts[1])))
    if pixel_sizes:
        resolution,w,h=min(pixel_sizes,key=lambda item:(round(abs(item[1]/item[2]-ratio),2),abs(item[1]*item[2]-1024*576)))
        if abs(w/h-ratio)>.05:raise StudioRepositoryError('gesture_geometry_unsupported','Choose a video model supporting the portrait aspect ratio')
    request={'model':model_id,**defaults,'resolution':resolution,'ratio':aspect,'duration':5,'seed':42,'content':[

        {'type':'text','role':'prompt','text':text},
        {'type':'image_url','role':'first_frame','image_url':{'url':'multipart://first'}},
        {'type':'image_url','role':'last_frame','image_url':{'url':'multipart://last'}}]}
    task=await service.runtime.video_tasks.create(request,actor_id=principal.actor_user_id,invocation_actor_id=principal.actor_user_id,idempotency_key='avatar-gesture-'+identity,uploads={'first':('first.png',photo,'image/png'),'last':('last.png',photo,'image/png')})
    value={'id':identifier,'action':action,'label':ACTIONS[action][0],'modelId':model_id,'taskId':task['id'],'fingerprint':fingerprint,'assetRevision':asset['revision'],'status':'generated','accepted':False};save(path,value)
    from ai2apps.studio.avatar import reconcile_outputs
    repository=service.runtime_studio()
    with service.runtime.database.transaction(write=True) as db:
        row=db.execute("SELECT id FROM studio_runs WHERE actor_id=? AND installation_id=? AND app_instance_id=? AND studio_id=? AND json_extract(input_json,'$.videoTaskId')=?",(*[scope[k] for k in ['actor_id','installation_id','app_instance_id','studio_id']],task['id'])).fetchone()
        if row is None:repository.insert_run(db,**scope,mini_app_id=mounted.declaration['id'],mini_app_version=mounted.declaration['version'],placement='inline',title=asset['name']+' · '+value['label'],step_label='生成可选手势素材',input_data={'avatarOperation':'body_gesture','assetId':asset_id,'videoTaskId':task['id'],'modelId':model_id})
    reconcile_outputs(service.runtime,repository,scope)
    return value

async def prepare(service,scope,asset_id,identifier):
    asset,root=root_for(service,scope,asset_id);path,value=record(root,identifier)
    if any(s['status'] in {'starting','running','stopping'} for s in service.repository.sessions(scope)):raise StudioRepositoryError('avatar_live_active','Stop live output before preparing gestures',status_code=409)
    if value['assetRevision']!=asset['revision']:raise StudioRepositoryError('gesture_asset_changed','This avatar has changed; generate a new gesture',status_code=409)
    if value['status']=='prepared':return value
    row=service.runtime.video_tasks._row(value['taskId'],scope['actor_id'])
    if row is None or row['status']!='succeeded' or not row['artifact_id']:raise StudioRepositoryError('gesture_not_ready','Wait for gesture generation to complete',status_code=409)
    artifact=service.runtime.workspace.get_artifact(row['artifact_session_id'],row['artifact_id'])
    source=service.runtime.workspace.artifact_path(artifact)
    from ai2apps.avatar.native_devices import executable
    bridge=executable();tool=bridge.parent/'ai2apps-person-mask' if bridge else None
    if tool is None or not tool.is_file():raise StudioRepositoryError('gesture_preparation_unavailable','Update the desktop App to prepare body gestures',status_code=409)
    await asyncio.to_thread(prepare_material,source,root.parent/'asset.avatar',path.parent,tool)
    value.update(status='prepared',accepted=False);save(path,value);return value

def prepare_material(source,asset_path,directory,mask_tool):
    directory=Path(directory);directory.mkdir(exist_ok=True,parents=True)
    shutil.copy2(source,directory/'source.mp4')
    subprocess.run([str(mask_tool),'--input',str(directory/'source.mp4'),'--output',str(directory/'alpha.mp4')],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=300)
    with zipfile.ZipFile(asset_path) as bundle:
        comp=json.loads(bundle.read('manifest.json'))['composition'];body=Image.open(io.BytesIO(bundle.read('body.png'))).convert('RGBA');body.load()
    size=tuple(comp['size']);original=np.array(body);height,width=original.shape[:2]
    union=np.zeros((height,width),np.uint8);first=None;count=0
    with av.open(str(directory/'source.mp4')) as container:
        stream=container.streams.video[0];fps=float(stream.average_rate);duration=float(stream.duration*stream.time_base) if stream.duration else 0
        if not 1<=fps<=60 or not .2<=duration<=12:raise ValueError('Gesture must be a short video')
        for frame in container.decode(video=0):
            rgb=np.asarray(frame.to_image().resize(size,Image.Resampling.BILINEAR)).astype(np.int16)
            if first is None:first=rgb
            difference=np.max(np.abs(rgb-first),axis=2)>28
            difference[:min(height,int(comp['neck_seam'][1])+8)]=False
            union[difference]=255;count+=1
            if count>720:raise ValueError('Gesture has too many frames')
    if count<2:raise ValueError('Empty gesture')
    mask=Image.fromarray(union).filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(4))
    mask_array=np.array(mask);mask_array[:min(height,int(comp['neck_seam'][1])+8)]=0;Image.fromarray(mask_array).save(directory/'motion-mask.png')
    save(directory/'material.json',{'schema':'ai2apps.avatar-gesture/v1','size':list(size),'fps':fps,'duration':duration,'frames':count,'neckSeam':comp['neck_seam'],'sourceBody':'body.png','reviewRequired':True})

class Player:
    """One short gesture, driven by live PTS; preserves face pixels exactly."""
    def __init__(self,directory,asset_path,background):
        self.directory=Path(directory);self.material=json.loads((self.directory/'material.json').read_text());self.size=tuple(self.material['size']);self.started=None;self.closed=False;self.crop=None
        self.video=av.open(str(self.directory/'source.mp4'));self.alpha=av.open(str(self.directory/'alpha.mp4'));self.frames=self.video.decode(video=0);self.alphas=self.alpha.decode(video=0);self.current=None;self.current_alpha=None;self.next=None
        self.mask=np.asarray(Image.open(self.directory/'motion-mask.png').convert('L'),np.float32)/255
        self.background=np.array({'green':[0,255,0],'white':[255,255,255],'black':[0,0,0]}[background],np.float32)
        with zipfile.ZipFile(asset_path) as z:self.body=np.array(Image.open(io.BytesIO(z.read('body.png'))).convert('RGBA'))
        self.base=self.body[:,:,:3].astype(np.float32)*self.body[:,:,3:]/255.+self.background*(1-self.body[:,:,3:]/255.)
    def close(self):
        if not self.closed:self.video.close();self.alpha.close();self.closed=True
    def locate(self,live):
        h,w=live.shape[:2];H,W=self.base.shape[:2]
        if h>H or w>W:raise ValueError('Live frame does not match the avatar canvas')
        yy,xx=np.nonzero(self.body[:,:,3]>15)
        if not len(xx):raise ValueError('Avatar body has no alpha')
        x=max(0,int(xx.min())-24)//2*2;y=min(H,int(yy.max())+26)//2*2-h
        # Static lower-body pixels bind the existing tight Worker crop to its asset canvas.
        patch=live[-min(80,h):].astype(np.float32);best=(float('inf'),None)
        for dx in range(-32,33,2):
            for dy in range(-32,33,2):
                x0=x+dx;y0=y+dy
                if min(x0,y0)<0 or x0+w>W or y0+h>H:continue
                candidate=self.base[y0+h-len(patch):y0+h,x0:x0+w]
                error=float(np.mean(np.abs(candidate[::4,::4]-patch[::4,::4])))
                if error<best[0]:best=(error,(x0,y0,x0+w,y0+h))
        if best[1] is None or best[0]>8:raise ValueError('Body alignment could not be verified')
        self.crop=best[1]
    def apply(self,jpeg,pts):
        if self.closed:return jpeg
        if self.started is None:self.started=pts
        t=(pts-self.started)/1e6
        if t>=self.material['duration']:self.close();return jpeg
        source=Image.open(io.BytesIO(jpeg));transparent=source.mode=='RGBA'
        rgba=np.array(source.convert('RGBA')) if transparent else None
        live=np.array(source.convert('RGB'))
        if transparent:live=np.rint(live.astype(np.float32)*rgba[:,:,3:]/255+self.background*(1-rgba[:,:,3:]/255)).astype(np.uint8)
        if self.crop is None:self.locate(live)
        while self.next is None or self.next[0]<=t:
            if self.next is not None:self.current,self.current_alpha=self.next[1:]
            try:
                frame=next(self.frames);alpha=next(self.alphas);self.next=(float(frame.time or 0),frame,alpha)
            except StopIteration:self.next=(float('inf'),None,None);break
        if self.current is None:return jpeg
        x0,y0,x1,y1=self.crop
        mask=self.mask[y0:y1,x0:x1]
        yy,xx=np.nonzero(mask>0)
        if not len(xx):return jpeg
        left,right,top,bottom=int(xx.min()),int(xx.max())+1,int(yy.min()),int(yy.max())+1
        box=(x0+left,y0+top,x0+right,y0+bottom);patch_size=(right-left,bottom-top)
        def region(frame,gray=False):
            image=frame.to_image()
            if gray:image=image.convert('L')
            sx=image.width/self.size[0];sy=image.height/self.size[1]
            return np.asarray(image.resize(patch_size,Image.Resampling.BILINEAR,box=(box[0]*sx,box[1]*sy,box[2]*sx,box[3]*sy)),np.float32)
        rgb=region(self.current);alpha=region(self.current_alpha,True)[...,None]/255
        body=self.body[box[1]:box[3],box[0]:box[2]]
        color_difference=np.max(np.abs(rgb-body[:,:,:3].astype(np.float32)),axis=2)
        stable=np.clip((60-color_difference)/30,0,1)[...,None]
        alpha=np.maximum(alpha,body[:,:,3:].astype(np.float32)/255*stable)
        generated=rgb*alpha+self.background*(1-alpha)
        fade=max(0,min(1,t/.2,(self.material['duration']-t)/.2))
        blend=mask[top:bottom,left:right,None]*fade
        result=live.copy();patch=live[top:bottom,left:right]
        result[top:bottom,left:right]=np.rint(np.clip(patch*(1-blend)+generated*blend,0,255)).astype(np.uint8)
        out=io.BytesIO()
        if transparent:
            old_alpha=rgba[top:bottom,left:right,3:].astype(np.float32)/255
            new_alpha=old_alpha*(1-blend)+alpha*blend
            premult=rgba[top:bottom,left:right,:3].astype(np.float32)*old_alpha*(1-blend)+rgb*alpha*blend
            patch=np.concatenate([np.divide(premult,new_alpha,out=np.zeros_like(premult),where=new_alpha>1e-6),new_alpha*255],axis=2)
            rgba[top:bottom,left:right]=np.rint(np.clip(patch,0,255)).astype(np.uint8)
            Image.fromarray(rgba).save(out,format='PNG',compress_level=1)
        else:Image.fromarray(result).save(out,format='JPEG',quality=90)
        return out.getvalue()

async def apply_live(state,jpeg,pts):
    player=state.get('gesture')
    if player is None or player.closed:return jpeg
    try:return await asyncio.to_thread(player.apply,jpeg,pts)
    except Exception:
        player.close();state['gestureError']='gesture_alignment_failed';return jpeg
