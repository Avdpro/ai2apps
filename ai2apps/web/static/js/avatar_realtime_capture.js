/* Host-owned low latency microphone capture, under the existing microphone lease. */
(() => {
 class Capture {
  constructor(onChunk,onError,inputUrl=null){this.inputUrl=inputUrl;this.onChunk=onChunk;this.onError=onError;this.stopped=false;this.pending=0;this.sequence=0;this.chain=Promise.resolve();this.hide=()=>this.stop();window.addEventListener('pagehide',this.hide);}
  async start(){
   try{
    this.release=await window.AI2AppsMicrophoneLease.acquire();if(this.stopped){this.release();return;}
    this.stream=await window.AI2AppsRequestMicrophone({audio:{channelCount:1,echoCancellation:true}});
    if(this.stopped){this.stream.getTracks().forEach(t=>t.stop());return;}
    this.context=new (window.AudioContext||window.webkitAudioContext)({latencyHint:'interactive'});await this.context.resume();
    await this.context.audioWorklet.addModule('/admin/static/js/avatar_pcm_capture_worklet.js');
    if(this.stopped){await this.context.close();return;}
    this.source=this.context.createMediaStreamSource(this.stream);this.processor=new AudioWorkletNode(this.context,'ai2apps-avatar-pcm-input');
    if(this.inputUrl){
     this.worker=new Worker('/admin/static/js/avatar_realtime_worker.js');
     await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error('Realtime microphone connection timed out')),5000);this.worker.onmessage=event=>{if(event.data.type==='ready'){clearTimeout(timer);resolve();}else if(event.data.type==='error'){clearTimeout(timer);const error=Error(event.data.message);reject(error);this.fail(error);}};this.worker.onerror=()=>{clearTimeout(timer);const error=Error('Realtime microphone worker failed');reject(error);this.fail(error);};this.worker.postMessage({mode:'input',url:this.inputUrl,port:this.processor.port},[this.processor.port]);});
     if(this.stopped)return;
    }else this.processor.port.onmessage=event=>{
      if(this.stopped)return;
      if(!(event.data instanceof ArrayBuffer)||event.data.byteLength!==640){this.fail(Error('Invalid realtime microphone packet'));return;}
      if(this.pending>=16){this.fail(Error('Realtime microphone output cannot keep up; stop and restart'));return;}
      const pcm=new Uint8Array(event.data),header=new ArrayBuffer(44),v=new DataView(header);
      const text=(at,s)=>{for(let i=0;i<s.length;i++)v.setUint8(at+i,s.charCodeAt(i));};
      text(0,'RIFF');v.setUint32(4,676,true);text(8,'WAVE');text(12,'fmt ');v.setUint32(16,16,true);v.setUint16(20,1,true);v.setUint16(22,1,true);v.setUint32(24,16000,true);v.setUint32(28,32000,true);v.setUint16(32,2,true);v.setUint16(34,16,true);text(36,'data');v.setUint32(40,640,true);
      const sequence=this.sequence++;this.pending++;
      this.chain=this.chain.then(()=>this.stopped?null:this.onChunk(sequence,new Blob([header,pcm],{type:'audio/wav'}))).catch(error=>this.fail(error)).finally(()=>this.pending--);
    };
    this.source.connect(this.processor);this.processor.connect(this.context.destination);
   }catch(error){this.stop();throw error;}
  }
  fail(error){if(this.stopped)return;this.stop();this.onError(error);}
  stop(){if(this.stopped)return;this.stopped=true;this.source?.disconnect();this.processor?.disconnect();if(this.worker){this.worker.terminate();this.worker=null;}else if(this.processor)this.processor.port.onmessage=null;this.stream?.getTracks().forEach(t=>t.stop());this.context?.close().catch(()=>{});this.release?.();this.release=null;window.removeEventListener('pagehide',this.hide);}
 }
 window.AI2AppsAvatarRealtimeCapture=Capture;
})();
