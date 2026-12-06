const {chromium}=require('playwright');
const fs=require('fs'),assert=require('assert/strict'),path=require('path');
(async()=>{
 const root=path.join(__dirname,'../packages/ai2apps-avatar-studio-suite/web');
 const browser=await chromium.launch({channel:'chrome',headless:true});
 try{
 const page=await browser.newPage({viewport:{width:1000,height:1100}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 const html=fs.readFileSync(path.join(root,'gaussian-avatar.html'),'utf8').replace(/<script[^>]*>[\s\S]*?<\/script>/g,'').replace(/<link[^>]*>/g,'');
 await page.route("http://localhost/**",route=>route.fulfill({body:html,contentType:"text/html"}));await page.goto("http://localhost/");await page.addStyleTag({path:path.join(root,'avatar.css')});await page.addStyleTag({path:path.join(root,'asset_slot.css')});
 for(const name of ['locales.js','workspace-locales.js','i18n.js','asset_slot.js'])await page.addScriptTag({path:path.join(root,name)});
 await page.evaluate(()=>{
 window.AvatarI18n.setLocale('zh');window.calls=[];window.saved=[];
 window.state={assets:[{id:'avasset_'+'a'.repeat(32),name:'Existing',status:'ready',revision:3,modelId:'lam',metadata:{hasBody:true},createdAt:'2026-12-01',updatedAt:'2026-12-06'}],sessions:[],refiners:[{id:'wav2lip',label:'Lip',liveAudio:true}],providers:[{id:'lam',label:'LAM',ready:true,reconstruction:true,live:true,animation:true,speechNod:true,animationControls:['expression','intensity','blink','nod'],realtimeAudio:{schema:'pcm'},realtimeControls:{channels:{'face.expression':{fields:{preset:{values:['neutral','smile','sad']}}},'look.target':{fields:{}},'motion.options':{fields:{}}}}}]};
 window.AvatarMiniBridge={connected:true,ready:true,busy:()=>false,initialDraft:{workspace:{mode:'assets',draftAssetId:state.assets[0].id,selectedAssetId:state.assets[0].id}},call:async(op,v={})=>{
 calls.push({op,...v});
 if(op==='avatar.workspace.state')return structuredClone(state);
 if(op==='avatar.workspace.image')return new Blob([Uint8Array.from(atob('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a4xkAAAAASUVORK5CYII='),c=>c.charCodeAt(0))],{type:'image/png'});
 if(op==='image-workflow.models')return {items:[{id:'edit-local',label:'Local edit',source:'local',ready:true,referenceLimit:1,formats:['png'],qualities:['auto'],size:{default:'1024x1024'}}]};
 if(op==='image-workflow.import')return {id:'c'.repeat(32)};
 if(op==='image-workflow.submit'&&window.poseUnknownNext){window.poseUnknownNext=false;throw Error('submission response lost');}
 if(op==='image-workflow.lookup')return {id:'stjob_'+'f'.repeat(32),status:'succeeded',result:{assetIds:['d'.repeat(32)]}};
 if(op==='image-workflow.submit')return {id:'stjob_'+'e'.repeat(32),status:'succeeded',result:{assetIds:['d'.repeat(32)]}};
 if(op==='image-workflow.read')return new Blob([Uint8Array.from(atob('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a4xkAAAAASUVORK5CYII='),c=>c.charCodeAt(0))],{type:'image/png'});
 if(op==='avatar.input.read')return {name:'Gallery portrait.png',body:new Blob([Uint8Array.from(atob('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a4xkAAAAASUVORK5CYII='),c=>c.charCodeAt(0))],{type:'image/png'})};
 if(op==='avatar.workspace.devices.status')return {available:false};
 if(op==='avatar.workspace.rename'){state.assets[0].name=v.name;state.assets[0].revision++;return state.assets[0];}
 if(op==='avatar.workspace.preview.start'){const s={id:'avlive_'+'b'.repeat(32),assetId:v.assetId,modelId:v.modelId,status:'running',settings:{preview:true,driver:'phonetic'}};state.sessions=[s];return s;}
 if(op==='avatar.workspace.preview.stop'){state.sessions[0].status='stopped';return state.sessions[0];}
 return {};
 }};window.ai2appsSaveDraft=async()=>saved.push(window.AvatarWorkspaceDraft());
 });
 await page.addScriptTag({path:path.join(root,'avatar-workspace.js')});
 await page.waitForFunction(()=>document.querySelectorAll('.asset-select').length===1);
 assert.equal(await page.locator('#asset-list-page').isVisible(),true);
 assert.equal(await page.locator('#asset-create-page').isVisible(),false);
 await page.locator('#asset-new').click();await page.waitForFunction(()=>!document.getElementById('asset-create-page').hidden);
 assert.equal(await page.locator('#asset-name').isEnabled(),true);assert.equal(await page.locator('#asset-photo').isEnabled(),true);
 await page.locator('#asset-name').fill('New avatar');
 assert.equal(await page.locator('#asset-photo-slot').getAttribute('data-asset-slot'),'image');
 const image=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a4xkAAAAASUVORK5CYII=','base64');
 const chooser=page.waitForEvent('filechooser');await page.locator('#asset-photo-slot').click();await(await chooser).setFiles({name:'Local.png',mimeType:'image/png',buffer:image});
 await page.waitForFunction(()=>document.getElementById('asset-photo-slot').classList.contains('asset-slot-filled'));
 assert.equal(await page.locator('#asset-name').inputValue(),'New avatar','choosing photo preserves typed avatar name');
 assert.equal(await page.locator('#asset-photo-preview').isVisible(),true);
 assert.equal(await page.locator('#asset-create').isEnabled(),true);
 await page.evaluate(()=>{const dt=new DataTransfer();dt.setData('application/x-ai2apps-gallery-asset','gallery-test');document.getElementById('asset-photo-slot').dispatchEvent(new DragEvent('drop',{dataTransfer:dt,bubbles:true,cancelable:true}));});
 await page.waitForFunction(()=>document.querySelector('#asset-photo-slot [data-slot-filled]').textContent==='Gallery portrait.png');
 assert.equal(await page.evaluate(()=>calls.filter(c=>c.op==='avatar.input.read').length),1);
 await page.locator('#asset-photo-clear').click();assert.equal(await page.locator('#asset-photo-preview').isVisible(),false);assert.equal(await page.locator('#asset-create').isEnabled(),false);assert.equal(await page.locator('#asset-name').inputValue(),'New avatar');
 await page.locator('#asset-photo').setInputFiles({name:'invalid.pdf',mimeType:'application/pdf',buffer:Buffer.from('invalid')});
 assert.equal(await page.locator('#asset-create').isEnabled(),false);
 assert.equal(await page.locator('#asset-photo-slot').evaluate(el=>el.classList.contains('asset-slot-filled')),false);
 await page.addScriptTag({path:path.join(root,'pose-preparation.js')});
 await page.locator('#asset-photo').setInputFiles({name:'Original.png',mimeType:'image/png',buffer:image});
 await page.locator('#asset-pose-enable').check();await page.waitForFunction(()=>document.getElementById('asset-pose-generate').disabled===false);
 assert.equal(await page.locator('#asset-create').isEnabled(),false,'AI preparation must be reviewed before building');
 await page.locator('#asset-pose-generate').click();await page.waitForFunction(()=>document.getElementById('asset-pose-confirm').disabled===false);
 assert.equal(await page.locator('#asset-create').isEnabled(),false);await page.locator('#asset-pose-confirm').check();assert.equal(await page.locator('#asset-create').isEnabled(),true);
 assert.equal(await page.evaluate(()=>calls.filter(c=>c.op==='image-workflow.submit').length),1);
 assert.equal(await page.locator('#asset-name').inputValue(),'New avatar');
 await page.locator('#asset-pose-enable').uncheck();
 await page.locator('#asset-pose-enable').check();await page.evaluate(()=>window.poseUnknownNext=true);await page.locator('#asset-pose-generate').click();
 await page.waitForFunction(()=>document.getElementById('asset-pose-recover').hidden===false);assert.equal(await page.locator('#asset-photo').isEnabled(),false);assert.equal(await page.locator('#asset-create').isEnabled(),false);
 await page.locator('#asset-pose-recover').click();await page.waitForFunction(()=>document.getElementById('asset-pose-confirm').disabled===false);
 assert.equal(await page.evaluate(()=>calls.filter(c=>c.op==='image-workflow.submit').length),2,'unknown submission is queried, never replayed');
 await page.locator('#asset-pose-enable').uncheck();



 await page.locator('#asset-create-back').click();await page.locator('.asset-select').click();
 assert.equal(await page.locator('#asset-detail-page').isVisible(),true);assert.equal(await page.locator('#asset-create-page').isVisible(),false);
 await page.locator('#asset-detail-name').fill('<safe renamed>');await page.locator('#asset-rename').click();
 await page.waitForFunction(()=>document.getElementById('asset-detail-title').textContent==='<safe renamed>');
 await page.locator('#asset-preview-start').click();await page.waitForFunction(()=>window.AvatarWorkspaceCurrentUI().previewSession);
 await page.locator('#asset-detail-expression').selectOption('smile');await page.waitForFunction(()=>calls.some(c=>c.channel==='face.expression'));
 await page.locator('#asset-detail-look-x').focus();await page.locator('#asset-detail-look-x').press('ArrowRight');
 await page.waitForFunction(()=>calls.some(c=>c.channel==='look.target'));
 await page.locator('#asset-detail-look-x').blur();
 await page.locator('#asset-detail-blink').uncheck();await page.waitForFunction(()=>calls.some(c=>c.channel==='motion.options'&&c.values.blink===false));
 await page.locator('#asset-detail-nod').uncheck();
 assert.equal(await page.evaluate(()=>AvatarWorkspaceDraft().nod),false);
 await page.locator('#asset-detail-defaults').click();await page.waitForFunction(()=>document.getElementById('asset-detail-defaults').disabled===false);
 assert.equal(await page.locator('#asset-detail-expression').inputValue(),'neutral');assert.equal(await page.locator('#asset-detail-blink').isChecked(),true);assert.equal(await page.locator('#asset-detail-nod').isChecked(),true);assert.equal(await page.locator('#asset-detail-look-x').inputValue(),'0');
 await page.locator('#asset-detail-back').click();await page.waitForFunction(()=>!document.getElementById('asset-list-page').hidden);
 assert.equal(await page.evaluate(()=>AvatarWorkspaceCurrentUI().previewSession),null);
 const calls=await page.evaluate(()=>window.calls);assert.equal(calls.some(c=>/live.microphone|devices.start|build|draft$/.test(c.op)),false);
 assert.equal(calls.filter(c=>c.op==='avatar.workspace.preview.start').length,1);
 assert.equal(calls.filter(c=>c.op==='avatar.workspace.preview.stop').length,1);
 assert.deepEqual(errors,[]);
 await page.evaluate(()=>{state.providers[0].realtimeControls=null;});await page.locator('#asset-refresh').click();await page.locator('.asset-select').click();
 assert.equal(await page.locator('#asset-preview-start').isEnabled(),true);assert.equal(await page.locator('#asset-detail-expression').isEnabled(),true);assert.equal(await page.locator('#asset-detail-look-x').isEnabled(),false);
 const beforeLegacy=await page.evaluate(()=>calls.filter(c=>c.op==='avatar.workspace.preview.start').length);await page.locator('#asset-preview-start').click();await page.locator('#asset-detail-expression').selectOption('smile');await page.waitForFunction(n=>calls.filter(c=>c.op==='avatar.workspace.preview.start').length===n+2,beforeLegacy);
 await page.locator('#asset-preview-stop').click();await page.locator('#asset-rebuild').click();assert.equal(await page.locator('#asset-create-page').isVisible(),true);assert.equal(await page.locator('#asset-photo').isEnabled(),true);assert.equal(await page.locator('#asset-pose-enable').isEnabled(),true);assert.ok((await page.locator('#asset-name').inputValue()).includes('新版本'));await page.locator('#asset-create-back').click();
 await page.addScriptTag({path:path.join(root,'../../../ai2apps/web/static/js/video_studio.js')});
 await page.addScriptTag({path:path.join(root,'../../../ai2apps/web/static/js/imagine_studio.js')});
 await page.evaluate(async()=>{
 for(const [create,studio] of [[window.videoStudioApp,'ai2apps.video-studio'],[window.imagineStudioApp,'ai2apps.imagine-studio']]){
  // Stall the real init at its first asynchronous catalogue load. A preview
  // arriving while that load is pending must already have a listener.
  const initializing=create();let releaseCatalog;
  initializing.ensureChatOrb=()=>{};initializing.ensureMiniAppChatOrb=()=>{};initializing.restoreShellState=()=>{};
  initializing.refreshPackageMiniApps=()=>new Promise(resolve=>{releaseCatalog=resolve;});
  const initFlight=initializing.init().catch(()=>{});
  window.dispatchEvent(new CustomEvent('ai2apps:studio-avatar-preview',{detail:{studioId:studio,mountId:'early',activate:true,blob:new Blob(['early'])}}));
  if(!initializing.avatarPreviewActive||!initializing.avatarPreviewUrl)throw Error('Initial preview lost during host init');
  window.removeEventListener('ai2apps:studio-avatar-preview',initializing.avatarPreviewHandler);
  initializing.handleAvatarPreview({detail:{studioId:studio,mountId:'early',clear:true}});
  const app=create();app.packageOutputItems=[{key:'saved-output'}];app.selectedOutputKey='saved-output';app.persistShellState=()=>{};app.icons=()=>{};
  const preview=(mount,body)=>app.handleAvatarPreview({detail:{studioId:studio,mountId:mount,...body}});
  preview('one',{blob:new Blob(['frame']),activate:true});const first=app.avatarPreviewUrl;
  if(studio==='ai2apps.imagine-studio'){app.selectRun({id:'background-read',artifacts:[]},{preserveAvatarPreview:true});if(!app.avatarPreviewActive)throw Error('Background read replaced preview');}
  if(!app.avatarPreviewActive||app.selectedOutputKey!=='saved-output'||app.packageOutputItems.length!==1)throw Error('Preview changed output history');
  preview('another',{clear:true});if(app.avatarPreviewUrl!==first)throw Error('Another mount cleared preview');
  if(app.selectOutputItem)app.selectOutputItem({key:'saved-output'});else app.selectRun({id:'saved-run',artifacts:[]});preview('one',{blob:new Blob(['next frame'])});
  if(!app.avatarPreviewActive)throw Error('Output selection removed docked avatar');
  preview('one',{clear:true});if(app.avatarPreviewUrl)throw Error('Preview URL retained');
 }
 });
 const legacy=await browser.newPage();const legacyErrors=[];legacy.on('pageerror',e=>legacyErrors.push(e.message));
 await legacy.setContent(fs.readFileSync(path.join(root,'photo-speaking.html'),'utf8').replace(/<script[^>]*>[\s\S]*?<\/script>/g,'').replace(/<link[^>]*>/g,''));
 for(const name of ['locales.js','i18n.js','avatar.js'])await legacy.addScriptTag({path:path.join(root,name)});
 assert.equal(await legacy.locator('#avatar-form').isVisible(),true);assert.equal(await legacy.locator('#portrait-slot').isVisible(),true);assert.equal(await legacy.locator('#speech-slot').isVisible(),true);assert.equal(await legacy.locator('#workspace-assets').count(),0);assert.deepEqual(legacyErrors,[]);await legacy.close();
 const framing=await browser.newPage({viewport:{width:900,height:800}});await framing.setContent('<main class="is-studio-shell" style="display:block;width:320px"><aside class="vs-render-workspace"><div class="vs-preview is-image-preview is-avatar-preview"><img id="person" alt="person"></div></aside></main>');
 for(const name of ['video_studio.css','imagine_studio.css'])await framing.addStyleTag({path:path.join(root,'../../../ai2apps/web/static/css',name)});
 await framing.locator('#person').evaluate(async img=>{img.src='data:image/svg+xml,'+encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="519" height="521"><rect width="519" height="521" fill="white"/></svg>');await img.decode();});
 const fit=await framing.locator('.is-avatar-preview').evaluate(el=>{const image=el.querySelector('img').getBoundingClientRect(),box=el.getBoundingClientRect();return {height:box.height,imageHeight:image.height,ratio:image.width/image.height,background:getComputedStyle(el).backgroundColor};});
 assert.ok(Math.abs(fit.height-fit.imageHeight)<2,'avatar frame follows content height');assert.ok(Math.abs(fit.ratio-519/521)<.01);assert.notEqual(fit.background,'rgb(17, 17, 17)');await framing.close();
 console.log('PASS: standard portrait Slot file picker/gallery drop/preview/clear and name preservation, initial list, stale completed draft unlocked, create/back/detail, safe rename, expression/look, motion settings, defaults, preview cleanup; no capture, devices or reconstruction; Host early-init preview, dock persistence, Output history and mount cleanup');

 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
