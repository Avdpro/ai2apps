/* Optional asset material editor; generation and output remain owned by the Host. */
(() => {
  'use strict';
  const $=id=>document.getElementById(id),t=(...a)=>window.AvatarI18n.t(...a),owner=()=>window.AvatarWorkspaceSelection;
  let models=[],items=[],assetId=null,key=null,preferredModel=null;
  const perform=fn=>owner().perform(fn),call=(...a)=>owner().call(...a);
  function render(){
    const asset=owner().asset(),session=owner().session();
    $('gesture-refresh').disabled=!asset?.metadata?.hasBody;
    $('gesture-generate').disabled=!asset?.metadata?.hasBody||!!session;
    $('gesture-library').replaceChildren();const previous=$('live-gesture').value;
    $('live-gesture').replaceChildren(...items.filter(g=>g.accepted&&g.assetRevision===asset?.revision).map(g=>new Option(t('gesture_'+g.action),g.id)));
    if(items.some(g=>g.id===previous))$('live-gesture').value=previous;
    $('live-gesture-play').disabled=!session||session.settings.driver!=='phonetic'||!$('live-gesture').value;
    for(const item of items){
      const row=document.createElement('article'),label=document.createElement('span');label.textContent=t('gesture_'+item.action)+' · '+(item.task?.status||item.status);row.append(label);
      if(item.task?.status==='succeeded'&&!item.accepted){
        const prepared=item.status==='prepared',button=document.createElement('button');button.type='button';button.textContent=t(prepared?'workspaceGesturesAccept':'workspaceGesturesPrepare');button.disabled=!!session;
        button.onclick=()=>perform(async()=>{await call(prepared?'gestures.accept':'gestures.prepare',{assetId,gestureId:item.id});await load();});row.append(button);
      }
      $('gesture-library').append(row);
    }
  }
  async function load(){
    const asset=owner().asset();if(!asset?.metadata?.hasBody)return;
    const catalog=await call('gestures.models');models=catalog.items;
    const previous=preferredModel||$('gesture-model').value;
    $('gesture-model').replaceChildren(...models.map(m=>new Option(m.label+(m.sourceType==='byok'?' · '+t('workspaceGestureByok'):m.sourceType==='ai2apps_node'?' · '+t('workspaceGestureNode'):'')+(m.ready?'':' · '+t('needsSetup')),m.id)));
    if(models.some(m=>m.id===previous))$('gesture-model').value=previous;
    const action=$('gesture-action').value;
    $('gesture-action').replaceChildren(...catalog.actions.map(a=>new Option(t('gesture_'+a.id),a.id)));
    if(catalog.actions.some(a=>a.id===action))$('gesture-action').value=action;
    items=(await call('gestures.list',{assetId:asset.id})).items;assetId=asset.id;render();
  }
  $('gesture-refresh').onclick=()=>perform(load);
  $('gesture-model').onchange=()=>{preferredModel=$('gesture-model').value;key=null;window.ai2appsSaveDraft?.().catch(()=>{});};
  $('gesture-action').onchange=()=>{key=null;window.ai2appsSaveDraft?.().catch(()=>{});};
  $('gesture-generate').onclick=()=>perform(async()=>{
    if(assetId!==owner().asset()?.id)await load();
    const selected=models.find(m=>m.id===$('gesture-model').value);
    if(!selected?.ready){
      await window.ai2appsSaveDraft?.();const result=await window.AvatarMiniBridge.call('setup',{capability:'video.generation',...(selected?{modelId:selected.id}:{})});
      await load();owner().status(t(['configured','already_ready'].includes(result?.outcome)?'workspaceConfigured':'workspaceSetupCancelled'));return;
    }
    key ||= crypto.randomUUID();await call('gestures.generate',{assetId,modelId:selected.id,action:$('gesture-action').value,idempotencyKey:key});key=null;await load();owner().status(t('workspaceGesturesQueued'));
  });
  $('live-gesture-play').onclick=()=>perform(async()=>{const session=owner().session();if(session)await call('gestures.play',{sessionId:session.id,assetId:session.assetId,gestureId:$('live-gesture').value});});
  window.addEventListener('avatar-selection-changed',()=>{items=[];assetId=null;render();});
  window.addEventListener('avatar-workspace-state',render);
  window.AvatarGestureDraft={get:()=>({modelId:$('gesture-model').value||preferredModel,action:$('gesture-action').value}),restore:draft=>{preferredModel=typeof draft?.modelId==='string'?draft.modelId:null;if(typeof draft?.action==='string')$('gesture-action').append(new Option(t('gesture_'+draft.action),draft.action));}};
  const restoreInitial=()=>window.AvatarGestureDraft.restore(window.AvatarMiniBridge?.initialDraft?.workspace?.gestures);
  window.addEventListener('avatar-bridge-ready',restoreInitial,{once:true});
  if(window.AvatarMiniBridge?.ready)restoreInitial();
})();
