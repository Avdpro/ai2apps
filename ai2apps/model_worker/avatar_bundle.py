"""Portable, non-executable avatar asset bundles shared by Host and model workers."""
from __future__ import annotations
import array
import hashlib
import io
import json
import math
import struct
import sys
import zipfile
from pathlib import Path

SCHEMA = 'ai2apps.avatar-asset/v1'
MEDIA_TYPE = 'application/vnd.ai2apps.avatar+zip'
MAX_BUNDLE_BYTES = 64 * 1024 * 1024
FILES = frozenset({'manifest.json','avatar.safetensors','portrait.png','preview.png','body.png','body-mask.png','neck-mask.png','foreground.png'})
REQUIRED = {'manifest.json','avatar.safetensors','portrait.png','preview.png'}

class AvatarBundleError(ValueError):
    pass

def _json(data):
    def pairs(items):
        result = {}
        for key,value in items:
            if key in result: raise AvatarBundleError('Duplicate JSON key')
            result[key]=value
        return result
    try: return json.loads(data,object_pairs_hook=pairs,parse_constant=lambda _: (_ for _ in ()).throw(AvatarBundleError('Nonfinite JSON')))
    except (ValueError,UnicodeError,RecursionError) as error: raise AvatarBundleError('Invalid avatar metadata') from error

def validate_tensors(data):
    if len(data)<8: raise AvatarBundleError('Missing Gaussian tensor header')
    length=struct.unpack('<Q',data[:8])[0]
    if not 1<=length<=64*1024 or 8+length>len(data): raise AvatarBundleError('Invalid Gaussian tensor header')
    tensors=_json(data[8:8+length]); spans=[]
    if not isinstance(tensors,dict):raise AvatarBundleError('Invalid tensor index')
    expected={'xyz':(-1,3),'rotation':(-1,4),'scaling':(-1,3),'opacity':(-1,1),'shs':(-1,1,3),'shape':(1,300)}
    count=None
    if 'offset' in tensors:expected['offset']=(-1,3)
    for key,shape in expected.items():
        entry=tensors.get(key,{})
        dims=entry.get('shape');offsets=entry.get('data_offsets')
        if entry.get('dtype')!='F32' or not isinstance(dims,list) or len(dims)!=len(shape) or any(type(v)!=int or v<1 for v in dims):raise AvatarBundleError('Unsupported Gaussian tensor geometry')
        if key=='shape':
            if tuple(dims)!=shape:raise AvatarBundleError('Invalid FLAME identity')
        else:
            if not 1<=dims[0]<=100000 or tuple(dims[1:])!=shape[1:]:raise AvatarBundleError('Invalid Gaussian dimensions')
            if count is not None and count!=dims[0]:raise AvatarBundleError('Inconsistent Gaussian count')
            count=dims[0]
        size=math.prod(dims)*4
        if not isinstance(offsets,list) or len(offsets)!=2 or any(type(v)!=int for v in offsets):raise AvatarBundleError('Invalid Gaussian offsets')
        begin,end=offsets
        if not 0<=begin<end<=len(data)-8-length or end-begin!=size:raise AvatarBundleError('Invalid Gaussian data range')
        spans.append((begin,end))
        values=array.array('f');values.frombytes(data[8+length+begin:8+length+end])
        if sys.byteorder!='little':values.byteswap()
        if not all(math.isfinite(v) for v in values):raise AvatarBundleError('Nonfinite Gaussian values')
        if key=='opacity' and any(v<0 or v>1 for v in values):raise AvatarBundleError('Invalid opacity')
        if key=='scaling' and any(v<=0 or v>1 for v in values):raise AvatarBundleError('Invalid Gaussian scale')
    if any(a[1]>b[0] for a,b in zip(sorted(spans),sorted(spans)[1:])):raise AvatarBundleError('Overlapping tensor ranges')
    ordered=sorted(spans)
    if ordered[0][0]!=0 or ordered[-1][1]!=len(data)-8-length or any(a[1]!=b[0] for a,b in zip(ordered,ordered[1:])):raise AvatarBundleError('Incomplete tensor payload')
    if set(tensors)-set(expected)-{'offset','__metadata__'}:raise AvatarBundleError('Unsupported avatar tensors')
    return count

