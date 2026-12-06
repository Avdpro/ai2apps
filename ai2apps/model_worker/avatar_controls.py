"""Bounded declaration-driven avatar controls; renderer semantics belong to Packages."""
import asyncio
import inspect
import math
import re
from .protocol import ModelWorkerError

SCHEMA='ai2apps.avatar-controls/v1'
_ID=re.compile(r'^[A-Za-z][A-Za-z0-9._-]{0,63}$')

def _error(message):raise ModelWorkerError(message,code='avatar_control_invalid',status_code=422)
def _id(value):return isinstance(value,str) and bool(_ID.fullmatch(value))

def validate_declaration(value):
    if not isinstance(value,dict) or set(value)!={'schema','channels'} or value.get('schema')!=SCHEMA:_error('Invalid avatar control declaration')
    channels=value['channels']
    if not isinstance(channels,dict) or not 1<=len(channels)<=16:_error('Invalid avatar control channels')
    for channel,spec in channels.items():
        if not _id(channel) or not isinstance(spec,dict) or set(spec)!={'fields'}:_error('Invalid avatar control channel')
        fields=spec['fields']
        if not isinstance(fields,dict) or not 1<=len(fields)<=16:_error('Invalid avatar control fields')
        for name,field in fields.items():
            if not _id(name) or not isinstance(field,dict) or field.get('type') not in {'enum','number','integer','boolean'}:_error('Invalid avatar control field')
            kind=field['type'];keys={'type','required'}|({'values'} if kind=='enum' else {'min','max'} if kind in {'number','integer'} else set())
            if set(field)!=keys or type(field['required']) is not bool:_error('Invalid avatar control field shape')
            if kind=='enum':
                values=field['values']
                if not isinstance(values,list) or not 1<=len(values)<=32 or any(not _id(v) for v in values) or len(set(values))!=len(values):_error('Invalid avatar control enum')
            elif kind in {'number','integer'}:
                lo,hi=field['min'],field['max'];types=(int,) if kind=='integer' else (int,float)
                if type(lo) not in types or type(hi) not in types or not math.isfinite(lo) or not math.isfinite(hi) or not -1000000<=lo<=hi<=1000000:_error('Invalid avatar control range')
    return value

def normalize_control(declaration,value):
    channels=validate_declaration(declaration)['channels']
    if not isinstance(value,dict) or set(value)!={'channel','values'} or not _id(value.get('channel')) or value.get('channel') not in channels:_error('Avatar control channel is undeclared')
    fields=channels[value['channel']]['fields'];values=value['values']
    if not isinstance(values,dict) or not values or set(values)-set(fields) or any(f['required'] and name not in values for name,f in fields.items()):_error('Avatar control fields are undeclared or missing')
    for name,amount in values.items():
        f=fields[name];kind=f['type']
        if kind=='boolean':valid=type(amount) is bool
        elif kind=='enum':valid=isinstance(amount,str) and amount in f['values']
        else:valid=type(amount) in ((int,) if kind=='integer' else (int,float)) and math.isfinite(amount) and f['min']<=amount<=f['max']
        if not valid:_error('Avatar control value is outside its declaration')
    return {'channel':value['channel'],'values':dict(values)}

async def apply_control(adapter,record,declaration,sequence,value):
    command=normalize_control(declaration,value)
    if type(sequence) is not int or sequence<0 or sequence!=record.get('avatar_control_sequence',0):raise ModelWorkerError('Avatar control sequence is stale',code='stale_control',status_code=409)
    if record.get('avatar_control_unknown'):raise ModelWorkerError('Prior avatar control outcome is unknown; reopen stream',code='control_unknown',status_code=409)
    lock=record.setdefault('avatar_control_lock',asyncio.Lock())
    if lock.locked():raise ModelWorkerError('Avatar control is busy',code='control_busy',status_code=409)
    handler=getattr(adapter,'apply_avatar_control',None)
    if not callable(handler):raise ModelWorkerError('Avatar control adapter is unavailable',code='unsupported',status_code=409)
    async with lock:
        expected=dict(command['values'])
        try:
            if inspect.iscoroutinefunction(handler):result=await asyncio.wait_for(handler(record['request_id'],sequence,command['channel'],dict(expected)),5)
            else:result=await asyncio.wait_for(asyncio.to_thread(handler,record['request_id'],sequence,command['channel'],dict(expected)),5)
            if (not isinstance(result,dict) or set(result)!={'applied','sequence','channel','effective'} or result['applied'] is not True or type(result['sequence']) is not int or result['sequence']!=sequence or result['channel']!=command['channel'] or normalize_control(declaration,{'channel':result['channel'],'values':result['effective']})['values']!=expected):raise ModelWorkerError('Avatar control was not confirmed',code='control_unknown',status_code=409)
            if record.get('cancel_requested') or record.get('status')!='running':raise ModelWorkerError('Avatar stream ended during control',code='control_unknown',status_code=409)
            record['avatar_control_sequence']=sequence+1
            return dict(result)
        except asyncio.CancelledError:
            record['avatar_control_unknown']=True
            raise
        except Exception:
            record['avatar_control_unknown']=True
            raise ModelWorkerError('Avatar control outcome is unknown; reopen stream',code='control_unknown',status_code=409) from None
