"""Owned live-background media and bounded timestamped canvas composition."""
from __future__ import annotations
import asyncio,io,json,secrets,shutil,logging
from pathlib import Path
from PIL import Image,ImageOps
from ai2apps.studio.repository import StudioRepositoryError

logging.getLogger(__name__).info('Avatar canvas compositor loaded from %s', __file__)

CANVASES={'4:3':(960,720),'16:9':(1280,720),'9:16':(720,1280),'1:1':(720,720)}
COLORS={'green':(0,255,0),'white':(255,255,255),'black':(0,0,0)}

def background_root(service,scope,asset_id):
    service.repository.asset(scope,asset_id)
    return service.repository.directory(scope,asset_id)/'backgrounds'

def resolve_background(service,scope,asset_id,identifier):
    if not isinstance(identifier,str) or len(identifier)!=35 or not identifier.startswith('bg_') or any(c not in '0123456789abcdef' for c in identifier[3:]):
        raise StudioRepositoryError('avatar_background_invalid','Invalid background reference')
    root=background_root(service,scope,asset_id)/identifier
    if not (root/'metadata.json').is_file():raise StudioRepositoryError('avatar_background_missing','Choose the background file again',status_code=404)
    return root,json.loads((root/'metadata.json').read_text())

async def save_background(service,scope,asset_id,data,name):
    root=background_root(service,scope,asset_id);identifier='bg_'+secrets.token_hex(16);folder=root/identifier;folder.mkdir(parents=True)
    try:
        try:
            with Image.open(io.BytesIO(data)) as image:
                if image.width*image.height>16_000_000:raise ValueError('Background image is too large')
                image=ImageOps.exif_transpose(image).convert('RGBA');image.thumbnail((1920,1920));image.save(folder/'image.png')
            value={'id':identifier,'kind':'image','name':name[:120]}
        except (OSError,Image.DecompressionBombError):
            (folder/'video').write_bytes(data)
            value=await asyncio.to_thread(probe_video,folder/'video',identifier,name)
        (folder/'metadata.json').write_text(json.dumps(value));return value
    except BaseException as error:
        shutil.rmtree(folder,ignore_errors=True)
        if not isinstance(error,asyncio.CancelledError):
            raise StudioRepositoryError('avatar_background_invalid','Use a supported image or a video up to 120 seconds') from error
        raise

def probe_video(path,identifier,name):
    import av
    with path.open('rb') as stream:header=stream.read(16)
    format='mov' if header[4:8]==b'ftyp' else 'matroska' if header[:4]==b'\x1aE\xdf\xa3' else None
    if format is None:raise ValueError('Use MP4, MOV or WebM video')
    with av.open(str(path),format=format,options={'protocol_whitelist':'file','enable_drefs':'0'}) as container:
        stream=container.streams.video[0]
        duration=float(stream.duration*stream.time_base if stream.duration is not None else container.duration/1e6)
        if not .1<=duration<=120 or not 1<=stream.width*stream.height<=16_000_000:raise ValueError('Background video exceeds limits')
        next(container.decode(video=0))
    return {'id':identifier,'kind':'video','name':name[:120],'duration':duration,'format':format}

class Presentation:
    def __init__(self,settings,background=None):
        self.size=CANVASES[settings.get('canvas','4:3')];self.color=COLORS[settings.get('background','green')]
        self.background=background;self.static=None;self.decoder=None;self.frames=None;self.current=None;self.next=None;self.last_time=-1.;self.closed=False;self.foreground_crop=None;self.foreground_size=None
        if background and background[1]['kind']=='image':
            with Image.open(background[0]/'image.png') as image:
                layer=ImageOps.fit(image.convert('RGBA'),self.size);self.static=Image.new('RGB',self.size,self.color);self.static.paste(layer,(0,0),layer.getchannel('A'))
    def video_frame(self,pts):
        import av
        if self.decoder is None:
            self.decoder=av.open(str(self.background[0]/'video'),format=self.background[1].get('format'),options={'protocol_whitelist':'file','enable_drefs':'0'})
            self.frames=self.decoder.decode(video=0);stream=self.decoder.streams.video[0];self.video_origin=float((stream.start_time or 0)*stream.time_base)
        t=pts/1e6%self.background[1]['duration']
        if t<self.last_time:
            self.decoder.seek(0);self.frames=self.decoder.decode(video=0);self.current=None;self.next=None
        self.last_time=t
        for _ in range(600):
            if self.next is None:
                self.next=next(self.frames,None)
                if self.next is None:break
            if self.next.time is not None and self.next.time-self.video_origin>t and self.current is not None:break
            self.current=self.next;self.next=None
        else:raise ValueError('Background video timestamps are invalid')
        if self.current is None:raise ValueError('Background video has no frames')
        return ImageOps.fit(self.current.to_image().convert('RGB'),self.size)
    async def compose(self,data,pts):
        future=asyncio.create_task(asyncio.to_thread(self._compose,data,pts))
        try:return await asyncio.shield(future)
        except asyncio.CancelledError:
            await future;raise
    def _compose(self,data,pts):
        if self.closed:raise RuntimeError('Presentation stopped')
        backdrop=self.video_frame(pts) if self.background and self.background[1]['kind']=='video' else self.static
        with Image.open(io.BytesIO(data)) as image:
            if image.width>4096 or image.height>4096 or image.width*image.height>16_000_000:raise ValueError('Avatar frame exceeds canvas limits')
            foreground=image.convert('RGBA')
            if self.foreground_crop is None:
                self.foreground_size=foreground.size
                box=foreground.getchannel('A').point(lambda value:255 if value>8 else 0).getbbox()
                self.foreground_crop=(max(0,box[0]-24),max(0,box[1]-24),min(foreground.width,box[2]+24),min(foreground.height,box[3]+24)) if box else (0,0,*foreground.size)
            if foreground.size!=self.foreground_size:raise ValueError('Avatar stream geometry changed')
            foreground=foreground.crop(self.foreground_crop);scale=min(self.size[0]/foreground.width,self.size[1]/foreground.height)
            foreground=foreground.resize((max(1,round(foreground.width*scale)),max(1,round(foreground.height*scale))),Image.Resampling.LANCZOS)
        canvas=backdrop.copy() if backdrop is not None else Image.new('RGB',self.size,self.color)
        canvas.paste(foreground,((self.size[0]-foreground.width)//2,self.size[1]-foreground.height),foreground.getchannel('A'))
        result=io.BytesIO();canvas.save(result,'JPEG',quality=90);return result.getvalue()
    async def close(self):
        self.closed=True
        if self.decoder:self.decoder.close();self.decoder=None
        self.frames=None;self.current=None;self.next=None;self.static=None
