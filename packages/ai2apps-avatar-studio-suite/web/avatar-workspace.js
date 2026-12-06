/* Asset workspace uses the same mount-bound bridge as Talking Portrait. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const t = (...args) => window.AvatarI18n.t(...args);
  let data = {assets:[],providers:[],sessions:[]}, busy = false, loading = false;
  let assetsView='list',previewSession=null,detailAsset=null,detailTimer=null,lookTimer=null,lookActive=false,controlBusy=false,controlFlight=Promise.resolve(),previewControlUnknown=false;
  let mode = 'assets', draftAssetId = null, selectedAssetId = null, creationKey = null;
  let photo = null, photoUrl = null, liveUrl = null, timer = null, previewTimer = null;
  let selectedSession = null, liveKey = null, videoKey = null, videoInputMode = 'asset', initialized=false, framingPreference=null, savedAudioId=null, savedAudioName="", audioPreviewUrl=null;
  let videoRendererPreference=null,videoRefinerPreference=null,liveMouthPreference=null,liveBufferMode=null,liveBuffers={phonetic:120,audio:500},liveBackground=null;
  window.AvatarWorkspaceSelection={asset:()=>readyAsset(),session:()=>activeSession(),perform:(...a)=>perform(...a),call:(...a)=>call(...a),status:(...a)=>status(...a)};
  let nativeDeviceState=null,nativeDeviceWatch=null;
  let mobileHost=false;
  window.addEventListener('message',event=>{if(event.source===window.parent&&event.data?.type==='ai2apps:studio-connected'&&event.data.version===1)mobileHost=event.data.mobile===true;});
  const images = new Map();
  const bridge = () => window.AvatarMiniBridge;
  const call = (operation, fields = {}) => bridge().call(`avatar.workspace.${operation}`, fields);
  const readyAsset = () => data.assets.find(asset => asset.id === selectedAssetId && asset.status === 'ready');
  const activeSession = () => data.sessions.find(session => ['starting','running','stopping'].includes(session.status));
  const status = message => { $('workspace-status').textContent = message; };
  function setMode(value) {
    const previousMode=mode;
    mode = ['assets','video','live'].includes(value) ? value : 'video';
    for (const name of ['assets','video','live']) {
      $(`workspace-${name}`).hidden = name !== mode;
      const button = $(`workspace-tab-${name}`);
      button.setAttribute('aria-selected', String(name === mode));button.tabIndex = name === mode ? 0 : -1;
    }
    if (mode === 'live') schedulePreview();
    else clearTimeout(previewTimer);
    if(mode!=='assets')stopDetailPreview().catch(()=>{});
    else if(bridge()?.lamDock){
      if(assetsView==='list')bridge().display('list');
      else if(assetsView==='detail' && previousMode!=='assets')showDetailImage().catch(error=>status(error.message));
    }
    syncAssetPages();
    window.ai2appsSaveDraft?.().catch(() => {});
  }
  function sync() {
    const draft = data.assets.find(asset => asset.id === draftAssetId);
    const construction = data.providers.filter(provider => provider.reconstruction);
    const previous = $('asset-provider').value;
    $('asset-provider').replaceChildren(...construction.map(provider => new Option(provider.label + (provider.ready ? '' : t('needsSetup')), provider.id)));
    if (construction.some(provider => provider.id === previous)) $('asset-provider').value = previous;
    $('asset-provider').disabled = busy || !construction.length;
    for(const id of ['asset-configure','live-configure','asset-video-configure'])$(id).disabled=busy||!bridge()?.connected;
    $('asset-create').textContent = t(draft ? 'workspaceContinue' : 'workspaceCreate');
    $('asset-create').disabled = busy || !bridge()?.connected || (!photo && !draft) || window.AvatarPoseDraft?.canBuild()===false || (draft && ['queued','creating','ready'].includes(draft.status));
    $('asset-name').disabled = busy || !!draft;
    $('asset-photo').disabled = busy || !!draft;
    photoSlot.update({disabled:busy||!!draft||window.AvatarPoseDraft?.active()===true,preview:photoUrl||images.get(draftAssetId)||'',name:photo?.name||draft?.name||'',label:t('workspacePhoto'),clearLabel:t('remove')});
    $('asset-reset').hidden = !draft && !photo;
    $('asset-reset').disabled = busy||window.AvatarPoseDraft?.active()===true;
    $('asset-import').disabled = busy || !bridge()?.connected;
    const asset = readyAsset();
    $('asset-selection').textContent = asset ? t('workspaceSelected',{name:asset.name}) : t('workspaceNoSelection');
    $('asset-use-video').disabled = busy || !asset;$('asset-rebuild').disabled=busy||!asset||window.AvatarPoseDraft?.active()===true;
    for(const [id,items] of [['asset-video-renderer',data.providers.filter(p=>p.animation)],['asset-video-refiner',data.refiners||[]]]) {
      const previous=(id==='asset-video-renderer'?videoRendererPreference:videoRefinerPreference)||$(id).value;$(id).replaceChildren(...items.map(p=>new Option(p.label,p.id)));
      if(items.some(p=>p.id===previous))$(id).value=previous;else if(id==='asset-video-refiner'){const preferred=items.find(p=>p.id.includes('wav2lip'));if(preferred)$(id).value=preferred.id;}
      $(id).disabled=busy;
    }
    const job=bridge()?.job;
    const active=job&&!['succeeded','failed','cancelled','expired'].includes(job.status);
    $('asset-video-submit').disabled=busy||!asset||!bridge()?.connected||active||!savedAudioId;
    $('asset-video-cancel').disabled=busy||!active;
    $('asset-video-retry').disabled=busy||!job||!['failed','cancelled','expired'].includes(job.status);
    $('asset-video-intensity-value').value=Math.round(Number($('asset-video-intensity').value)*100)+'%';
    $('asset-video-status').textContent=job?(job.error?.message||job.detail||job.status):'';
    const hasBody=asset?.metadata?.hasBody===true;
    $('asset-video-framing').options[0].disabled=!hasBody;
    $('asset-video-framing').value=framingPreference==='head'?'head':hasBody?'body':'head';
    $('asset-video-framing').disabled=busy||active;for(const name of ['expression','intensity','blink','nod'])$('asset-video-'+name).disabled=busy||active||!data.providers.find(p=>p.id===$('asset-video-renderer').value)?.animationControls?.includes(name);
    const geometry=$('asset-video-framing').value==='body'?asset?.metadata?.composition?.size:[512,512];
    $('asset-video-limits').textContent=t('workspaceAssetVideoLimitsDynamic',{width:geometry?.[0]||512,height:geometry?.[1]||512});
    $('asset-video-audio').disabled=busy;
    $('video-input-mode').disabled=busy;
    const liveProviders = data.providers.filter(provider => provider.live);
    const previousLive = $('live-provider').value;
    $('live-provider').replaceChildren(...liveProviders.map(provider => new Option(provider.label + (provider.ready ? '' : t('needsSetup')),provider.id)));
    if (liveProviders.some(provider => provider.id === previousLive)) $('live-provider').value = previousLive;
    $('live-provider').disabled = busy || !!activeSession() || !liveProviders.length;
    const session = activeSession();selectedSession = session?.id || null;
    const liveProvider=data.providers.find(p=>p.id===$('live-provider').value);
    $('live-start').disabled = busy || !asset || !!session || !bridge()?.connected;
    $('live-stop').disabled = busy || !session;
    $('live-device-use').disabled=busy||!!session||nativeDeviceState?.camera!==true;
    if($('live-device-use').checked&&(!nativeDeviceState?.camera||($('live-audio').checked&&$('live-sync-audio').checked&&!nativeDeviceState?.microphone)))$('live-start').disabled=true;
    $('live-device-check').disabled=busy||!bridge()?.connected;
    $('live-device-setup').disabled=busy||!!session||!bridge()?.connected;
    if(!session){$('live-output-address').value='';$('live-output-address').hidden=true;}
    $('live-window').disabled=busy||!session;
    if(!session&&!liveProvider?.audioPipeline&&!liveProvider?.realtimeAudio)$('live-audio').checked=false;
    $('live-audio').disabled=busy||!!session||!(liveProvider?.audioPipeline||liveProvider?.realtimeAudio);
    const previousRefiner=liveMouthPreference||$('live-refiner').value;
    const mouthModes=[...(liveProvider?.realtimeAudio?[{id:'phonetic',label:t('workspaceFastMouth')}]:[]),...(data.refiners||[]).filter(p=>p.liveAudio===true&&p.id.includes('wav2lip'))];
    $('live-refiner').replaceChildren(...mouthModes.map(p=>new Option(p.label,p.id)));
    if(mouthModes.some(p=>p.id===previousRefiner))$('live-refiner').value=previousRefiner;
    if($('live-audio').checked&&!mouthModes.length)$('live-start').disabled=true;
    const nextBufferMode=$('live-refiner').value==='phonetic'?'phonetic':'audio';
    if(liveBufferMode!==nextBufferMode){
      if(liveBufferMode!==null)liveBuffers[liveBufferMode]=Number($('live-buffer').value);
      $('live-buffer').value=liveBuffers[nextBufferMode];liveBufferMode=nextBufferMode;
    }
    document.querySelector('label[for="live-buffer"]').textContent=t(nextBufferMode==='phonetic'?'workspaceFastBuffer':'workspaceLiveBuffer');
    $('live-buffer').min=nextBufferMode==='phonetic'?'120':'0';
    if(Number($('live-buffer').value)<Number($('live-buffer').min))$('live-buffer').value=$('live-buffer').min;
    const fastAudio=$('live-audio').checked&&$('live-refiner').value==='phonetic';
    $('live-speech-nod-label').hidden=!(fastAudio&&liveProvider?.speechNod);$('live-speech-nod').disabled=busy||!!session||!fastAudio||!liveProvider?.speechNod;
    $('live-sync-label').hidden=!fastAudio;$('live-sync-audio').disabled=busy||!!session||!fastAudio;
    $('live-refiner').disabled=busy||!!session;$('live-buffer').disabled=busy||!!session||(fastAudio&&!$('live-sync-audio').checked);
    $('live-output').disabled = busy || session?.status !== 'running';
    $('live-background').disabled = busy || !!session;
    const presentation=liveProvider?.liveComposition&&(!$('live-audio').checked||fastAudio);
    for(const id of ['live-canvas','live-smoothing','live-background-file','live-background-clear'])$(id).disabled=busy||!!session||!presentation;
    $('live-background-name').textContent=liveBackground?.assetId===selectedAssetId?liveBackground.name:'';
    $('live-status').textContent = session ? t(`workspaceLive_${session.status}`) : t('workspaceLiveStopped');
    $('live-idle-note').textContent = t(fastAudio&&!$('live-sync-audio').checked?'workspaceDirectVideoNote':'workspaceIdleNote');
    renderLibrary();syncAssetPages();window.AvatarPoseDraft?.sync();
  }
  async function thumbnail(asset,element) {
    if (images.has(asset.id)) {element.src = images.get(asset.id);return;}
    try {
      const blob = await call('image',{assetId:asset.id,kind:asset.status === 'ready' ? 'preview' : 'portrait'});
      const url = URL.createObjectURL(blob);images.set(asset.id,url);
      if (element.isConnected) {element.src = url;element.hidden=false;}
    } catch (_) {element.hidden = true;}
  }
  let rendered = '';
  function renderLibrary() {
    const signature = JSON.stringify([data.assets,selectedAssetId,busy]);
    if (signature === rendered) return;rendered = signature;
    const list = $('asset-library');list.replaceChildren();
    $('asset-empty').hidden = !!data.assets.length;
    for (const asset of data.assets) {
      const card = document.createElement('article');card.className = 'avatar-asset' + (asset.id === selectedAssetId ? ' selected' : '');
      const select = document.createElement('button');select.type = 'button';select.className = 'asset-select';
      select.setAttribute('aria-label',t('workspaceSelectAsset',{name:asset.name}));select.setAttribute('aria-pressed',String(asset.id === selectedAssetId));select.disabled = busy;
      const image = document.createElement('img');image.alt = asset.name;image.width = image.height = 88;
      const composition=asset.metadata?.composition;if(composition?.size&&composition?.head_to_canvas){const m=composition.head_to_canvas;const r=composition.render_size||[512,512];const x=(m[0][0]*r[0]/2+m[0][1]*r[1]/2+m[0][2])/composition.size[0];image.style.objectPosition=`${Math.max(0,Math.min(1,x))*100}% center`;}
      const title = document.createElement('strong');title.textContent = asset.name;
      const detail = document.createElement('span');detail.textContent = t(`workspaceAsset_${asset.status}`);
      select.append(image,title,detail);
      select.onclick = () => {
        selectedAssetId = asset.id;videoKey=null;framingPreference=null;window.dispatchEvent(new Event('avatar-selection-changed'));
        if (['draft','failed','interrupted','cancelled'].includes(asset.status)) {
          draftAssetId = asset.id;$('asset-name').value = asset.name;
        }
        assetsView=['draft','failed','interrupted','cancelled','queued','creating'].includes(asset.status)?'create':'detail';
        detailAsset=null;sync();if(assetsView==='detail')showDetailImage().catch(error=>status(error.message));window.ai2appsSaveDraft?.().catch(() => {});
      };
      card.append(select);
      const remove = document.createElement('button');remove.type = 'button';remove.className = 'asset-delete';remove.textContent = t('workspaceDelete');
      remove.setAttribute('aria-label',t('workspaceDeleteAsset',{name:asset.name}));remove.disabled = busy;
      remove.onclick = async () => {
        const dialog = $('asset-delete-dialog');$('asset-delete-message').textContent = t('workspaceDeleteQuestion',{name:asset.name});
        dialog.showModal();
        const closed = () => {dialog.removeEventListener('close',closed);if(dialog.returnValue === 'delete')perform(async()=>{
          await call('delete',{assetId:asset.id});
          if (draftAssetId === asset.id) draftAssetId = null;
          if (selectedAssetId === asset.id) selectedAssetId = null;
          const url = images.get(asset.id);if(url)URL.revokeObjectURL(url);images.delete(asset.id);
          await refresh();status(t('workspaceDeleted'));
        });};dialog.addEventListener('close',closed);
      };
      card.append(remove);list.append(card);
      // Serialize thumbnail traffic with the existing Host bridge.
      if (images.has(asset.id)) image.src = images.get(asset.id);
    }
    scheduleThumbnail();
  }
  async function scheduleThumbnail() {
    if (loading || busy) return;
    const cards = [...$('asset-library').querySelectorAll('.asset-select img')];
    const missing = data.assets.findIndex((asset,i)=>cards[i] && !images.has(asset.id));
    if (missing < 0) return;
    await thumbnail(data.assets[missing],cards[missing]);
  }
  async function refresh() {
    if (!bridge()?.connected || loading) return;
    loading = true;
    try {const next=await call('state');
      for(const [id,url] of images) {
        const old=data.assets.find(a=>a.id===id),fresh=next.assets.find(a=>a.id===id);
        if(!fresh||old?.status!==fresh.status||old?.revision!==fresh.revision){URL.revokeObjectURL(url);images.delete(id);}
      }
      data=next;
      const draft=data.assets.find(asset=>asset.id===draftAssetId);
      if(draftAssetId&&(!draft||draft.status==='ready')){draftAssetId=null;if(assetsView==='create'&&draft?.status==='ready'){assetsView='detail';detailAsset=null;status(t('workspaceAsset_ready'));showDetailImage().catch(()=>{});}}
      if(assetsView==='detail'&&!data.assets.some(asset=>asset.id===selectedAssetId)){assetsView='list';stopDetailPreview().catch(()=>{});}
      if (!selectedAssetId) selectedAssetId = data.assets.find(asset=>asset.status==='ready')?.id || null;
      sync();window.dispatchEvent(new Event("avatar-workspace-state"));
    } finally {loading = false;}
    scheduleThumbnail();
  }
  async function configure(capability) {
    await window.ai2appsSaveDraft?.();const result=await bridge().call('setup',{capability});await refresh();
    status(t(['configured','already_ready'].includes(result?.outcome)?'workspaceConfigured':'workspaceSetupCancelled'));
  }
  async function perform(action) {
    if (busy) return;
    busy = true;sync();
    try {await action();}
    catch (error) {status(error.message);}
    finally {busy = false;sync();}
  }
  for(const [id,capability] of [['asset-configure','avatar.asset_creation'],['live-configure','avatar.live'],['live-lip-configure','video.lip_sync'],['asset-video-configure','video.lip_sync']])$(id).onclick=()=>perform(async()=>{
    await configure(id==='live-lip-configure'&&$('live-refiner').value==='phonetic'?'avatar.live':capability);
  });
  function selectAssetPhoto(file){
    const ext=String(file?.name||'').split('.').pop().toLowerCase();
    const type=file?.type||({png:'image/png',jpg:'image/jpeg',jpeg:'image/jpeg',webp:'image/webp'}[ext]);
    if(!['image/png','image/jpeg','image/webp'].includes(type))throw Error(t('imageType'));
    if(!file?.size||file.size>20*1024*1024)throw Error(t('imageSize'));
    const selected=new File([file],file.name||'portrait.png',{type});
    if(photoUrl)URL.revokeObjectURL(photoUrl);
    photo=selected;photoUrl=URL.createObjectURL(photo);creationKey=null;
    if(!$('asset-name').value.trim())$('asset-name').value=photo.name.replace(/\.[^.]+$/,'');
    window.dispatchEvent(new Event('avatar-photo-changed'));sync();
  }
  const photoSlot=window.AI2AppsAssetSlot.bind($('asset-photo-slot'),{
    kind:'image',disabled:()=>busy||!!draftAssetId||assetsView!=='create'||window.AvatarPoseDraft?.active()===true,
    select:selectAssetPhoto,
    choose:async input=>{
      if(!mobileHost){input.click();return null;}
      const result=await bridge().call('asset.pick',{accept:input.accept});
      return result?new File([result.body],result.name,{type:result.body.type}):null;
    },
    clear:()=>{photo=null;creationKey=null;if(photoUrl)URL.revokeObjectURL(photoUrl);photoUrl=null;$('asset-photo').value='';window.dispatchEvent(new Event('avatar-photo-changed'));sync();},
    drop:event=>{
      // Capture the authorized Studio drag reference before DataTransfer expires.
      const gallery=event.dataTransfer.getData('application/x-ai2apps-gallery-asset');
      const output=event.dataTransfer.getData('application/x-ai2apps-image-result');
      const reference=gallery?{source:'gallery',assetId:gallery}:output?{...JSON.parse(output),source:'image-output'}:null;
      if(!reference)throw Error(t('dropSupported'));
      return perform(async()=>{const result=await bridge().call('avatar.input.read',{kind:'image',reference});selectAssetPhoto(new File([result.body],result.name,{type:result.body.type}));});
    },
    error:error=>status(error.message)
  });
  window.AvatarPoseOwner={photo:()=>photo,select:selectAssetPhoto,sync,locked:()=>busy||!!draftAssetId,perform,status,call:(operation,fields)=>bridge().call(operation,fields)};
  $('asset-reset').onclick = () => {draftAssetId = null;photo = null;creationKey = null;$('asset-photo').value = '';$('asset-name').value = '';window.AvatarPoseDraft?.reset();$('asset-photo-preview').hidden = true;if(photoUrl)URL.revokeObjectURL(photoUrl);photoUrl = null;sync();window.ai2appsSaveDraft?.().catch(()=>{});};
  $('asset-create').onclick = () => perform(async () => {
    if (!draftAssetId) {
      if (!photo || !photo.size || photo.size > 20*1024*1024) throw new Error(t('imageSize'));
      creationKey ||= crypto.randomUUID();
      const asset = await call('draft',{name:$('asset-name').value.trim() || photo.name,file:photo,idempotencyKey:creationKey});
      draftAssetId = selectedAssetId = asset.id;
      await window.ai2appsSaveDraft?.();
    }
    const provider = data.providers.find(item=>item.id === $('asset-provider').value && item.reconstruction);
    if (!provider?.ready) {
      await configure('avatar.asset_creation');return;
    }
    await call('build',{assetId:draftAssetId,modelId:provider.id});
    await refresh();status(t('workspaceBuilding'));
  });
  $('asset-import').onclick = () => $('asset-bundle').click();
  $('asset-bundle').onchange = () => perform(async () => {
    const file = $('asset-bundle').files[0];if (!file) return;
    const asset = await call('import',{name:file.name.replace(/\.[^.]+$/,''),file,idempotencyKey:crypto.randomUUID()});
    selectedAssetId = asset.id;draftAssetId=null;assetsView='detail';detailAsset=null;await refresh();await showDetailImage();status(t('workspaceImported'));$('asset-bundle').value = '';
  });
  $('asset-rebuild').onclick=()=>perform(async()=>{
    const asset=readyAsset();if(!asset)return;
    const original=await call('image',{assetId:asset.id,kind:'portrait'});
    await stopDetailPreview();draftAssetId=null;creationKey=null;assetsView='create';window.AvatarPoseDraft?.reset();
    $('asset-name').value=asset.name.slice(0,110)+' · '+(document.documentElement.lang.startsWith('zh')?'新版本':'New version');
    selectAssetPhoto(new File([original],'portrait.png',{type:original.type||'image/png'}));
    await window.ai2appsSaveDraft?.();status(t('workspaceRebuildSaved'));
  });
  $('asset-use-video').onclick = () => perform(async () => {
    const asset = readyAsset();if (!asset) return;
    videoInputMode='asset';$('video-input-mode').value='asset';selectVideoMode();setMode('video');
    status(t('workspaceAssetVideoHint'));
  });
  function selectVideoMode() {
    videoInputMode=$('video-input-mode').value;
    $('asset-video-form').hidden=videoInputMode!=='asset';if($('avatar-form'))$('avatar-form').hidden=true;
    window.ai2appsSaveDraft?.().catch(()=>{});
  }
  $('video-input-mode').onchange=selectVideoMode;
  for(const id of ['asset-video-audio','asset-video-refiner','asset-video-renderer','asset-video-background','asset-video-framing','asset-video-expression','asset-video-intensity','asset-video-blink','asset-video-nod'])$(id).addEventListener('change',()=>{videoKey=null;videoRendererPreference=$('asset-video-renderer').value;videoRefinerPreference=$('asset-video-refiner').value;framingPreference=$('asset-video-framing').value;sync();window.ai2appsSaveDraft?.().catch(()=>{});});
  async function restoreAudio() {
    if(!savedAudioId)return;
    const blob=await call('audio.read',{audioId:savedAudioId});
    if(audioPreviewUrl)URL.revokeObjectURL(audioPreviewUrl);audioPreviewUrl=URL.createObjectURL(blob);
    $('asset-video-audio-preview').src=audioPreviewUrl;$('asset-video-audio-preview').hidden=false;$('asset-video-audio-name').textContent=savedAudioName;
  }
  $('asset-video-audio').addEventListener('change',()=>perform(async()=>{
    const audio=$('asset-video-audio').files[0];if(!audio)return;
    savedAudioId=null;savedAudioName='';$('asset-video-audio').value='';$('asset-video-audio-preview').pause();$('asset-video-audio-preview').hidden=true;$('asset-video-audio-name').textContent='';
    if(audioPreviewUrl)URL.revokeObjectURL(audioPreviewUrl);audioPreviewUrl=null;
    const saved=await call('audio.save',{audio});savedAudioId=saved.id;savedAudioName=saved.name;videoKey=null;
    await window.ai2appsSaveDraft?.();await restoreAudio();
  }));
  $('asset-video-intensity').addEventListener('input',()=>{$('asset-video-intensity-value').value=Math.round(Number($('asset-video-intensity').value)*100)+'%';});
  $('asset-video-form').onsubmit=event=>{event.preventDefault();perform(async()=>{
    const asset=readyAsset();if(!asset)throw new Error(t('workspaceNoSelection'));
    const renderer=data.providers.find(p=>p.id===$('asset-video-renderer').value&&p.animation);
    if(!renderer?.ready){await configure('avatar.live');return;}
    const refinerId=$('asset-video-refiner').value;
    if(!refinerId){await configure('video.lip_sync');return;}
    const audio=$('asset-video-audio').files[0];if(!audio&&!savedAudioId)throw new Error(t('workspaceChooseAudio'));
    videoKey ||= crypto.randomUUID();status(t('workspaceRenderingVideo'));
    const result=await call('video.generate',{assetId:asset.id,modelId:renderer.id,refinerId,audio,audioId:savedAudioId,idempotencyKey:videoKey,background:$('asset-video-background').value,framing:$('asset-video-framing').value,...(renderer.animationControls?.includes('expression')?{expression:$('asset-video-expression').value,intensity:Number($('asset-video-intensity').value),blink:$('asset-video-blink').checked,nod:$('asset-video-nod').checked}:{})});
    bridge().acceptJob(result);
    status(t('workspaceVideoQueued'));videoKey=null;
  });};
  $('asset-video-cancel').onclick=()=>perform(async()=>{const job=bridge().job;if(job)bridge().acceptJob(await bridge().call('avatar.cancel',{jobId:job.id}));});
  $('asset-video-retry').onclick=()=>perform(async()=>{const job=bridge().job;if(job)bridge().acceptJob(await bridge().call('avatar.retry',{jobId:job.id}));});
  window.addEventListener('avatar-job-changed',()=>sync());
  for(const id of ['live-audio','live-sync-audio','live-speech-nod','live-buffer','live-background','live-canvas','live-smoothing','live-provider','live-refiner'])$(id).addEventListener('change',()=>{if(id==='live-refiner')liveMouthPreference=$('live-refiner').value;if(id==='live-buffer'&&liveBufferMode)liveBuffers[liveBufferMode]=Number($('live-buffer').value);sync();window.ai2appsSaveDraft?.().catch(()=>{});});
  window.addEventListener('avatar-live-error',event=>{status(event.detail.message);refresh().catch(()=>{});});
  $('live-start').onclick = () => perform(async () => {
    const provider = data.providers.find(item=>item.id === $('live-provider').value && item.live);
    if (!provider?.ready) {await configure('avatar.live');return;}
    liveKey ||= crypto.randomUUID();
    const audio=$('live-audio').checked&&(provider.audioPipeline||provider.realtimeAudio);
    const driver=audio?($('live-refiner').value==='phonetic'?'phonetic':'audio'):'idle';
    const session=await call('live.start',{assetId:selectedAssetId,modelId:provider.id,idempotencyKey:liveKey,driver,background:$('live-background').value,...(['phonetic','idle'].includes(driver)&&provider.liveComposition?{canvas:$('live-canvas').value,mouthSmoothing:$('live-smoothing').value,backgroundId:liveBackground?.assetId===selectedAssetId?liveBackground.id:undefined}:{}),...(audio?{refinerId:$('live-refiner').value,bufferMs:Number($('live-buffer').value),syncAudio:driver==='phonetic'?$('live-sync-audio').checked:true,speechNod:driver==='phonetic'&&provider.speechNod===true&&$('live-speech-nod').checked,expression:$('asset-video-expression').value,intensity:Number($('asset-video-intensity').value)}:{})});
    try{if(audio)await call('live.microphone',{sessionId:session.id});if($('live-device-use').checked)await call('devices.start',{sessionId:session.id});}
    finally{liveKey=null;await refresh();}
    schedulePreview();
  });
  async function checkNativeDevices(){
    const result=await call('devices.status');nativeDeviceState=result;
    $('live-device-status').textContent=t(!result.available?'workspaceDevicesUpgrade':result.camera&&result.microphone?'workspaceDevicesReady':'workspaceDevicesMissing');sync();return result;
  }
  function watchNativeDevices(deadline=Date.now()+300000){
    clearTimeout(nativeDeviceWatch);nativeDeviceWatch=setTimeout(async()=>{
      if(!bridge()?.connected||Date.now()>deadline)return;
      if(busy||bridge().busy()){watchNativeDevices(deadline);return;}
      try{const result=await checkNativeDevices();if(result.camera&&result.microphone)return;}catch(_){}
      watchNativeDevices(deadline);
    },2000);
  }
  $('live-background-file').onchange=()=>perform(async()=>{
    const file=$('live-background-file').files[0];if(!file)return;
    if(!readyAsset())throw Error(t('workspaceNoSelection'));
    if(file.size>200*1024*1024)throw Error(t('workspaceBackgroundHint'));
    const result=await call('background.save',{assetId:selectedAssetId,file});liveBackground={...result,assetId:selectedAssetId};$('live-background-file').value='';sync();await window.ai2appsSaveDraft?.();
  });
  $('live-background-clear').onclick=()=>{liveBackground=null;$('live-background-file').value='';sync();window.ai2appsSaveDraft?.().catch(()=>{});};
  $('live-device-check').onclick=()=>perform(checkNativeDevices);
  $('live-device-setup').onclick=()=>perform(async()=>{await call('devices.setup');status(t('workspaceDevicesOpened'));watchNativeDevices();});
  $('live-stop').onclick = () => perform(async()=>{const session = activeSession();if(session)await call('live.stop',{sessionId:session.id});await refresh();$('live-preview').hidden = true;});
  $('live-window').onclick=()=>perform(async()=>{const session=activeSession();if(session){const result=await call('live.open',{sessionId:session.id});$('live-output-address').value=result.url;$('live-output-address').hidden=false;}});
  $('live-output').onclick = () => perform(async()=>{
    const session = activeSession();if(!session)return;
    const result = await call('live.output',{sessionId:session.id});
    $('live-output-address').value = result.url;$('live-output-address').hidden = false;
    try {await navigator.clipboard.writeText(result.url);status(t('workspaceCopied'));}
    catch (_) {$('live-output-address').focus();$('live-output-address').select();status(t('workspaceCopyManual'));}
  });
  function schedulePreview() {
    clearTimeout(previewTimer);
    if (mode !== 'live' || !selectedSession || ['audio','phonetic'].includes(activeSession()?.settings?.driver)) return;
    previewTimer = setTimeout(async()=>{
      try {
        if (!busy && !loading && !bridge().busy()) {
          const blob = await call('live.frame',{sessionId:selectedSession});
          const url = URL.createObjectURL(blob);$('live-preview').src = url;$('live-preview').hidden = false;
          if (liveUrl) URL.revokeObjectURL(liveUrl);liveUrl = url;
        }
      } catch (_) {} finally {schedulePreview();}
    },250);
  }
  for (const value of ['assets','video','live']) {
    const button = $(`workspace-tab-${value}`);button.onclick = () => setMode(value);
    button.onkeydown = event => {if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;event.preventDefault();const names=['assets','video','live'];const index=names.indexOf(mode);const next=event.key==='Home'?0:event.key==='End'?2:(index+(event.key==='ArrowRight'?1:2))%3;setMode(names[next]);$(`workspace-tab-${names[next]}`).focus();};
  }
  let webAsset=null,webEpoch=0;
  function syncAssetPages(){
    for(const view of ['list','create','detail'])$('asset-'+view+'-page').hidden=assetsView!==view;
    $('asset-selection').hidden=mode==='assets';
    $('system-avatar-assets').hidden=assetsView==='create';
    for(const id of ['asset-new','asset-create-back','asset-detail-back'])$(id).disabled=busy||(id==='asset-new'&&window.AvatarPoseDraft?.active()===true);
    const asset=data.assets.find(a=>a.id===selectedAssetId);
    if(assetsView!=='detail'||!asset)return;
    $('asset-detail-title').textContent=asset.name;
    if(detailAsset!==asset.id){detailAsset=asset.id;for(const suffix of ['turn','look-x','look-y']){const input=$('asset-detail-'+suffix);if(input)input.value=0;}$('asset-detail-name').value=asset.name;for(const name of ['expression','intensity'])$('asset-detail-'+name).value=$('asset-video-'+name).value;for(const name of ['blink','nod'])$('asset-detail-'+name).checked=$('asset-video-'+name).checked;}
    const facts=[['workspaceState',t('workspaceAsset_'+asset.status)],['workspaceRevision',asset.revision],['workspaceProvider',asset.modelId],['workspaceCreated',asset.createdAt],['workspaceUpdated',asset.updatedAt],['workspaceBodyState',t(asset.metadata?.hasBody?'workspaceHasBody':'workspaceHeadFrame')]];
    $('asset-detail-status').replaceChildren(...facts.flatMap(([key,value])=>{const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=t(key);dd.textContent=String(value||'—');return [dt,dd];}));
    $('asset-detail-error').textContent=asset.error?.message||'';
    $('asset-rename').disabled=busy||!bridge()?.connected;
    const provider=data.providers.find(p=>p.live&&p.ready&&p.realtimeAudio)||data.providers.find(p=>p.live&&p.realtimeAudio);
    const presets=provider?.realtimeControls?.channels?.['face.expression']?.fields?.preset?.values||['neutral','smile','laugh','angry','sad'];
    const selected=$('asset-detail-expression').value||$('asset-video-expression').value;
    if(JSON.stringify([...$('asset-detail-expression').options].map(o=>o.value))!==JSON.stringify(presets)){$('asset-detail-expression').replaceChildren(...presets.map(v=>new Option(v==='asking'?t('workspaceAsking'):t('workspace'+v[0].toUpperCase()+v.slice(1)),v)));$('asset-detail-expression').value=presets.includes(selected)?selected:'neutral';}
    $('asset-preview-compat').textContent=provider?.ready&&!provider.realtimeControls?.channels?.['look.target']?t('workspacePreviewLegacy'):'';
    const session=data.sessions.find(s=>s.id===previewSession);
    $('asset-preview-start').disabled=busy||!!previewSession||!!activeSession()||!bridge()?.connected;
    $('asset-preview-start').textContent=t(provider?.ready?'workspacePreviewStart':'workspaceConfigure');
    $('asset-preview-stop').disabled=busy||!previewSession;
    for(const id of ['expression','intensity','blink','nod'])$('asset-detail-'+id).disabled=busy||!provider?.ready;
    for(const axis of ['x','y'])$('asset-detail-look-'+axis).disabled=busy||session?.status!=='running'||!provider?.realtimeControls?.channels?.['look.target'];
    if($('asset-detail-turn'))$('asset-detail-turn').disabled=!webAsset;
    if(bridge()?.lamDock){
      for(const key of ['expression','intensity','blink','nod','look-x','look-y','turn'])$('asset-detail-'+key).disabled=!webAsset;
      $('asset-preview-start').disabled=!!webAsset||busy;$('asset-preview-stop').disabled=!webAsset;$('asset-preview-start').textContent=t('workspacePreviewStart');$('asset-preview-compat').textContent='';
    }
    $('asset-detail-defaults').disabled=busy;
    $('asset-preview-status').textContent=session?.error?.message||(previewSession?t('workspaceLive_'+(session?.status||'starting')):t(!provider?.ready?'workspacePreviewUnavailable':provider.realtimeControls?'workspacePreviewStopped':'workspacePreviewLegacy'));
    if(bridge()?.lamDock)$('asset-preview-status').textContent=t(webAsset?'workspaceLive_running':'workspacePreviewStopped');
    if(previewSession&&session&&['failed','stopped','interrupted'].includes(session.status)){const id=previewSession;previewSession=null;clearTimeout(detailTimer);clearInterval(lookTimer);lookTimer=null;if(session.error?.message)status(session.error.message);call('preview.stop',{sessionId:id}).then(showDetailImage).catch(error=>status(error.message));}
  }
  async function showDetailImage(){if(mode!=='assets'||assetsView!=='detail'||!selectedAssetId)return;const id=selectedAssetId,epoch=++webEpoch;
    if(!bridge()?.lamDock){await call('preview.show',{assetId:id});return;}
    await bridge().openDock(id,detailSettings());
    if(epoch===webEpoch){webAsset=id;syncAssetPages();webUpdate();}
  }
  function webUpdate(){if(!webAsset)return;bridge().display('settings',webAsset,{...detailSettings(),x:+$('asset-detail-look-x').value,y:+$('asset-detail-look-y').value,turn:+$('asset-detail-turn').value});}

  async function stopDetailPreview(release=true){
    ++webEpoch;if(bridge()?.lamDock){webAsset=null;bridge().display('stop');}
    clearTimeout(detailTimer);clearInterval(lookTimer);lookTimer=null;lookActive=false;
    const id=previewSession;
    if(id)await call('preview.stop',{sessionId:id});
    previewSession=null;
    if(release)await call('preview.hide');
  }
  function detailSettings(){return {expression:$('asset-detail-expression').value,intensity:Number($('asset-detail-intensity').value),blink:$('asset-detail-blink').checked,nod:$('asset-detail-nod').checked};}
  function saveDetailSettings(){const values=detailSettings();for(const name of ['expression','intensity'])$('asset-video-'+name).value=values[name];for(const name of ['blink','nod'])$('asset-video-'+name).checked=values[name];$('live-speech-nod').checked=values.nod;window.ai2appsSaveDraft?.().catch(()=>{});}
  async function startDetailPreview(){
    if(bridge()?.lamDock)return showDetailImage();
    const provider=data.providers.find(p=>p.live&&p.ready&&p.realtimeAudio)||data.providers.find(p=>p.live&&p.realtimeAudio);
    if(!provider?.ready){await configure('avatar.live');return;}
    previewControlUnknown=false;await showDetailImage();
    const result=await call('preview.start',{assetId:selectedAssetId,modelId:provider.id,idempotencyKey:crypto.randomUUID(),...detailSettings()});previewSession=result.id;await refresh();scheduleDetailFrame();
  }
  function scheduleDetailFrame(){
    clearTimeout(detailTimer);if(!previewSession||mode!=='assets'||assetsView!=='detail')return;
    detailTimer=setTimeout(async()=>{try{if(!busy&&!loading&&!bridge().busy())await call('preview.frame',{sessionId:previewSession,assetId:selectedAssetId});}catch(error){if(!/not available yet/.test(error.message))status(error.message);}finally{scheduleDetailFrame();}},33);
  }
  function sendDetailControl(channel,values){
    if(!previewSession||previewControlUnknown)return Promise.resolve();
    if(channel==='look.target'&&(controlBusy||bridge().busy()))return Promise.resolve();
    const id=previewSession;
    const next=controlFlight.catch(()=>{}).then(async()=>{
      if(previewSession!==id||previewControlUnknown)return;
      controlBusy=true;
      try{await call('preview.control',{sessionId:id,channel,values});}
      catch(error){previewControlUnknown=true;clearInterval(lookTimer);lookTimer=null;lookActive=false;clearTimeout(detailTimer);status(error.message);throw error;}
      finally{controlBusy=false;}
    });
    controlFlight=next;return next;
  }
  $('asset-new').onclick=()=>perform(async()=>{await stopDetailPreview();draftAssetId=null;photo=null;creationKey=null;$('asset-photo').value='';$('asset-name').value='';$('asset-photo-preview').hidden=true;if(photoUrl)URL.revokeObjectURL(photoUrl);photoUrl=null;window.AvatarPoseDraft?.reset();assetsView='create';await window.ai2appsSaveDraft?.();});
  for(const id of ['asset-create-back','asset-detail-back'])$(id).onclick=()=>perform(async()=>{await stopDetailPreview();assetsView='list';bridge()?.display?.('list');await window.ai2appsSaveDraft?.();});
  $('asset-rename').onclick=()=>perform(async()=>{const asset=data.assets.find(a=>a.id===selectedAssetId);if(!asset)return;try{await call('rename',{assetId:asset.id,name:$('asset-detail-name').value.trim(),expectedRevision:asset.revision});detailAsset=null;}finally{await refresh();}});
  $('asset-preview-start').onclick=()=>perform(startDetailPreview);
  $('asset-preview-stop').onclick=()=>perform(async()=>{await stopDetailPreview(false);await refresh();if(!bridge()?.lamDock)await showDetailImage();});
  for(const name of ['expression','intensity'])$('asset-detail-'+name).onchange=()=>perform(async()=>{saveDetailSettings();if(webAsset)return webUpdate();const provider=data.providers.find(p=>p.id===data.sessions.find(s=>s.id===previewSession)?.modelId);if(previewSession&&!provider?.realtimeControls?.channels?.['face.expression']){await stopDetailPreview(false);await startDetailPreview();return;}await sendDetailControl('face.expression',{preset:$('asset-detail-expression').value,intensity:Number($('asset-detail-intensity').value),transitionMs:350,hold:true});});
  $('asset-detail-blink').onchange=()=>perform(async()=>{saveDetailSettings();if(webAsset)return webUpdate();if(!previewSession)return;const provider=data.providers.find(p=>p.id===data.sessions.find(s=>s.id===previewSession)?.modelId);if(provider?.realtimeControls?.channels?.['motion.options'])await sendDetailControl('motion.options',{blink:$('asset-detail-blink').checked,nod:$('asset-detail-nod').checked});else{await stopDetailPreview(false);await startDetailPreview();}});
  $('asset-detail-nod').onchange=()=>perform(async()=>{saveDetailSettings();if(webAsset)return webUpdate();const provider=data.providers.find(p=>p.id===data.sessions.find(s=>s.id===previewSession)?.modelId);if(previewSession&&provider?.realtimeControls?.channels?.['motion.options'])await sendDetailControl('motion.options',{blink:$('asset-detail-blink').checked,nod:$('asset-detail-nod').checked});status(t('workspacePreviewMotionHint'));});
  if($('asset-detail-turn'))$('asset-detail-turn').oninput=webUpdate;
  function look(){if(lookActive)sendDetailControl('look.target',{x:Number($('asset-detail-look-x').value),y:Number($('asset-detail-look-y').value)}).catch(()=>{});}
  for(const axis of ['x','y']){
    const input=$('asset-detail-look-'+axis);
    input.oninput=()=>{if(webAsset)return webUpdate();lookActive=true;look();if(!lookTimer)lookTimer=setInterval(look,250);};
    const release=()=>{lookActive=false;clearInterval(lookTimer);lookTimer=null;$('asset-detail-look-x').value=0;$('asset-detail-look-y').value=0;if(webAsset)webUpdate();};
    for(const event of ['change','pointerup','pointercancel','blur'])input.addEventListener(event,release);
  }
  $('asset-detail-defaults').onclick=()=>perform(async()=>{
    const wasPreview=!!previewSession,provider=data.providers.find(p=>p.id===data.sessions.find(s=>s.id===previewSession)?.modelId),inPlace=!!provider?.realtimeControls?.channels?.['motion.options'];if(wasPreview&&!inPlace)await stopDetailPreview(false);
    $('asset-detail-expression').value='neutral';$('asset-detail-intensity').value=.6;$('asset-detail-blink').checked=true;$('asset-detail-nod').checked=true;for(const axis of ['x','y'])$('asset-detail-look-'+axis).value=0;saveDetailSettings();
    if(webAsset){$('asset-detail-turn').value=0;webUpdate();}else if(wasPreview&&inPlace){await sendDetailControl('face.expression',{preset:'neutral',intensity:.6,transitionMs:350,hold:true});await sendDetailControl('motion.options',{blink:true,nod:true});await sendDetailControl('look.target',{x:0,y:0});}else if(wasPreview)await startDetailPreview();else await showDetailImage();
    status(t('workspaceDefaultsRestored'));
  });
  $('asset-refresh').onclick = () => refresh().catch(error=>status(error.message));
  window.AvatarWorkspaceCurrentUI = () => ({mode,assetsView,previewSession,videoInputMode,selectedAssetId,assets:data.assets.map(({id,name,status})=>({id,name,status})),liveSession:activeSession()?.id||null,liveDriver:activeSession()?.settings?.driver||'idle',hasBody:readyAsset()?.metadata?.hasBody===true});
  window.AvatarWorkspaceDraft = () => ({posePreparation:window.AvatarPoseDraft?.get(),liveCanvas:$('live-canvas').value,liveSmoothing:$('live-smoothing').value,liveBackground,liveBackgroundColor:$('live-background').value,gestures:window.AvatarGestureDraft?.get(),mode,draftAssetId,selectedAssetId,videoInputMode,framingPreference,videoRendererPreference,videoRefinerPreference,savedAudioId,savedAudioName,liveBuffer:Number($('live-buffer').value),liveMicrophone:$('live-audio').checked,liveMouthMode:$('live-refiner').value,liveSyncAudio:$('live-sync-audio').checked,liveSpeechNod:$('live-speech-nod').checked,liveBuffers:{...liveBuffers,[liveBufferMode||'phonetic']:Number($('live-buffer').value)},videoBackground:$('asset-video-background').value,expression:$('asset-video-expression').value,intensity:Number($('asset-video-intensity').value),blink:$('asset-video-blink').checked,nod:$('asset-video-nod').checked});
  async function connected() {
    if(initialized)return;initialized=true;
    const draft = bridge().initialDraft?.workspace;
    if (draft) {window.AvatarPoseDraft?.restore(draft.posePreparation);window.AvatarGestureDraft?.restore(draft.gestures);if(typeof draft.liveSpeechNod==='boolean')$('live-speech-nod').checked=draft.liveSpeechNod;if(typeof draft.liveSyncAudio==='boolean')$('live-sync-audio').checked=draft.liveSyncAudio;liveMouthPreference=typeof draft.liveMouthMode==='string'?draft.liveMouthMode:null;if(Number.isInteger(draft.liveBuffer)&&draft.liveBuffer>=0&&draft.liveBuffer<=5000)liveBuffers[draft.liveMouthMode==='phonetic'?'phonetic':'audio']=draft.liveBuffer;
      if(['4:3','16:9','9:16','1:1'].includes(draft.liveCanvas))$('live-canvas').value=draft.liveCanvas;
      if(['off','low','medium','high'].includes(draft.liveSmoothing))$('live-smoothing').value=draft.liveSmoothing;
      if(['white','green','black'].includes(draft.liveBackgroundColor))$('live-background').value=draft.liveBackgroundColor;
      if(draft.liveBackground&&/^bg_[a-f0-9]{32}$/.test(draft.liveBackground.id||''))liveBackground=draft.liveBackground;
      if(draft.liveBuffers)for(const name of ['phonetic','audio']){const value=draft.liveBuffers[name];if(Number.isInteger(value)&&value>=(name==='phonetic'?120:0)&&value<=5000)liveBuffers[name]=value;}if(typeof draft.liveMicrophone==='boolean')$('live-audio').checked=draft.liveMicrophone;videoRendererPreference=typeof draft.videoRendererPreference==='string'?draft.videoRendererPreference:null;videoRefinerPreference=typeof draft.videoRefinerPreference==='string'?draft.videoRefinerPreference:null;if(['neutral','smile','laugh','angry','sad','asking'].includes(draft.expression))$('asset-video-expression').value=draft.expression;if(Number.isFinite(draft.intensity)&&draft.intensity>=0&&draft.intensity<=1)$('asset-video-intensity').value=draft.intensity;for(const name of ['blink','nod'])if(typeof draft[name]==='boolean')$('asset-video-'+name).checked=draft[name];mode = draft.mode;draftAssetId = draft.draftAssetId;selectedAssetId = draft.selectedAssetId;savedAudioId=/^avaudio_[a-f0-9]{32}$/.test(draft.savedAudioId||'')?draft.savedAudioId:null;savedAudioName=typeof draft.savedAudioName==='string'?draft.savedAudioName:'';framingPreference=draft.framingPreference; if(['white','green','black'].includes(draft.videoBackground))$('asset-video-background').value=draft.videoBackground;videoInputMode='asset';$('video-input-mode').value=videoInputMode;selectVideoMode();}
    for(const name of ['expression','intensity'])$('asset-detail-'+name).value=$('asset-video-'+name).value;for(const name of ['blink','nod'])$('asset-detail-'+name).checked=$('asset-video-'+name).checked;assetsView='list';setMode(mode);
    try {await refresh();await restoreAudio();await checkNativeDevices();}catch(error){status(error.message);}
    timer = setInterval(()=>{if(!busy)refresh().catch(()=>{});},2500);
  }
  window.addEventListener('avatar-bridge-ready',connected,{once:true});
  window.addEventListener('avatar-locale-changed',()=>{rendered='';sync();});
  window.addEventListener('pagehide',()=>{clearTimeout(nativeDeviceWatch);if(audioPreviewUrl)URL.revokeObjectURL(audioPreviewUrl);$('asset-video-audio-preview').pause();clearInterval(timer);clearTimeout(previewTimer);if(photoUrl)URL.revokeObjectURL(photoUrl);if(liveUrl)URL.revokeObjectURL(liveUrl);for(const url of images.values())URL.revokeObjectURL(url);});
  const aapCall=(operation,value={})=>bridge().call('aap.'+operation,value);
  const aapStatus=value=>{$('aap-status').textContent=value;};
  const aapRights=()=>{if(!$('aap-rights').checked)throw Error(t('aapRightsRequired'));return {useRightsConfirmed:true,consumerAppIds:$('aap-consumer').checked?['ai2apps.messager']:[]};};
  async function aapRefresh(){
    const value=await aapCall('list');$('aap-assets').replaceChildren();
    for(const asset of value.items){
      const row=document.createElement('div'),label=document.createElement('p');label.textContent=asset.name;row.append(label);
      const warning=document.createElement('p');warning.textContent=(asset.capabilities['audio.drive']?.support==='approximate'?t('aapAudioApproximate')+' ':'')+(asset.licenses?.some(x=>x.status==='unknown')?t('aapUnverifiedLicense'):t('aapSourceRecords'));row.append(warning);
      const grant=asset.grants?.find(x=>x.consumerAppId==='ai2apps.messager');
      for(const [label,action] of [[grant?.allowed?t('aapRevokeBuzz'):t('aapAllowBuzz'),()=>aapCall('grant',{assetId:asset.id,assetRevision:asset.revision,requestId:crypto.randomUUID(),consumerAppId:'ai2apps.messager',allowed:!grant?.allowed,expectedRevision:grant?.revision||0})],[t('aapRename'),async()=>{const name=prompt(t('aapName'),asset.name);if(name===null)return;return aapCall('revise',{assetId:asset.id,assetRevision:asset.revision,name,requestId:crypto.randomUUID()});}],[t('aapDelete'),async()=>{if(!confirm(t('aapDeleteConfirm')))return;return aapCall('delete',{assetId:asset.id,assetRevision:asset.revision,requestId:crypto.randomUUID()});}]]){const button=document.createElement('button');button.type='button';button.textContent=label;button.onclick=()=>action().then(aapRefresh).catch(e=>aapStatus(e.message));row.append(button);}
      $('aap-assets').append(row);
    }
  }
  const aapPerform=fn=>async()=>{try{await fn();aapStatus(t('aapUpdated'));await aapRefresh();}catch(e){aapStatus(e.message);}};
  $('aap-register').onclick=aapPerform(async()=>{const asset=readyAsset();if(!asset)throw Error(t('aapSelectReady'));await aapCall('register',{source:{kind:'studio.lam-avatar',assetId:asset.id},name:asset.name,requestId:crypto.randomUUID(),...aapRights()});});
  $('aap-import').onclick=aapPerform(async()=>{const file=$('aap-file').files[0];if(!file)throw Error(t('aapChooseFile'));await aapCall('import',{file,name:file.name,requestId:crypto.randomUUID(),...aapRights()});});
  $('aap-refresh').onclick=()=>aapRefresh().catch(e=>aapStatus(e.message));
  sync();if(bridge()?.ready)connected();
})();
