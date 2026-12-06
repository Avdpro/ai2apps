/* Continuous PCM ring; native-rate output with a bounded, band-limited resampler. */
class AvatarPCMOutput extends AudioWorkletProcessor {
 constructor(options){
  super();this.target=Math.ceil(options.processorOptions.bufferMs*16);this.ring=new Float32Array(this.target+16064);this.read=0;this.write=0;this.size=0;this.first=null;this.last=null;this.played=0;this.phase=0;this.playing=false;this.failed=false;this.clock=0;this.ratio=16000/sampleRate;
  // 32-tap windowed-sinc interpolation, <=1 ms lookahead. Preserve exact PCM
  // at16kHz; native device rates avoid an extra browser resampling context.
  this.taps=[];
  if(sampleRate!==16000)for(let p=0;p<256;p++){
   const frac=p/256,w=new Float32Array(32);let sum=0;
   for(let j=0;j<32;j++){const x=j-15-frac,sinc=Math.abs(x)<1e-12?1:Math.sin(Math.PI*x)/(Math.PI*x);w[j]=Math.abs(x)<16?sinc*(.5+.5*Math.cos(Math.PI*x/16)):0;sum+=w[j];}
   for(let j=0;j<32;j++)w[j]/=sum;this.taps.push(w);
  }
  this.port.onmessage=event=>{try{
   const d=event.data;if(this.failed)return;
   if(d.type!=='pcm'||!(d.body instanceof ArrayBuffer)||d.body.byteLength!==640||!Number.isSafeInteger(d.ptsUs)||d.ptsUs<0||(this.last!==null&&d.ptsUs!==this.last+20000))throw Error('Realtime output PCM discontinuity');
   if(this.size+320>this.ring.length-32)throw Error('Realtime output buffer exceeded limit');
   if(this.first===null)this.first=d.ptsUs;this.last=d.ptsUs;
   const v=new DataView(d.body);for(let i=0;i<320;i++){this.ring[this.write]=v.getInt16(i*2,true)/32768;this.write=(this.write+1)%this.ring.length;this.size++;}
  }catch(error){this.fail(error.message);}};
 }
 fail(message){if(this.failed)return;this.failed=true;this.port.postMessage({type:'error',message});}
 process(inputs,outputs){
  const out=outputs[0]?.[0];if(!out)return true;out.fill(0);if(this.failed)return true;
  if(sampleRate<16000||sampleRate>192000){this.fail('Unsupported realtime output sample rate');return true;}
  if(!this.playing){if(this.size<this.target)return true;this.playing=true;}
  const need=Math.ceil(this.phase+out.length*this.ratio)+(sampleRate===16000?0:16);
  if(this.size<need){this.fail('Realtime audio output underrun; reopen output');return true;}
  if(this.clock<=0){this.port.postMessage({type:'clock',ptsUs:this.first+this.played*1000000/sampleRate,time:currentFrame/sampleRate});this.clock=sampleRate*.04;}
  for(let i=0;i<out.length;i++){
   if(sampleRate===16000)out[i]=this.ring[this.read];
   else{const w=this.taps[Math.min(255,Math.floor(this.phase*256))];let value=0;for(let j=0;j<32;j++)value+=w[j]*this.ring[(this.read+j-15+this.ring.length)%this.ring.length];out[i]=value;}
   this.phase+=this.ratio;while(this.phase>=1-1e-12){this.phase=Math.max(0,this.phase-1);this.read=(this.read+1)%this.ring.length;this.size--;}
  }
  this.played+=out.length;this.clock-=out.length;return true;
 }
}
registerProcessor('ai2apps-avatar-pcm-output',AvatarPCMOutput);
