/* Host-owned live status survives Mini-App navigation. No output credentials. */
(() => {
  'use strict';
  const root=document.getElementById('avatar-live-indicator');if(!root)return;
  const locale=(document.documentElement.lang||'en').split('-')[0];
  const labels={en:['Avatar output running','Stop'],zh:['数字人视频流运行中','停止'],ja:['アバター出力中','停止'],ko:['아바타 출력 중','중지'],fr:['Avatar en cours','Arrêter'],es:['Avatar en directo','Detener'],pt:['Avatar em execução','Parar'],ru:['Аватар работает','Остановить']};
  const words=labels[locale]||labels.en;
  root.querySelector('[data-avatar-live-label]').textContent=words[0];
  const stop=root.querySelector('[data-avatar-live-stop]');stop.textContent=words[1];
  let session=null,busy=false,timer;
  async function refresh(){
    if(busy)return;
    try{
      const response=await fetch('/v1/platform/studios/avatar-live-sessions',{credentials:'same-origin',cache:'no-store'});
      if(!response.ok)return;
      const value=await response.json();session=value.items?.[0]||null;root.hidden=!session||value.nativeHeader===true;
    }catch(_){}
  }
  stop.onclick=async()=>{
    if(!session||busy)return;busy=true;stop.disabled=true;
    try{
      const response=await fetch(`/v1/platform/studios/avatar-live-sessions/${encodeURIComponent(session.id)}/stop`,{method:'POST',credentials:'same-origin'});
      if(!response.ok)throw new Error('Unable to stop avatar output');
      root.removeAttribute('title');
    }catch(error){root.title=error.message;}
    finally{busy=false;stop.disabled=false;await refresh();}
  };
  timer=setInterval(refresh,5000);refresh();
  window.addEventListener('pagehide',()=>clearInterval(timer));
})();
