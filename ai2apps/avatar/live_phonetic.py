"""Host-owned short PCM input and revocable synchronized frame/audio output."""
import asyncio,time
from collections import deque
from contextlib import suppress
import httpx
from ai2apps.avatar.wire import packet,pcm_wav
from ai2apps.avatar.bundle import MEDIA_TYPE
from ai2apps.avatar.workspace import frames
from ai2apps.http_streaming import close_stream
from ai2apps.studio.repository import StudioRepositoryError

class PhoneticPipeline:
    realtime=True
    def __init__(self,workspace,scope,principal,session,state):
        self.workspace=workspace;self.scope=scope;self.principal=principal;self.session=session;self.state=state
        self.worker_queued=0;self.sequence=0;self.next_record=0;self.records=deque(maxlen=256);self.lock=asyncio.Lock();self.closed=False
        self.last_input=time.monotonic();self.input_started=None;self.event=asyncio.Event();self.client=None;self.response=None
        state.update(audioReady=False,latencyMs=0,processingMs=0)

    def emit(self,kind,pts,data,**fields):
        self.records.append((self.next_record,packet(kind,pts,data,**fields)));self.next_record+=1
        self.event.set();self.event=asyncio.Event()

    async def push(self,sequence,data):
        async with self.lock:
            if self.closed or not self.state.get('audioReady'):raise StudioRepositoryError('avatar_not_ready','Audio renderer is not ready',status_code=409)
            if type(sequence)!=int or sequence!=self.sequence:raise StudioRepositoryError('avatar_audio_sequence','Audio chunk is out of order',status_code=409)
            try:pcm=pcm_wav(data,samples=640 if len(data)==1324 else 320)
            except ValueError as error:raise StudioRepositoryError('avatar_audio_invalid',str(error)) from error
            # Do not silently accumulate a network/model stall. The user must
            # restart after an uncertain input submission, never auto-replay it.
            before=time.monotonic()
            try:
                for offset in range(0,len(pcm),640):
                    tick=sequence+offset//640
                    # Admission backpressure for browser/OS delivery bursts.
                    # Queue occupancy is an upper estimate, never a permission
                    # to exceed the Worker's fixed input bound or replay data.
                    if self.worker_queued>=4:
                        await asyncio.sleep(min(.1,(self.worker_queued-3)*.02))
                        if self.closed or not self.state.get('audioReady'):raise RuntimeError('Realtime input stopped')
                    result=await self.client.post(self.worker_url,content=pcm[offset:offset+640],headers={**self.worker_headers,'X-Avatar-Request':self.session['id'],'X-Avatar-Sequence':str(tick),'Content-Type':'application/octet-stream'},timeout=2)
                    if result.is_error:raise RuntimeError('Worker rejected realtime audio')
                    self.worker_queued=max(0,min(8,int(result.json().get('queued',0))))
            except (httpx.HTTPError,RuntimeError) as error:
                self.closed=True
                raise StudioRepositoryError('avatar_audio_input_failed','Realtime input stopped; stop and restart the session',status_code=409) from error
            self.last_input=time.monotonic()
            if self.input_started is None:self.input_started=before-.02
            if self.session['settings'].get('syncAudio',True):
                for offset in range(0,len(pcm),640):self.emit('audio',(sequence+offset//640)*20000,pcm[offset:offset+640],sampleRate=16000,channels=1)
            self.sequence+=len(pcm)//640
            return {'accepted':sequence,'queued':result.json().get('queued',0)}

    async def watchdog(self):
        while not self.closed:
            await asyncio.sleep(1)
            if time.monotonic()-self.last_input>30:raise TimeoutError('Microphone audio input timed out')

    async def run(self):
        w=self.workspace;s=self.session;state=self.state;identifier=s['id'];watch=None
        try:
            presentation=None
            if s['settings'].get('canvas'):
                from ai2apps.avatar.presentation import Presentation,resolve_background
                background=resolve_background(w,self.scope,s['assetId'],s['settings']['backgroundId']) if s['settings'].get('backgroundId') else None
                presentation=Presentation(s['settings'],background);state['presentation']=presentation
            asset=(w.repository.directory(self.scope,s['assetId'])/'asset.avatar').read_bytes()
            self.response=await w.runtime.model_invocations.invoke_foreground_multipart(s['modelId'],'avatar_live',
                data={'schema':'ai2apps.avatar-live/v1','stream':'true','driver':'phonetic','background':s['settings']['background'],'framing':s['settings']['framing'],'fps':25,'expression':s['settings']['expression'],'intensity':s['settings']['intensity'],**({'blink':s['settings']['blink']} if s['settings'].get('preview') else {}),**({'transparent':'true','mouth_smoothing':s['settings']['mouthSmoothing']} if presentation else {}),**({'nod':s['settings']['speechNod']} if 'speechNod' in s['settings'] else {})},
                files={'asset':('asset.avatar',asset,MEDIA_TYPE)},request_id=identifier,context=w._context(self.principal,self.scope,identifier))
            if self.response.status_code>=400:raise ValueError('Worker rejected phonetic live mode')
            from ai2apps.model_providers import list_package_models
            from ai2apps.model_invocation import _worker_url
            model=next(m for m in list_package_models(w.runtime) if m.id==s['modelId'])
            self.worker_url=_worker_url(model,'/v1/control/avatar-audio');self.worker_headers=dict(model.internal_headers or {})
            self.client=httpx.AsyncClient(trust_env=False,limits=httpx.Limits(max_connections=2,max_keepalive_connections=2))
            state['audioReady']=True;self.last_input=time.monotonic()
            watch=asyncio.create_task(self.watchdog())
            iterator=frames(self.response.body_iterator).__aiter__()
            while not self.closed:
                next_frame=asyncio.create_task(iterator.__anext__())
                try:
                    done,_=await asyncio.wait({next_frame,watch},return_when=asyncio.FIRST_COMPLETED)
                    if watch in done:watch.result()
                    index,pts,image=next_frame.result()
                finally:
                    if not next_frame.done():next_frame.cancel();await asyncio.gather(next_frame,return_exceptions=True)
                if state.get('gesture'):
                    from ai2apps.avatar.gestures import apply_live
                    image=await apply_live(state,image,pts)
                if presentation:image=await presentation.compose(image,pts)
                state.update(frame=image,index=index,pts=pts)
                if self.input_started is not None:state['latencyMs']=round((time.monotonic()-self.input_started-pts/1e6)*1000)
                state['event'].set();state['event']=asyncio.Event()
                self.emit('frame',pts,image,index=index)
                if index==0:w.repository.update_session(self.scope,identifier,'running')
                if time.monotonic()-state['started']>=3600:break
            if self.closed:raise RuntimeError('Realtime audio input ended')
            w.repository.update_session(self.scope,identifier,'stopped')
        except asyncio.CancelledError:
            w.repository.update_session(self.scope,identifier,'stopped');raise
        except Exception as error:
            w.repository.update_session(self.scope,identifier,'failed',{'code':'avatar_realtime_failed','message':str(error)[:240]})
        finally:
            if state.get('gesture'):state['gesture'].close()
            if state.get('presentation'):await state['presentation'].close()
            self.closed=True;state['audioReady']=False;state['key']=None;self.event.set();state['event'].set()
            if watch:watch.cancel();await asyncio.gather(watch,return_exceptions=True)
            if self.response is not None:await close_stream(self.response)
            if self.client:await self.client.aclose()
            self.records.clear();w.live.pop(identifier,None)

    async def output(self,disconnected):
        # Join near the live edge. Each consumer has its own bounded cursor.
        cursor=self.next_record
        while not self.closed and self.state.get('key'):
            if await disconnected():break
            event=self.event
            if self.records and cursor<self.records[0][0]:raise RuntimeError('Realtime output consumer fell behind')
            for index,data in tuple(self.records):
                if index>=cursor:yield data;cursor=index+1
            with suppress(asyncio.TimeoutError):await asyncio.wait_for(event.wait(),1)
