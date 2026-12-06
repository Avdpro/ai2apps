/* Matching audio/video in one muxed segment: buffering delays both together. */
(async()=>{
 const clean=new URLSearchParams(location.search).get('clean')==='1',panel=document.querySelector('aside');if(panel)panel.hidden=clean;
 const video=document.querySelector('video'),notice=document.querySelector('[role=status]'),button=document.querySelector('button');let stopped=false,next=null,sourceBuffer,busy=false,started=false;
 const base=location.pathname.replace(/\/view$/,'');const key=new URLSearchParams(location.search).get('key');const url=(part)=>base+'/'+part+'?key='+encodeURIComponent(key);const media=new MediaSource();video.src=URL.createObjectURL(media);video.muted=!clean;
 button.onclick=()=>{video.muted=false;video.play().then(()=>{button.hidden=true;if(clean&&panel)panel.hidden=true;}).catch(e=>{notice.textContent=e.message;});};
 video.addEventListener('error',()=>{stopped=true;notice.textContent=video.error?.message||'Live decoding failed';if(panel)panel.hidden=false;});
 media.addEventListener('sourceopen',async()=>{
  try{const mime='video/mp4; codecs="avc1.64001f,mp4a.40.2"';if(!MediaSource.isTypeSupported(mime))throw Error('This browser cannot play the live audio/video stream');sourceBuffer=media.addSourceBuffer(mime);sourceBuffer.mode='sequence';sourceBuffer.addEventListener('error',()=>{stopped=true;notice.textContent='Live segment decoding failed';video.pause();if(panel)panel.hidden=false;});
  sourceBuffer.addEventListener('updateend',()=>{busy=false;if(!started&&video.buffered.length&&video.buffered.end(video.buffered.length-1)>=1.5){started=true;video.play().catch(()=>{notice.textContent='启用声音 / Enable audio';button.hidden=false;if(panel)panel.hidden=false;});}});
  while(!stopped){
   const response=await fetch(url('manifest'),{cache:'no-store'});if(!response.ok)throw Error('Live output stopped');const state=await response.json();notice.textContent='Processing '+(state.processingMs??state.latencyMs)+' ms · buffer '+Math.round(Math.max(0,(video.buffered.length?video.buffered.end(video.buffered.length-1):0)-video.currentTime)*1000)+' ms';
   if(next===null&&state.ready>=0)next=Math.max(state.first,state.ready-1);
   if(next!==null&&next<state.first)throw Error('Output fell behind. Reload to join live.');
   if(!busy&&!sourceBuffer.updating&&next!==null&&next<=state.ready){const part=await fetch(url('segments/'+next),{cache:'no-store'});if(!part.ok)throw Error('Live segment expired');const data=await part.arrayBuffer();if(!started&&state.bufferMs)await new Promise(resolve=>setTimeout(resolve,state.bufferMs));busy=true;sourceBuffer.appendBuffer(data);next++;}
   else if(!busy&&!sourceBuffer.updating&&video.currentTime>12&&sourceBuffer.buffered.length&&sourceBuffer.buffered.start(0)<video.currentTime-8){busy=true;sourceBuffer.remove(0,video.currentTime-8);}
   await new Promise(resolve=>setTimeout(resolve,80));
  }}catch(error){notice.textContent=error.message;video.pause();}
 });
 window.addEventListener('pagehide',()=>{stopped=true;video.pause();URL.revokeObjectURL(video.src);});
})();