def validate_bundle(data):
    from PIL import Image
    if not isinstance(data,bytes) or not 1<=len(data)<=MAX_BUNDLE_BYTES:raise AvatarBundleError('Avatar bundle exceeds size limit')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos=archive.infolist();names=[i.filename for i in infos]
            if len(names)!=len(set(names)) or not REQUIRED.issubset(names) or set(names)-FILES:raise AvatarBundleError('Invalid avatar file index')
            if sum(i.file_size for i in infos)>MAX_BUNDLE_BYTES or any(i.flag_bits&1 or i.file_size>MAX_BUNDLE_BYTES or ((i.external_attr>>16)&0o170000)==0o120000 for i in infos):raise AvatarBundleError('Invalid avatar archive entry')
            files={name:archive.read(name) for name in names}
    except (zipfile.BadZipFile,RuntimeError,OSError) as error:raise AvatarBundleError('Invalid avatar archive') from error
    if len(files['manifest.json'])>64*1024:raise AvatarBundleError('Avatar metadata exceeds size limit')
    manifest=_json(files['manifest.json'])
    if not isinstance(manifest,dict) or manifest.get('schema')!=SCHEMA or manifest.get('kind')!='lam-gaussian-head':raise AvatarBundleError('Unsupported avatar asset format')
    if not isinstance(manifest.get('modelId'),str) or not 1<=len(manifest['modelId'])<=255:raise AvatarBundleError('Missing avatar model identity')
    count=validate_tensors(files['avatar.safetensors'])
    for name,value in files.items():
        if not name.endswith('.png'):continue
        try:
            with Image.open(io.BytesIO(value)) as image:
                if image.format!='PNG' or image.width*image.height>16_000_000:raise AvatarBundleError('Invalid avatar image')
                image.verify()
        except (OSError,ValueError,Image.DecompressionBombError) as error:raise AvatarBundleError('Invalid avatar image') from error
    composition=manifest.get('composition') or {}
    if 'body.png' in files:
        if not isinstance(composition,dict) or composition.get('schema')!='ai2apps.avatar-composition/v1' or composition.get('body_motion')!='static':raise AvatarBundleError('Missing body composition metadata')
        size=composition.get('size');matrix=composition.get('head_to_canvas');seam=composition.get('neck_seam')
        render_size=composition.get('render_size',[512,512]);pose=composition.get('base_pose',{})
        if not isinstance(render_size,list) or len(render_size)!=2 or any(type(v)!=int or not 512<=v<=1536 or v%2 for v in render_size):raise AvatarBundleError('Invalid head render size')
        if pose:
            if not isinstance(pose,dict) or set(pose)!={'rotation','neck'}:raise AvatarBundleError('Invalid source head pose')
            for values in pose.values():
                if not isinstance(values,list) or len(values)!=1 or not isinstance(values[0],list) or len(values[0])!=3 or any(type(v) not in {int,float} or not math.isfinite(v) or abs(v)>3.2 for v in values[0]):raise AvatarBundleError('Invalid source head pose')

        if not isinstance(size,list) or len(size)!=2 or any(type(v)!=int or not 2<=v<=4096 or v%2 for v in size):raise AvatarBundleError('Invalid body canvas')
        if not isinstance(matrix,list) or len(matrix)!=2 or any(not isinstance(row,list) or len(row)!=3 for row in matrix):raise AvatarBundleError('Invalid head transform')
        if any(type(v) not in {int,float} or not math.isfinite(v) or abs(v)>32768 for row in matrix for v in row) or abs(matrix[0][0]*matrix[1][1]-matrix[0][1]*matrix[1][0])<1e-6:raise AvatarBundleError('Invalid head transform')
        if not isinstance(seam,list) or len(seam)!=2 or any(type(v) not in {int,float} or not math.isfinite(v) for v in seam) or not 0<=seam[0]<seam[1]<=size[1]:raise AvatarBundleError('Invalid neck seam')
        for name in ['body.png','neck-mask.png']:
            if name not in files:continue
            with Image.open(io.BytesIO(files[name])) as layer:
                if list(layer.size)!=size or (name=='body.png' and layer.mode!='RGBA'):raise AvatarBundleError('Body layer geometry mismatch')
    return {'schema':SCHEMA,'kind':'lam-gaussian-head','modelId':manifest['modelId'],
            'gaussians':count,'hasBody':'body.png' in files,'composition':composition,'sha256':hashlib.sha256(data).hexdigest()},files

def create_bundle(directory, *, model_id, portrait, preview, body=None, composition=None, neck_mask=None):
    """Called by a trusted reconstruction adapter after successful inference."""
    manifest={'schema':SCHEMA,'kind':'lam-gaussian-head','modelId':model_id,'composition':composition or {}}
    target=io.BytesIO()
    with zipfile.ZipFile(target,'w',compression=zipfile.ZIP_DEFLATED) as out:
        out.writestr('manifest.json',json.dumps(manifest,allow_nan=False))
        out.writestr('avatar.safetensors',(Path(directory)/'avatar.safetensors').read_bytes())
        out.writestr('portrait.png',portrait);out.writestr('preview.png',preview)
        if body is not None:out.writestr('body.png',body)
        if neck_mask is not None:out.writestr('neck-mask.png',neck_mask)
    data=target.getvalue();validate_bundle(data);return data
