/* Host-owned microphone capture. Acquire the shared microphone lease first. */
(() => {
 class AvatarLiveCapture {
  constructor(onChunk,onError){this.onChunk=onChunk;this.onError=onError;this.stopped=false;this.parts=[];this.frames=0;this.sequence=0;this.pending=0;this.chain=Promise.resolve();this.hide=()=>this.stop();window.addEventListener('pagehide',this.hide);}
  async start(){
   try{
    this.release=await window.AI2AppsMicrophoneLease.acquire();if(this.stopped){this.release();return;}
    const stream=await window.AI2AppsRequestMicrophone({audio:{channelCount:1,echoCancellation:true}});
    if(this.stopped){stream.getTracks().forEach(t=>t.stop());return;}this.stream=stream;
    const Audio=window.AudioContext||window.webkitAudioContext;this.context=new Audio({sampleRate:16000});await this.context.resume();
    this.source=this.context.createMediaStreamSource(stream);this.processor=this.context.createScriptProcessor(4096,1,1);this.gain=this.context.createGain();this.gain.gain.value=0;
    this.source.connect(this.processor);this.processor.connect(this.gain);this.gain.connect(this.context.destination);
    this.processor.onaudioprocess=event=>{if(this.stopped)return;const block=event.inputBuffer.getChannelData(0).slice();this.parts.push(block);this.frames+=block.length;const count=this.context.sampleRate*2;if(this.frames<count)return;
     const samples=new Float32Array(this.frames);let at=0;for(const part of this.parts){samples.set(part,at);at+=part.length;}
     const rest=samples.slice(count);this.parts=rest.length?[rest]:[];this.frames=rest.length;
     const pcm=new Int16Array(32000);for(let i=0;i<pcm.length;i++){const x=i*this.context.sampleRate/16000,j=Math.floor(x),f=x-j;pcm[i]=Math.round(Math.max(-1,Math.min(1,samples[j]*(1-f)+samples[Math.min(j+1,count-1)]*f))*32767);}
     const data=new ArrayBuffer(44+pcm.byteLength),v=new DataView(data);const str=(at,text)=>{for(let i=0;i<text.length;i++)v.setUint8(at+i,text.charCodeAt(i));};str(0,'RIFF');v.setUint32(4,36+pcm.byteLength,true);str(8,'WAVE');str(12,'fmt ');v.setUint32(16,16,true);v.setUint16(20,1,true);v.setUint16(22,1,true);v.setUint32(24,16000,true);v.setUint32(28,32000,true);v.setUint16(32,2,true);v.setUint16(34,16,true);str(36,'data');v.setUint32(40,pcm.byteLength,true);for(let i=0;i<pcm.length;i++)v.setInt16(44+i*2,pcm[i],true);
     if(this.pending>=2){this.fail(Error('Live input cannot keep up'));return;}const sequence=this.sequence++;this.pending++;this.chain=this.chain.then(()=>this.stopped?null:this.onChunk(sequence,new Blob([data],{type:'audio/wav'}))).catch(e=>this.fail(e)).finally(()=>this.pending--);
    };
   }catch(e){this.stop();throw e;}
  }
  fail(error){if(this.stopped)return;this.stop();this.onError(error);}
  stop(){this.stopped=true;this.processor?.disconnect();this.source?.disconnect();this.gain?.disconnect();if(this.processor)this.processor.onaudioprocess=null;this.stream?.getTracks().forEach(t=>t.stop());this.context?.close().catch(()=>{});this.release?.();this.release=null;window.removeEventListener('pagehide',this.hide);}
 }
 window.AI2AppsAvatarLiveCapture=AvatarLiveCapture;
})();
