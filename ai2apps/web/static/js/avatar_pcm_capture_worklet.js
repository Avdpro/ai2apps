/* Mono PCM16 at 16 kHz, 20 ms packets. No microphone monitoring. */
class AvatarPCMInput extends AudioWorkletProcessor {
  constructor(){super();this.pcm=new Int16Array(320);this.at=0;this.phase=0;this.sum=0;this.count=0;}
  process(inputs,outputs){
    for(const bus of outputs)for(const channel of bus)channel.fill(0);
    const input=inputs[0]?.[0];if(!input)return true;
    for(const sample of input){
      this.sum+=sample;this.count++;this.phase+=16000;
      if(this.phase>=sampleRate){
        this.phase-=sampleRate;const value=this.sum/this.count;this.sum=0;this.count=0;
        this.pcm[this.at++]=Math.round(Math.max(-1,Math.min(1,value))*32767);
        if(this.at===320){this.port.postMessage(this.pcm.buffer,[this.pcm.buffer]);this.pcm=new Int16Array(320);this.at=0;}
      }
    }
    return true;
  }
}
registerProcessor('ai2apps-avatar-pcm-input',AvatarPCMInput);
