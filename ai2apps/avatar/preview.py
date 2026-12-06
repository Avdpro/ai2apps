"""Muted owner preview reuses LAM realtime rendering; no capture/device output."""
import asyncio,time
import httpx
from ai2apps.avatar.live_phonetic import PhoneticPipeline
from ai2apps.model_worker.avatar_controls import normalize_control
from ai2apps.studio.repository import StudioRepositoryError

class PreviewPipeline(PhoneticPipeline):
    def __init__(self,*args):
        super().__init__(*args)
        self.control_sequence=0;self.control_lock=asyncio.Lock();self.control_unknown=False;self.touched=time.monotonic()

    async def watchdog(self):
        # Silent PCM advances the existing blink/motion clock without opening an
        # input device. A lost view expires; only its own preview is stopped.
        sequence=0
        while not self.closed:
            if time.monotonic()-self.touched>60:raise TimeoutError('Preview view closed')
            response=await self.client.post(self.worker_url,content=bytes(640),headers={**self.worker_headers,'X-Avatar-Request':self.session['id'],'X-Avatar-Sequence':str(sequence),'Content-Type':'application/octet-stream'},timeout=5)
            if response.is_error:raise RuntimeError('Preview input stopped')
            sequence+=1
            await asyncio.sleep(.02*max(1,int(response.json().get("queued",0))))

    async def control(self,channel,values):
        from ai2apps.model_providers import list_package_models
        from ai2apps.model_invocation import _worker_url
        model=next(m for m in list_package_models(self.workspace.runtime) if m.id==self.session['modelId'])
        declaration=model.metadata['avatar'].get('realtime_controls')
        try:command=normalize_control(declaration,{'channel':channel,'values':values})
        except Exception:raise StudioRepositoryError('avatar_control_invalid','Unsupported preview control') from None
        if channel not in {'face.expression','look.target','motion.options'}:raise StudioRepositoryError('avatar_control_invalid','Unsupported preview channel')
        if self.control_lock.locked() or self.control_unknown:raise StudioRepositoryError('avatar_control_unknown','Stop and restart preview before sending another control',status_code=409)
        async with self.control_lock:
            sequence=self.control_sequence
            try:
                response=await self.client.post(_worker_url(model,'/v1/control/avatar-controls'),json=command,headers={**self.worker_headers,'X-Avatar-Request':self.session['id'],'X-Avatar-Sequence':str(sequence)},timeout=6)
                response.raise_for_status()
                if len(response.content)>4096:raise ValueError('Oversize acknowledgment')
                value=response.json()
                if value.get('applied') is not True or value.get('sequence')!=sequence or value.get('channel')!=channel or value.get('effective')!=command['values']:raise ValueError('Missing control acknowledgment')
                self.control_sequence+=1;self.touched=time.monotonic();return value
            except asyncio.CancelledError:
                self.control_unknown=True;raise
            except (httpx.HTTPError,ValueError):
                self.control_unknown=True
                raise StudioRepositoryError('avatar_control_unknown','Control outcome is unknown; stop and restart preview',status_code=409) from None
