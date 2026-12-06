"""Display-only foreground framing; never changes saved Gaussian coordinates."""
import io,zipfile
from PIL import Image,ImageChops

def framed_preview(directory):
    with Image.open(directory/'preview.png') as source:
        source.load();image=source.copy()
    bounds=preview_crop(directory,image)
    if bounds:image=image.crop(bounds)
    output=io.BytesIO();image.save(output,'PNG');return output.getvalue()

def preview_crop(directory,image):
    if image.mode=='RGBA':bounds=image.getchannel('A').point(lambda n:255 if n>8 else 0).getbbox()
    else:
        rgb=image.convert('RGB');difference=ImageChops.difference(rgb,Image.new('RGB',rgb.size,'white'));r,g,b=difference.split()
        bounds=ImageChops.lighter(ImageChops.lighter(r,g),b).point(lambda n:255 if n>8 else 0).getbbox()
    # Preserve white clothing and pale body details using the stored alpha mask.
    bundle=directory/'asset.avatar'
    if bundle.is_file():
        with zipfile.ZipFile(bundle) as archive:
            if 'body.png' in archive.namelist():
                with Image.open(io.BytesIO(archive.read('body.png'))) as body:
                    if body.size==image.size and body.mode=='RGBA':
                        box=body.getchannel('A').point(lambda n:255 if n>8 else 0).getbbox()
                        if box:bounds=box if not bounds else (min(box[0],bounds[0]),min(box[1],bounds[1]),max(box[2],bounds[2]),max(box[3],bounds[3]))
    if bounds:
        pad=max(8,round(max(bounds[2]-bounds[0],bounds[3]-bounds[1])*.025))
        return (max(0,bounds[0]-pad),max(0,bounds[1]-pad),min(image.width,bounds[2]+pad),min(image.height,bounds[3]+pad))
