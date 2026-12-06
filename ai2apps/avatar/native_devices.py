"""Host-owned virtual-device output; no device installation inside model Workers."""
from __future__ import annotations
import asyncio,json,os,sys
from contextlib import suppress
from pathlib import Path
from ai2apps.studio.repository import StudioRepositoryError
from ai2apps.avatar.wire import packet


def executable():
    # Same trusted packaged-bin contract as the existing native person-mask tool.
    configured=os.environ.get('AI2APPS_NATIVE_TOOLS_ROOT')
    candidates=[Path(configured)/'ai2apps-media-bridge'] if configured else []
    candidates += [parent/'bin/ai2apps-media-bridge' for parent in Path(sys.executable).resolve().parents]
    return next((p for p in candidates if p.is_file() and os.access(p,os.X_OK)),None)

async def status():
    tool=executable()
    if tool is None:return {'available':False,'camera':False,'microphone':False,'reason':'desktop_update_required'}
    try:
        process=await asyncio.create_subprocess_exec(str(tool),'--status',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
        try:out,_=await asyncio.wait_for(process.communicate(),5)
        except BaseException:
            if process.returncode is None:process.kill();await process.wait()
            raise
        value=json.loads(out)
        if process.returncode or value.get('schema')!='ai2apps.media-devices/v1' or any(type(value.get(k)) is not bool for k in ['camera','microphone']):raise ValueError('Invalid native status')
        return {'available':True,**value,'reason':None if value['camera'] and value['microphone'] else 'setup_required'}
    except (OSError,ValueError,asyncio.TimeoutError):return {'available':True,'camera':False,'microphone':False,'reason':'device_status_unavailable'}

async def setup(actor_id):
    from ai2apps.helper_control import HelperControlClient,HelperControlError
    try:
        helper=HelperControlClient.from_environment()
        if helper is None:raise HelperControlError('Desktop Helper unavailable')
        return await asyncio.to_thread(helper.setup_media_devices,actor_user_id=actor_id)
    except HelperControlError as error:raise StudioRepositoryError('native_setup_unavailable','Update the desktop App to configure virtual devices',status_code=409) from error

class NativeOutput:
    def __init__(self,session,state):
        self.session=session;self.state=state;self.process=None;self.task=None;self.closed=False;self.error=None
    async def start(self):
        tool=executable()
        if tool is None:raise StudioRepositoryError('native_devices_unavailable','Update the desktop App to use integrated virtual devices',status_code=409)
        settings=self.session['settings'];driver=settings['driver']
        if driver not in {'phonetic','idle'}:raise StudioRepositoryError('native_driver_unsupported','Choose the fast realtime mouth driver for integrated devices',status_code=409)
        audio=driver=='phonetic' and settings.get('syncAudio',True)
        args=[str(tool),'--buffer-ms',str(settings.get('bufferMs',0) if audio else 0)]
        from ai2apps.avatar.presentation import CANVASES
        width,height=CANVASES.get(settings.get('canvas'),(1280,720))
        args+=['--size',f'{width}x{height}','--background',settings.get('background','green')]
        if not audio:args.append('--video-only')
        self.process=await asyncio.create_subprocess_exec(*args,stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,limit=4096)
        try:
            line=await asyncio.wait_for(self.process.stdout.readline(),5)
            if line!=b'{"status":"ready"}\n':raise ValueError('Native output did not start')
        except BaseException:
            await self.close()
            raise StudioRepositoryError('native_devices_not_ready','Enable virtual devices and stop output from other AI2Apps instances before retrying',status_code=409) from None
        self.task=asyncio.create_task(self.run())
        return {'status':'running','camera':'AI2Apps Camera','microphone':'AI2Apps Microphone' if audio else None}
    async def run(self):
        try:
            pipeline=self.state.get('pipeline')
            if pipeline:
                async for data in pipeline.output(lambda:asyncio.sleep(0,result=self.closed)):
                    await self.write(data)
            else:
                index=-1
                while not self.closed and self.state.get('key'):
                    event=self.state['event']
                    if self.state['frame'] and self.state['index']!=index:
                        index=self.state['index'];await self.write(packet('frame',self.state['pts'],self.state['frame'],index=index))
                    with suppress(asyncio.TimeoutError):await asyncio.wait_for(event.wait(),1)
        except asyncio.CancelledError:raise
        except Exception:self.error='native_output_stopped'
        finally:await self.close(cancel=False)
    async def write(self,data):
        if self.closed:raise RuntimeError('Output stopped')
        self.process.stdin.write(data)
        await asyncio.wait_for(self.process.stdin.drain(),1)
    async def close(self,*,cancel=True):
        self.closed=True
        if cancel and self.task and self.task is not asyncio.current_task():
            self.task.cancel();await asyncio.gather(self.task,return_exceptions=True)
        process=self.process
        if process and process.returncode is None:
            with suppress(ProcessLookupError):process.terminate()
            try:await asyncio.wait_for(process.wait(),3)
            except asyncio.TimeoutError:
                with suppress(ProcessLookupError):process.kill()
                await process.wait()
    def snapshot(self):return {'status':'failed' if self.error else 'stopped' if self.closed else 'running','error':self.error}
