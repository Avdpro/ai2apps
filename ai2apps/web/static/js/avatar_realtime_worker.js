/* Avatar media transport. Runs independently of window focus/DOM/image decode. */
'use strict';
let started=false,closed=false,socket=null,port=null,abort=new AbortController(),timer=null,frames=0;
function fail(error){if(closed)return;closed=true;abort.abort();clearInterval(timer);socket?.close();port?.close();self.postMessage({type:'error',message:String(error.message||error)});}
function input(url,audioPort){
 port=audioPort;let sequence=0,acks=[];socket=new WebSocket(url);
 timer=setInterval(()=>{if(acks.length&&performance.now()-acks[0].time>2000)fail(Error('Realtime microphone input timed out'));},100);
 socket.onopen=()=>{
  port.onmessage=event=>{try{
   if(closed)return;if(!(event.data instanceof ArrayBuffer)||event.data.byteLength!==640)throw Error('Invalid microphone PCM');
   if(acks.length>=16||socket.bufferedAmount>16384)throw Error('Realtime microphone input cannot keep up');
   const packet=new Uint8Array(688),v=new DataView(packet.buffer);v.setUint32(0,sequence,true);
   const text=(at,s)=>{for(let i=0;i<s.length;i++)v.setUint8(4+at+i,s.charCodeAt(i));};
   text(0,'RIFF');v.setUint32(8,676,true);text(8,'WAVE');text(12,'fmt ');v.setUint32(20,16,true);v.setUint16(24,1,true);v.setUint16(26,1,true);v.setUint32(28,16000,true);v.setUint32(32,32000,true);v.setUint16(36,2,true);v.setUint16(38,16,true);text(36,'data');v.setUint32(44,640,true);packet.set(new Uint8Array(event.data),48);
   acks.push({sequence:sequence++,time:performance.now()});socket.send(packet);
  }catch(error){fail(error);}};
  port.start?.();self.postMessage({type:'ready'});
 };
 socket.onmessage=event=>{try{const ack=JSON.parse(event.data);if(!acks.length||ack.accepted!==acks[0].sequence)throw Error('Realtime acknowledgment mismatch');acks.shift();}catch(error){fail(error);}};
 socket.onerror=()=>fail(Error('Realtime microphone connection failed'));
 socket.onclose=()=>fail(Error('Realtime microphone input closed'));
}
async function output(url,audioPort){
 port=audioPort;
 if(port){port.onmessage=event=>{if(event.data.type==='error')fail(Error(event.data.message));else self.postMessage(event.data);};port.start?.();}
 let buffer=new Uint8Array(0),header=null,headerBytes=null,lastAudio=null,lastFrame=-1;
 const response=await fetch(url,{cache:'no-store',signal:abort.signal});if(!response.ok)throw Error('Live output stopped');
 const reader=response.body.getReader();self.postMessage({type:'ready'});
 while(!closed){
  const {value,done}=await reader.read();if(done)throw Error('Live output ended');
  const next=new Uint8Array(buffer.length+value.length);next.set(buffer);next.set(value,buffer.length);buffer=next;
  if(buffer.length>2200000)throw Error('Realtime packet exceeds limit');
  while(true){
   if(headerBytes===null){if(buffer.length<4)break;headerBytes=new DataView(buffer.buffer,buffer.byteOffset,4).getUint32(0,true);buffer=buffer.slice(4);if(headerBytes<2||headerBytes>2048)throw Error('Invalid realtime header');}
   if(header===null){if(buffer.length<headerBytes)break;header=JSON.parse(new TextDecoder().decode(buffer.subarray(0,headerBytes)));buffer=buffer.slice(headerBytes);if(!Number.isSafeInteger(header.ptsUs)||header.ptsUs<0||!Number.isInteger(header.bytes)||header.bytes<1||header.bytes>2097152)throw Error('Invalid realtime packet');}
   if(buffer.length<header.bytes)break;
   const body=buffer.slice(0,header.bytes);buffer=buffer.slice(header.bytes);
   if(header.kind==='audio'){
    if(body.length!==640||header.sampleRate!==16000||header.channels!==1||(lastAudio!==null&&header.ptsUs!==lastAudio+20000))throw Error('Realtime audio discontinuity');lastAudio=header.ptsUs;
    if(port)port.postMessage({type:'pcm',ptsUs:header.ptsUs,body:body.buffer},[body.buffer]);
   }else if(header.kind==='frame'){
    if(header.ptsUs<lastFrame)throw Error('Realtime frame order invalid');lastFrame=header.ptsUs;
    // Drop display frames if the window is busy; never block the audio clock.
    if(frames<4){frames++;self.postMessage({type:'frame',ptsUs:header.ptsUs,body:body.buffer},[body.buffer]);}
   }else throw Error('Unknown realtime packet');
   header=null;headerBytes=null;
  }
 }
}
self.onmessage=event=>{
 const data=event.data;
 if(data.type==='frame-done'){frames=Math.max(0,frames-1);return;}
 if(data.type==='stop'){fail(Error('Output closed'));return;}
 if(started)return;started=true;
 try{const target=new URL(data.url);if(target.origin.replace(/^ws/,'http')!==self.location.origin)throw Error('Realtime transport must remain same-origin');
  if(data.mode==='input'){if(!data.port)throw Error('Missing microphone port');input(target.href,data.port);}
  else if(data.mode==='output')output(target.href,data.port).catch(fail);
  else throw Error('Invalid transport mode');
 }catch(error){fail(error);}
};
