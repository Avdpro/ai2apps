"""Host-owned bounded audio-to-avatar pipeline. Every MP4 carries matching audio."""
from __future__ import annotations
import asyncio,io,time,wave,shutil,logging
from pathlib import Path
from ai2apps.avatar.bundle import MEDIA_TYPE
from ai2apps.studio.repository import StudioRepositoryError
from ai2apps.worker_scheduler import WorkloadClass

class LiveAudioPipeline:
    def __init__(self,workspace,scope,principal,session,state):
        self.workspace=workspace;self.scope=scope;self.principal=principal;self.session=session;self.state=state
        self.pending=asyncio.Queue(maxsize=2);self.next_input=0;self.root=workspace.repository.root/'live-audio'/session['id'];self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.asset=workspace.repository.directory(scope,session['assetId'])/'asset.avatar'
        self.state.update(segments={},ready=-1,latencyMs=0,inputSeconds=0.,renderSeconds=0.,audioReady=False)
    def push(self,sequence,data):
        if type(sequence)!=int or sequence!=self.next_input:raise StudioRepositoryError('avatar_audio_sequence','Audio chunk is out of order',status_code=409)
        if not 44<=len(data)<=70000:raise StudioRepositoryError('avatar_audio_invalid','Expected a two-second PCM WAV chunk')
        try:
            with wave.open(io.BytesIO(data),'rb') as wav:
                frames=wav.getnframes()
                if wav.getnchannels()!=1 or wav.getframerate()!=16000 or wav.getsampwidth()!=2 or frames!=32000 or len(wav.readframes(frames))!=frames*2:raise ValueError()
        except (ValueError,EOFError,wave.Error):raise StudioRepositoryError('avatar_audio_invalid','Expected mono 16 kHz PCM16 WAV (exactly 2 seconds)') from None
        if self.pending.full():raise StudioRepositoryError('avatar_audio_overload','Rendering cannot keep up; stop and restart after freeing the GPU',status_code=429)
        self.pending.put_nowait((sequence,data,frames/16000,time.monotonic()));self.next_input+=1
        self.state['inputSeconds']+=frames/16000
        return {'accepted':sequence,'queued':self.pending.qsize()}
    async def run(self):
        workspace=self.workspace;session=self.session;state=self.state;identifier=session['id']
        try:
            warm_started=time.monotonic()
            warm=self.root/'warmup';warm.mkdir(mode=0o700);audio=warm/'speech.wav'
            with wave.open(str(audio),'wb') as wav:
                wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(16000);wav.writeframes(bytes(64000))
            await self.render(-1,2,audio,warm/'source.mp4',warm/'result.mp4')
            shutil.rmtree(warm);state['audioReady']=True
            logging.getLogger(__name__).info('Avatar live models ready session=%s warmup_ms=%d',identifier,round((time.monotonic()-warm_started)*1000))
            while time.monotonic()-state['started']<3600:
                sequence,data,duration,captured=await asyncio.wait_for(self.pending.get(),timeout=30)
                root=self.root/str(sequence);root.mkdir(mode=0o700);audio=root/'speech.wav';audio.write_bytes(data);source=root/'source.mp4';target=root/'result.mp4'
                started=time.monotonic()
                await self.render(sequence,duration,audio,source,target)
                if not target.is_file() or target.stat().st_size>16*1024*1024:raise ValueError('Invalid live segment')
                state['segments'][sequence]=target.read_bytes();state['ready']=sequence
                state['renderSeconds']+=duration;state['latencyMs']=round((time.monotonic()-captured+duration)*1000)
                state['processingMs']=round((time.monotonic()-started)*1000)
                logging.getLogger(__name__).info('Avatar live segment session=%s sequence=%d processing_ms=%d latency_ms=%d',identifier,sequence,state['processingMs'],state['latencyMs'])
                for old in sorted(state['segments'])[:-8]:del state['segments'][old]
                state['event'].set();state['event']=asyncio.Event()
                if sequence==0:workspace.repository.update_session(self.scope,identifier,'running')
                shutil.rmtree(root)
        except asyncio.CancelledError:
            workspace.repository.update_session(self.scope,identifier,'stopped');raise
        except asyncio.TimeoutError:
            workspace.repository.update_session(self.scope,identifier,'failed',{'code':'avatar_audio_input_timeout','message':'No microphone audio received for 30 seconds. Stop and restart microphone input.'})
        except Exception as error:
            workspace.repository.update_session(self.scope,identifier,'failed',{'code':'avatar_audio_live_failed','message':str(error)[:240]})
        finally:
            state['key']=None;state['event'].set();state['segments'].clear();workspace.live.pop(identifier,None);shutil.rmtree(self.root,ignore_errors=True)

    async def render(self,sequence,duration,audio,source,target):
        workspace=self.workspace;session=self.session;identifier=session['id'];settings=session['settings'];context=workspace._context(self.principal,self.scope,identifier)
        head_started=time.monotonic()
        await workspace.runtime.model_invocations.invoke_background_to_file(session['modelId'],'avatar_animation',
            {'schema':'ai2apps.avatar-animation/v1','duration':duration,'fps':25,'background':settings['background'],'framing':settings.get('framing','head'),
             'expression':settings['expression'],'intensity':settings['intensity'],'blink':True,'nod':True,'time_offset':max(0,sequence)*2},source,
            files={'asset':('asset.avatar',self.asset,MEDIA_TYPE)},request_id=f'{identifier}-{sequence}-head',context=context,workload_class=WorkloadClass.LOCAL_FOREGROUND)
        head_ms=round((time.monotonic()-head_started)*1000);mouth_started=time.monotonic()
        await workspace.runtime.model_invocations.invoke_background_to_file(settings['refinerId'],'video_generation',
            {'model':settings['refinerId'],'fragmented':True},target,
            files={'source_video':('source.mp4',source,'video/mp4'),'audio':('speech.wav',audio,'audio/wav')},request_id=f'{identifier}-{sequence}-mouth',context=context,workload_class=WorkloadClass.LOCAL_FOREGROUND)

        logging.getLogger(__name__).info('Avatar live stages session=%s sequence=%d head_ms=%d mouth_ms=%d',identifier,sequence,head_ms,round((time.monotonic()-mouth_started)*1000))
