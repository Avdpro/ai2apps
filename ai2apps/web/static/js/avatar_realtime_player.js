/* One media PTS clock for raw PCM playback and independently decoded JPEGs. */
(() => {
 'use strict';
 const canvas=document.querySelector('canvas'),draw=canvas.getContext('2d'),button=document.querySelector('button'),notice=document.querySelector('[role=status]'),panel=document.querySelector('aside');
 const base=location.pathname.replace(/\/view$/,''),query=new URLSearchParams(location.search),key=query.get('key'),clean=query.get('clean')==='1';
 const url=part=>base+'/'+part+'?key='+encodeURIComponent(key);
 let context=null,syncAudio=true,transport=null,processor=null;
 let streaming=false,stopped=false,anchor=null,video=[],lastFrame=-1,controller=new AbortController();
 const fail=error=>{if(stopped)return;stopped=true;controller.abort();transport?.terminate();transport=null;processor?.disconnect();for(const frame of video)frame.bitmap.close();video=[];context?.close().catch(()=>{});notice.textContent=String(error.message||error);button.hidden=true;panel.hidden=false;};
 function show(){
  if(stopped)return;
  if(anchor){
   // Follow the device presentation clock, not audio already queued in the graph.
   const stamp=context.getOutputTimestamp?.();
   let heard=context.currentTime-Math.max(0,context.outputLatency||0);
   if(stamp&&stamp.performanceTime>0&&stamp.contextTime>=0)heard=Math.min(context.currentTime,stamp.contextTime+(performance.now()-stamp.performanceTime)/1000);
   const pts=anchor.pts+(Math.max(0,heard)-anchor.time)*1e6;let frame=null;
   while(video.length&&video[0].pts<=pts){frame?.bitmap.close();frame=video.shift();}
   if(frame){canvas.width=frame.bitmap.width;canvas.height=frame.bitmap.height;draw.drawImage(frame.bitmap,0,0);frame.bitmap.close();}
  }
  requestAnimationFrame(show);
 }
 async function accept(header,body){
  // Direct-video mode only. Synchronized PCM and images use the independent
  // transport/output threads below, never this window's async decode loop.
  if(header.kind==='audio')return;
  if(header.kind!=='frame'||header.ptsUs<lastFrame)throw Error('Invalid direct video frame');lastFrame=header.ptsUs;
  const bitmap=await createImageBitmap(new Blob([body],{type:'image/jpeg'}));
  if(stopped){bitmap.close();return;}
  canvas.width=bitmap.width;canvas.height=bitmap.height;draw.drawImage(bitmap,0,0);bitmap.close();
 }
 async function start(){
  try{
   if(streaming||stopped)return;
   const stateResponse=await fetch(url('manifest'),{cache:'no-store',signal:controller.signal});if(!stateResponse.ok)throw Error('Live output stopped');
   const state=await stateResponse.json();if(state.transport!=='pcm-jpeg-v1')throw Error('Realtime output protocol unavailable');
   if(state.syncAudio!==undefined&&typeof state.syncAudio!=='boolean')throw Error('Invalid audio synchronization mode');
   syncAudio=state.syncAudio!==false;
   const bufferMs=state.bufferMs;if(!Number.isInteger(bufferMs)||bufferMs<(syncAudio?120:0)||bufferMs>5000)throw Error('Invalid output buffer');
   if(syncAudio){
    context??=new (window.AudioContext||window.webkitAudioContext)({latencyHint:'interactive'});await context.resume();
    if(context.sampleRate<16000||context.sampleRate>192000)throw Error('Unsupported realtime audio rate');
    await context.audioWorklet.addModule('/admin/static/js/avatar_pcm_output_worklet.js');
    processor=new AudioWorkletNode(context,'ai2apps-avatar-pcm-output',{numberOfInputs:0,numberOfOutputs:1,outputChannelCount:[1],processorOptions:{bufferMs}});processor.connect(context.destination);
    transport=new Worker('/admin/static/js/avatar_realtime_worker.js');
    transport.onmessage=event=>{const data=event.data;
     if(data.type==='error')fail(Error(data.message));
     else if(data.type==='clock')anchor={pts:data.ptsUs,time:data.time};
     else if(data.type==='frame'){
      createImageBitmap(new Blob([data.body],{type:'image/jpeg'})).then(bitmap=>{if(stopped){bitmap.close();return;}video.push({pts:data.ptsUs,bitmap});video.sort((a,b)=>a.pts-b.pts);while(video.length>32)video.shift().bitmap.close();}).catch(fail).finally(()=>transport?.postMessage({type:'frame-done'}));
     }
    };
    transport.onerror=()=>fail(Error('Realtime output worker failed'));
    transport.postMessage({mode:'output',url:new URL(url('stream'),location.href).href,port:processor.port},[processor.port]);
    streaming=true;button.hidden=true;if(clean)panel.hidden=true;notice.textContent='Synchronized output · '+bufferMs+' ms buffer';requestAnimationFrame(show);return;
   }
   if(streaming||stopped)return;streaming=true;button.hidden=true;if(clean)panel.hidden=true;
   const response=await fetch(url('stream'),{cache:'no-store',signal:controller.signal});if(!response.ok)throw Error('Live output stopped');
   const reader=response.body.getReader();let buffer=new Uint8Array(0),header=null,headerBytes=null;
   if(syncAudio)requestAnimationFrame(show);notice.textContent=syncAudio?'Synchronized output · '+bufferMs+' ms buffer':'Direct video · use your real microphone in the meeting app';
   while(!stopped){
    const {value,done}=await reader.read();if(done)throw Error('Live output ended');
    const next=new Uint8Array(buffer.length+value.length);next.set(buffer);next.set(value,buffer.length);buffer=next;
    if(buffer.length>2200000)throw Error('Realtime packet exceeds limit');
    while(true){
     if(headerBytes===null){if(buffer.length<4)break;headerBytes=new DataView(buffer.buffer,buffer.byteOffset,4).getUint32(0,true);buffer=buffer.slice(4);if(headerBytes<2||headerBytes>2048)throw Error('Invalid realtime header');}
     if(header===null){if(buffer.length<headerBytes)break;header=JSON.parse(new TextDecoder().decode(buffer.subarray(0,headerBytes)));buffer=buffer.slice(headerBytes);if(!Number.isSafeInteger(header.ptsUs)||header.ptsUs<0||!Number.isInteger(header.bytes)||header.bytes<1||header.bytes>2097152)throw Error('Invalid realtime packet');}
     if(buffer.length<header.bytes)break;
     const body=buffer.slice(0,header.bytes);buffer=buffer.slice(header.bytes);await accept(header,body,bufferMs);header=null;headerBytes=null;
    }
   }
  }catch(error){if(!stopped)fail(error);}
 }
 button.onclick=start;start();window.addEventListener('pagehide',()=>fail(Error('Output closed')),{once:true});
})();
