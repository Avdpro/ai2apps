"""Bounded local avatar output packets, shared PCM/JPEG presentation clock."""
import json
import struct

MEDIA_TYPE='application/x-ai2apps-avatar-stream'
MAX_PAYLOAD=2*1024*1024

def packet(kind,pts,data,**fields):
    if kind not in {'audio','frame'} or type(pts)!=int or pts<0 or not 0<len(data)<=MAX_PAYLOAD:
        raise ValueError('Invalid avatar output packet')
    header=json.dumps({'kind':kind,'ptsUs':pts,'bytes':len(data),**fields},separators=(',',':')).encode()
    if len(header)>2048:raise ValueError('Avatar output header too large')
    return struct.pack('<I',len(header))+header+data

def pcm_wav(data,samples=320):
    """Strict mono PCM16/16kHz, fixed-size chunk; reject RIFF tricks/trailing data."""
    import io,wave
    if len(data)!=samples*2+44:raise ValueError('Expected canonical fixed-size PCM WAV')
    try:
        with wave.open(io.BytesIO(data)) as wav:
            if (wav.getnchannels(),wav.getsampwidth(),wav.getframerate(),wav.getcomptype(),wav.getnframes())!=(1,2,16000,'NONE',samples):raise ValueError('Invalid PCM geometry')
            pcm=wav.readframes(samples)
        if len(pcm)!=samples*2:raise ValueError('Truncated PCM')
    except (wave.Error,EOFError) as error:raise ValueError('Invalid PCM WAV') from error
    return pcm
