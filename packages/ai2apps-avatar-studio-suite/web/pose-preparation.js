/* Optional, reviewed input preparation through the existing image sequence owner. */
(() => {
 'use strict';
 const $=id=>document.getElementById(id),owner=()=>window.AvatarPoseOwner,call=(op,v={})=>owner().call('image-workflow.'+op,v);
 const text={enable:['AI姿势整理（可选）','AI pose preparation (optional)'],hint:['先将原图整理为正面、头肩端正、眼口无遮挡的半身像，再确认采用。AI可能推测遮挡或侧脸细节，请核对身份和服装；不保证任意照片都能成功重建。','Prepare a front-facing upper-body reference, then review it. AI may infer hidden details; check identity and clothing. Not every photo can be reconstructed.'],model:['绘图模型','Image model'],generate:['生成姿势整理图','Prepare reference'],recover:['查询待确认任务','Check pending request'],cancel:['取消整理任务','Cancel preparation'],publish:['重新发布结果（不重绘）','Retry publication (no redraw)'],confirm:['已检查人物身份、姿势和服装，采用整理图制作','I reviewed identity, pose and clothing; use the prepared reference']};
 const t=(zh,en)=>document.documentElement.lang.startsWith('zh')?zh:en;
 let state={enabled:false,sourceId:null,preparedId:null,confirmed:false,model:null,pending:null},models=[],original=null,result=null,url=null,busy=false,applying=false,generation=0,timer=null,dead=false;
 const pendingActive=()=>!!state.pending&&!['succeeded','failed','cancelled','expired','interrupted','publish_failed'].includes(state.pending.status);
 const active=()=>busy||pendingActive();
 const save=()=>window.ai2appsSaveDraft?.();
 const status=value=>{$('asset-pose-status').textContent=value;};
 function render(updateOwner=true){
  document.querySelectorAll('[data-pose]').forEach(node=>node.textContent=t(...text[node.dataset.pose]));
  $('asset-pose-enable').checked=state.enabled;$('asset-pose-fields').hidden=!state.enabled;
  $('asset-pose-enable').disabled=active()||owner().locked();
  const previous=state.model||$('asset-pose-model').value;
  $('asset-pose-model').replaceChildren(...models.map(m=>new Option(m.label,m.id)));if(models.some(m=>m.id===previous))$('asset-pose-model').value=previous;
  state.model=$('asset-pose-model').value||state.model;
  $('asset-pose-model').disabled=active()||owner().locked();
  const m=models.find(m=>m.id===state.model);
  $('asset-pose-billing').textContent=m?t('来源：','Source: ')+({local:t('本机推理','Local compute'),byok:t('第三方账户计费','Provider account billing'),cloud:t('AI2Apps 积分','AI2Apps points'),node:t('Node 推理','Node compute')}[m.source]||m.source):t('未找到可用的参考图编辑模型，请先在 Studio 配置绘图模型。','No ready reference-image editor. Configure an image model in Studio first.');
  $('asset-pose-generate').disabled=active()||owner().locked()||!owner().photo()||!m||state.pending?.status==='publish_failed';
  $('asset-pose-confirm').disabled=!result||active()||owner().locked();$('asset-pose-confirm').checked=state.confirmed;
  $('asset-pose-recover').hidden=!state.pending||!!state.pending.jobId||!active();
  $('asset-pose-publish').hidden=state.pending?.status!=='publish_failed';$('asset-pose-publish').disabled=busy||owner().locked();
  $('asset-pose-cancel').hidden=!state.pending?.jobId||!active();
  if(updateOwner)owner().sync();
 }
 function sizeFor(model){return [model.size?.default,...(model.size?.presets||[])].find(value=>{if(!/^\d{2,4}x\d{2,4}$/.test(value||''))return false;const [w,h]=value.split('x').map(Number);return Math.min(w,h)>=256&&Math.max(w,h)<=2048;});}
 async function loadModels(){const value=await call('models');models=(value.items||[]).filter(m=>m.ready&&m.referenceLimit>=1&&m.formats?.includes('png')&&sizeFor(m));render();}
 async function readPrepared(id,token){
  const blob=await call('read',{assetId:id});if(dead||token!==generation)return;
  result=new File([blob],'lam-prepared-reference.png',{type:blob.type});if(url)URL.revokeObjectURL(url);url=URL.createObjectURL(result);$('asset-pose-result').src=url;$('asset-pose-result').hidden=false;
 }
 async function observe(job){
  if(!state.pending||dead)return;
  state.pending.jobId=job.id;state.pending.status=job.status;status(job.error?.message||job.error||job.status);
  if(job.status==='succeeded'){
   const id=job.result?.assetIds?.[0];if(!/^[a-f0-9]{32}$/.test(id||''))throw Error('Prepared image receipt missing');
   state.preparedId=id;state.confirmed=false;await readPrepared(id,generation);status(t('整理图已生成，请先检查并勾选采用。','Reference prepared. Review and confirm before reconstruction.'));
  }
  await save();render();
  if(pendingActive())schedule();
 }
 function schedule(){clearTimeout(timer);if(!state.pending?.jobId||!pendingActive()||dead)return;const token=generation,id=state.pending.jobId;timer=setTimeout(()=>call('status',{jobId:id}).then(job=>{if(token===generation&&state.pending?.jobId===id)return observe(job);}).catch(error=>{status(error.message);schedule();}),1800);}
 const prompt='Create one LAM-ready upper-body portrait from the reference. Preserve the same person or character identity, original art style, facial features, hair color and shape, skin tone, clothing and identifying accessories. Face directly forward, head upright, level relaxed shoulders, looking at the camera, eyes naturally open and mouth relaxed closed. No hair, hand, prop or object may cover the eyes or mouth. Include the complete head, hair silhouette, neck, shoulders and upper torso. Center and tightly frame the single person with a small safety margin on a plain white background. Remove unrelated background objects, captions, UI and borders. Do not create collages or multi-view sheets. Do not invent different clothes, accessories or a different character. Infer missing details conservatively. Return one image.';
 $('asset-pose-enable').onchange=()=>{const enabled=$('asset-pose-enable').checked;return owner().perform(async()=>{
  state.enabled=enabled;
  if(state.enabled){original ||= owner().photo();if(!models.length)await loadModels();}
  else if(original){applying=true;try{owner().select(original);}finally{applying=false;}state.confirmed=false;}
  await save();render();
 });};
 $('asset-pose-model').onchange=()=>{state.model=$('asset-pose-model').value;save()?.catch(error=>status(error.message));render();};
 $('asset-pose-generate').onclick=()=>owner().perform(async()=>{
  if(active())return;busy=true;render();
  try{
   const m=models.find(m=>m.id===$('asset-pose-model').value);if(!m||!owner().photo())return;
   original ||= owner().photo();
   if(!state.sourceId)state.sourceId=(await call('import',{file:original})).id;
   const plan={schema_version:'ai2apps.image-sequence/v1',key:crypto.randomUUID(),title:t('高斯数字人 · 姿势整理','Gaussian avatar · prepared reference'),model:m.id,model_source:m.source,size:sizeFor(m),quality:m.qualities.includes('auto')?'auto':m.qualities[0],reference_limit:1,columns:1,publish:true,steps:[{prompt,references:[state.sourceId],previous:0,caption:''}]};
   state.pending={plan,jobId:null,status:'unknown'};state.confirmed=false;state.preparedId=null;result=null;if(url)URL.revokeObjectURL(url);url=null;$('asset-pose-result').hidden=true;await save();
   // A lost submission is looked up by this exact key; never auto-resubmitted.
   const job=await call('submit',{plan});await observe(job);
  }catch(error){status(error.message);}
  finally{busy=false;render();if(state.pending?.jobId)schedule();}
 });
 $('asset-pose-recover').onclick=()=>owner().perform(async()=>{if(!state.pending)return;const job=await call('lookup',{key:state.pending.plan.key});if(job)await observe(job);else{state.pending.status='failed';status(t('未查到该次提交，未自动重试；可以重新点击生成。','No recorded submission. Nothing was replayed; you may generate explicitly.'));await save();render();}});
 $('asset-pose-publish').onclick=()=>owner().perform(async()=>{if(state.pending?.jobId)await observe(await call('retry-publication',{jobId:state.pending.jobId}));});
 $('asset-pose-cancel').onclick=()=>owner().perform(async()=>{if(state.pending?.jobId)await observe(await call('cancel',{jobId:state.pending.jobId}));});
 $('asset-pose-confirm').onchange=()=>{
  if(!result)return;state.confirmed=$('asset-pose-confirm').checked;applying=true;
  try{owner().select(state.confirmed?result:original);}finally{applying=false;}
  save()?.catch(error=>status(error.message));render();
 };
 function reset(){if(active())return;generation++;state={enabled:false,sourceId:null,preparedId:null,confirmed:false,model:null,pending:null};original=null;result=null;if(url)URL.revokeObjectURL(url);url=null;$('asset-pose-result').hidden=true;render();}
 window.addEventListener('avatar-photo-changed',()=>{if(applying)return;const enabled=state.enabled;reset();state.enabled=enabled;original=owner().photo();render();});
 window.AvatarPoseDraft={sync:()=>render(false),get:()=>structuredClone(state),active,canBuild:()=>!state.enabled||!!(state.preparedId&&state.confirmed),reset,restore:async value=>{
  if(!value||typeof value!=='object')return;
  state={enabled:value.enabled===true,sourceId:/^[a-f0-9]{32}$/.test(value.sourceId||'')?value.sourceId:null,preparedId:/^[a-f0-9]{32}$/.test(value.preparedId||'')?value.preparedId:null,confirmed:value.confirmed===true,model:typeof value.model==='string'?value.model:null,pending:value.pending?.plan&&/^[a-zA-Z0-9_-]{8,100}$/.test(value.pending.plan.key||'')&&(!value.pending.jobId||/^stjob_[a-f0-9]{32}$/.test(value.pending.jobId))?value.pending:null};
  const token=++generation;
  try{
   if(state.enabled)await loadModels();
   if(state.sourceId){const blob=await call('read',{assetId:state.sourceId});if(token!==generation)return;original=new File([blob],'lam-original.png',{type:blob.type});}
   if(state.preparedId)await readPrepared(state.preparedId,token);
   if(token!==generation)return;
   if(state.confirmed&&!result)state.confirmed=false;
   const file=state.confirmed?result:original;if(file){applying=true;try{owner().select(file);}finally{applying=false;}}
   render();schedule();
  }catch(error){status(error.message);}
 }};
 window.addEventListener('avatar-locale-changed',render);
 window.addEventListener('pagehide',()=>{dead=true;clearTimeout(timer);if(url)URL.revokeObjectURL(url);});render();
})();
