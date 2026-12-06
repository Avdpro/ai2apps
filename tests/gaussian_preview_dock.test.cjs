const {chromium}=require('playwright');
const assert=require('assert/strict'),path=require('path');
(async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});
 try{
 for(const [host,create] of [['imagine','imagineStudioApp'],['video','videoStudioApp']]){
  const page=await browser.newPage();let fail=false,probeRequests=0,revoked=false;
  const studio=`ai2apps.${host}-studio`;
  await page.route('http://localhost/**',async route=>{
   const u=new URL(route.request().url());
   if(u.pathname.endsWith('/mini-app-mounts'))return route.fulfill({json:{id:'fixture-mount',content_url:'/frame',app_instance_id:'fixture-package',resource:'web/gaussian-avatar.html'}});
   if(u.pathname.endsWith('/capabilities')){probeRequests++;return route.fulfill({json:{items:['avatar.workspace','avatar.asset_creation','avatar.live'].map(capability=>({capability,ready:true}))}});}
   if(u.pathname.endsWith('/previews'))return route.fulfill({json:{id:'avlive_'+'b'.repeat(32)}});
   if(u.pathname.includes('/sessions/')&&u.pathname.endsWith('/frame'))return route.fulfill({contentType:'image/jpeg',body:Buffer.from('frame')});
   if(u.pathname.endsWith('/control'))return route.fulfill(revoked?{status:403,json:{error:{message:'Mount revoked'}}}:{json:{applied:true}});
   if(u.pathname.endsWith('/stop'))return route.fulfill({json:{status:'stopped'}});
   if(u.pathname.endsWith('/preview'))return route.fulfill(fail?{status:503,body:'unavailable'}:{contentType:'image/png',body:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a4xkAAAAASUVORK5CYII=','base64')});
   if(u.pathname==='/frame')return route.fulfill({contentType:'text/html',body:`<script>let port,n=0;const pending=new Map();window.rpc=(operation,body={})=>new Promise((resolve,reject)=>{const id=++n;setTimeout(()=>reject(Error('RPC timeout: '+operation)),4000);pending.set(id,resolve);port.postMessage({id,operation,...body});});addEventListener('message',e=>{if(e.data.type==='ai2apps:studio-connected'){port=e.ports[0];port.onmessage=e=>{pending.get(e.data.id)?.(e.data);pending.delete(e.data.id);};window.connected=true;}});addEventListener('load',()=>parent.postMessage({type:'ai2apps:studio-connect',version:1},'*'),{once:true});</script>`});
   return route.fulfill({contentType:'text/html',body:'<main data-app-instance-id="fixture-owner"></main>'});
  });
  page.on('pageerror',e=>console.error('Fixture page error:',e.message));await page.goto('http://localhost/');
  await page.addScriptTag({path:path.join(__dirname,'../ai2apps/web/static/js/studio_mini_apps.js')});
  await page.evaluate(async studio=>{const mount=await AI2AppsStudioMiniApps.mount(studio,'fixture-gaussian');const frame=document.createElement('iframe');frame.dataset.ai2appsMiniAppFrame='';frame.src=mount.content_url;document.body.append(frame);},studio);
  const frame=page.frames().find(f=>f!==page.mainFrame());await frame.waitForFunction(()=>window.connected);
  const show=()=>frame.evaluate(()=>rpc('avatar.workspace.preview.show',{assetId:'avasset_'+'a'.repeat(32)}));
  assert.ok((await show()).value.shown);
  // The initial preview precedes Host registration, as with fast Mini-App startup.
  await page.addScriptTag({path:path.join(__dirname,`../ai2apps/web/static/js/${host}_studio.js`)});
  await page.evaluate(({create,studio})=>{const app=window[create]();window.fixtureHost=app;app.ensureChatOrb=()=>{};app.ensureMiniAppChatOrb=()=>{};app.restoreShellState=()=>{};app.refreshPackageMiniApps=()=>new Promise(()=>{});app.init();if(!app.avatarPreviewActive||!app.avatarPreviewUrl)throw Error('Cached initial frame was lost');}, {create,studio});
  fail=true;assert.ok((await show()).error);
  assert.equal(await page.evaluate(()=>fixtureHost.avatarPreviewActive&&!fixtureHost.avatarPreviewLoading&&!!fixtureHost.avatarPreviewError&&!!fixtureHost.avatarPreviewUrl),true);
  fail=false;await show();assert.equal(await page.evaluate(()=>fixtureHost.avatarPreviewError), '');
  await frame.evaluate(()=>rpc('avatar.workspace.preview.start',{assetId:'avasset_'+'a'.repeat(32),idempotencyKey:'fixture-start'}));
  const beforeFast=probeRequests;
  assert.ok((await frame.evaluate(()=>rpc('avatar.workspace.preview.frame',{sessionId:'avlive_'+'b'.repeat(32)}))).value.shown);
  await frame.evaluate(()=>rpc('avatar.workspace.preview.control',{sessionId:'avlive_'+'b'.repeat(32),channel:'look.target',values:{x:.5,y:0}}));
  assert.equal(probeRequests,beforeFast,'fast preview must not reload the whole capability catalogue');
  revoked=true;
  assert.ok((await frame.evaluate(()=>rpc('avatar.workspace.preview.control',{sessionId:'avlive_'+'b'.repeat(32),channel:'look.target',values:{x:0,y:0}}))).error,'backend revocation remains authoritative');
  await frame.evaluate(()=>rpc('avatar.workspace.preview.stop',{sessionId:'avlive_'+'b'.repeat(32)}));
  await frame.evaluate(()=>rpc('avatar.workspace.preview.hide'));
  assert.equal(await page.evaluate(studio=>AI2AppsStudioMiniApps.avatarPreviewSnapshot(studio)===null||AI2AppsStudioMiniApps.avatarPreviewSnapshot(studio)===undefined,studio),true);
  assert.equal(await page.evaluate(()=>fixtureHost.avatarPreviewActive),false);
  await page.close();
 }
 console.log('PASS: real mount/MessageChannel preview.show, cached first-frame replay in both Hosts, HTTP failure with retained image, recovery and explicit release');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
