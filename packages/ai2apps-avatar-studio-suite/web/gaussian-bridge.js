/* Gaussian workspace transport; no Talking Portrait model/input lifecycle. */
(() => {
  'use strict';
  const identity='ai2apps.avatar.gaussian3d';
  let port=null,nextId=0,queue=Promise.resolve(),job=null,polling=false,timer=null;
  const pending=new Map();
  function call(operation,fields={}){
    const result=queue.then(()=>new Promise((resolve,reject)=>{
      if(!port){reject(Error('Studio disconnected'));return;}
      const id=++nextId;pending.set(id,{resolve,reject});port.postMessage({id,operation,...fields});
    }));
    queue=result.catch(()=>{});return result;
  }
  function acceptJob(value){job=value;window.dispatchEvent(new Event('avatar-job-changed'));}
  async function poll(){
    if(!port||polling||pending.size)return;
    polling=true;
    try{
      const result=await call('avatar.jobs'),items=result.items||[];
      const next=items.find(item=>!['succeeded','failed','cancelled','expired'].includes(item.status))||items.find(item=>item.id===job?.id)||items[0];
      if(next&&JSON.stringify(next)!==JSON.stringify(job))acceptJob(next);
    }catch(error){const node=document.getElementById('workspace-status');if(node)node.textContent=error.message;}
    finally{polling=false;}
  }
  window.AvatarMiniBridge={call,openDock(assetId,settings){
    return new Promise((resolve,reject)=>{
      if(!port||!this.lamDock){reject(Error('Studio disconnected'));return;}
      const id=++nextId;pending.set(id,{resolve,reject});port.postMessage({id,type:'lam-open',assetId,settings});
    });
  },display(kind,assetId,values){
    if(port && this.lamDock)port.postMessage({type:'lam-display',kind,assetId,values});
  },ready:false,initialDraft:null,get job(){return job;},acceptJob,get connected(){return !!port;},busy:()=>pending.size>0};
  window.ai2appsSaveDraft=()=>call('draft.set',{value:JSON.stringify({schema:'ai2apps.mini-app-draft/v1',miniApp:identity,workspace:window.AvatarWorkspaceDraft?.()})});
  window.ai2appsCurrentUI=()=>({avatarWorkspace:window.AvatarWorkspaceCurrentUI?.()||null,currentJob:job?.id||null});
  function connected(event){
    if(event.source!==window.parent||event.data?.type!=='ai2apps:studio-connected'||event.data.version!==1||!event.ports?.[0])return;
    window.AvatarMiniBridge.lamDock=event.data.lamDock===true;window.removeEventListener('message',connected);port=event.ports[0];
    window.AvatarI18n.setLocale(event.data.locale||'en');
    port.onmessage=event=>{
      const data=event.data;
      if(data?.type==='ai2apps:studio-locale'){window.AvatarI18n.setLocale(data.locale);return;}
      if(data?.type==='ai2apps:avatar-live-error'){window.dispatchEvent(new CustomEvent('avatar-live-error',{detail:{message:data.message}}));return;}
      const task=pending.get(data?.id);if(!task)return;pending.delete(data.id);
      if(data.error)task.reject(Error(data.error));else task.resolve(data.value);
    };
    (async()=>{
      const saved=await call('draft.get');window.AvatarMiniBridge.initialDraft=typeof saved==='string'?JSON.parse(saved||'null'):saved;
      window.AvatarMiniBridge.ready=true;window.dispatchEvent(new Event('avatar-bridge-ready'));
      timer=setInterval(poll,2000);
    })().catch(error=>{const node=document.getElementById('workspace-status');if(node)node.textContent=error.message;});
  }
  window.addEventListener('message',connected);
  window.addEventListener('load',()=>parent.postMessage({type:'ai2apps:studio-connect',version:1},'*'),{once:true});
  window.addEventListener('pagehide',()=>{clearInterval(timer);port?.close();port=null;for(const task of pending.values())task.reject(Error('Studio disconnected'));pending.clear();});
})();
