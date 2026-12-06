"""Typed avatar reconstruction/live contracts; never advertised as generic video AI."""
from __future__ import annotations
import math
from .protocol import ModelWorkerError

OPERATIONS={'avatar_reconstruction','avatar_animation','avatar_live'}

def validate_avatar_metadata(metadata,capabilities):
    value=metadata.get('avatar')
    if not isinstance(value,dict) or value.get('schema')!='ai2apps.avatar-provider/v1':raise ValueError('Avatar providers require a typed avatar contract')
    if value.get('asset_kinds')!=['lam-gaussian-head']:raise ValueError('Unsupported avatar asset kinds')
    if not set(capabilities)<=OPERATIONS or not capabilities:raise ValueError('Invalid avatar operations')
    # v1 only transports rendered video. Input-driving and synchronized audio need
    # their own protocol; do not allow packages to claim them before implementation.
    if 'avatar_live' in capabilities:
        drivers=value.get('drivers')
        if drivers not in (['idle'],['idle','phonetic']) or value.get('outputs')!=['mjpeg']:raise ValueError('Invalid avatar live contract')
        if 'phonetic' in drivers and value.get('realtime_audio')!={'schema':'ai2apps.avatar-pcm-input/v1','sample_rate':16000,'channels':1,'chunk_samples':320}:raise ValueError('Invalid avatar PCM input contract')
    if 'live_composition' in value and type(value['live_composition']) is not bool:raise ValueError('Invalid live composition declaration')
    if 'mouth_smoothing' in value and value['mouth_smoothing']!=['off','low','medium','high']:raise ValueError('Invalid mouth smoothing declaration')
    if 'realtime_controls' in value:
        from .avatar_controls import validate_declaration
        validate_declaration(value['realtime_controls'])
    if 'expression_presets' in value:
        from .avatar_controls import _id
        presets=value['expression_presets']
        if not isinstance(presets,list) or not 1<=len(presets)<=32 or any(not _id(v) for v in presets) or len(set(presets))!=len(presets):raise ValueError('Invalid avatar expression catalogue')
    controls=value.get('animation_controls',[])
    if not isinstance(controls,list) or any(c not in {'expression','intensity','blink','nod'} for c in controls):raise ValueError('Invalid avatar animation controls')
    if 'host_audio_pipeline' in value and (type(value['host_audio_pipeline'])!=bool or (value['host_audio_pipeline'] and 'avatar_animation' not in capabilities)):raise ValueError('Invalid Host audio pipeline declaration')
    return value

def validate_avatar_request(operation,payload,parts,models):
    requested=payload.get('model')
    model=next((m for m in models if requested in {m.get('id'),m.get('upstream_id')} and m.get('model_type')=='avatar'),None)
    if model is None or operation not in model.get('capabilities',[]):raise ModelWorkerError('Avatar operation is not declared',code='avatar_operation_not_supported')
    expected='image' if operation=='avatar_reconstruction' else 'asset'
    if set(parts or {})!={expected}:raise ModelWorkerError('Exactly one avatar input is required',code='avatar_input_invalid')
    payload=dict(payload)
    if expected in payload:
        if payload.pop(expected)!={'part':expected}:raise ModelWorkerError('Invalid avatar part descriptor',code='avatar_input_invalid')
    schemas={'avatar_reconstruction':'ai2apps.avatar-reconstruction/v1','avatar_animation':'ai2apps.avatar-animation/v1','avatar_live':'ai2apps.avatar-live/v1'}
    if payload.get('schema')!=schemas[operation]:raise ModelWorkerError('Unsupported avatar request schema',code='avatar_schema_invalid')
    allowed={'model','schema'}
    if operation=='avatar_live':
        allowed|={'stream','driver','background','fps','transparent'}
        if payload.get('transparent',False) not in (True,False,'true','false'):raise ModelWorkerError('Invalid live transparency',code='avatar_mode_invalid')
        driver=payload.get('driver','idle')
        if driver not in model.get('metadata',{}).get('avatar',{}).get('drivers',['idle']) or payload.get('background','green') not in {'green','white','black'} or str(payload.get('fps',30)) not in {'15','24','25','30'}:raise ModelWorkerError('Invalid live mode',code='avatar_mode_invalid')
        if driver=='phonetic':
            if payload.get('fps',25)!=25 and str(payload.get('fps'))!='25':raise ModelWorkerError('Phonetic live mode requires 25 fps')
            allowed|={'expression','intensity','blink','nod','mouth_smoothing','transparent'}
            if payload.get('mouth_smoothing','low') not in {'off','low','medium','high'}:raise ModelWorkerError('Invalid mouth smoothing',code='avatar_mode_invalid')
            if payload.get('transparent',False) not in (True,False,'true','false'):raise ModelWorkerError('Invalid live transparency',code='avatar_mode_invalid')
            normalize_avatar_controls(payload,expressions=model.get('metadata',{}).get('avatar',{}).get('expression_presets',['neutral','smile','laugh','angry','sad']))
    if operation=='avatar_animation':
        allowed|={'duration','fps','background','expression','intensity','blink','nod','time_offset'}
        normalize_avatar_controls(payload,expressions=model.get('metadata',{}).get('avatar',{}).get('expression_presets',['neutral','smile','laugh','angry','sad']))
        try:offset=float(payload.get('time_offset',0))
        except (ValueError,TypeError):raise ModelWorkerError('Invalid animation clock',code='avatar_mode_invalid') from None
        if not math.isfinite(offset) or not 0<=offset<=3600:raise ModelWorkerError('Invalid animation clock',code='avatar_mode_invalid')
        try:duration=float(payload.get('duration',5))
        except (TypeError,ValueError):raise ModelWorkerError('Invalid avatar duration',code='avatar_mode_invalid') from None
        if not math.isfinite(duration) or not .2<=duration<=600 or str(payload.get('fps',25)) not in {'24','25','30'} or payload.get('background','green') not in {'green','white','black'}:raise ModelWorkerError('Invalid avatar animation settings',code='avatar_mode_invalid')
    if operation in {'avatar_live','avatar_animation'}:
        allowed.add('framing')
        if payload.get('framing','body') not in {'body','head'}:raise ModelWorkerError('Invalid avatar framing',code='avatar_mode_invalid')
    if set(payload)-allowed:raise ModelWorkerError('Unknown avatar request field',code='avatar_input_invalid')
    return dict(payload)


def normalize_avatar_controls(payload,*,expressions=None):
    expression=payload.get('expression','neutral')
    from .avatar_controls import _id
    if not _id(expression) or expressions is not None and expression not in expressions:raise ModelWorkerError('Invalid avatar expression',code='avatar_mode_invalid')
    try:intensity=float(payload.get('intensity',.6))
    except (TypeError,ValueError):raise ModelWorkerError('Invalid expression intensity',code='avatar_mode_invalid') from None
    if isinstance(payload.get('intensity'),bool) or not math.isfinite(intensity) or not 0<=intensity<=1:raise ModelWorkerError('Invalid expression intensity',code='avatar_mode_invalid')
    result={'expression':expression,'intensity':intensity}
    for name in ['blink','nod']:
        value=payload.get(name,True)
        if isinstance(value,str) and value.lower() in {'true','false'}:value=value.lower()=='true'
        if type(value)!=bool:raise ModelWorkerError('Invalid natural motion switch',code='avatar_mode_invalid')
        result[name]=value
    return result

