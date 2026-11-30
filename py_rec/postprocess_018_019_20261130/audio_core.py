"""Offline audio DSP and local assessment. Never changes source audio/firmware."""
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import subprocess
import unicodedata

import numpy as np
from scipy import signal
from scipy import fft, ndimage
from scipy.io import wavfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
CACHE=Path(os.environ['LOCALAPPDATA'])/'microphone-audio-models'
FS=16000

def db(x): return 10*np.log10(np.maximum(x,1e-30))
def gain(db_value): return 10**(db_value/20)
def dump(path,obj): Path(path).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf8')
def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def read(n):
    fs,pcm=wavfile.read(ROOT/f'py_rec/spp_capture_{n:03d}.wav')
    assert fs==FS and pcm.ndim==1 and pcm.dtype==np.int32
    return pcm.astype(float)/2**31, pcm

def gaps_of(pcm):
    d=np.diff(np.r_[False,pcm==0,False].astype(np.int8))
    return [(int(a),int(b)) for a,b in zip(np.flatnonzero(d==1),np.flatnonzero(d==-1)) if b-a>=76]

def regions(length,gaps):
    edges=[0]+[v for pair in gaps for v in pair]+[length]
    return [(a,b) for a,b in zip(edges[::2],edges[1::2]) if b>a]

def psd(x,gaps,n=1024,hop=256,louder=True):
    starts=np.arange(0,len(x)-n+1,hop)
    frame=np.lib.stride_tricks.sliding_window_view(x,n)[::hop].copy()
    frame-=frame.mean(axis=1,keepdims=True)
    win=signal.windows.hann(n,sym=False)
    z=np.fft.rfft(frame*win,axis=1)
    p=abs(z)**2/(FS*np.sum(win**2));p[:,1:-1]*=2
    valid=np.ones(len(starts),dtype=bool)
    for a,b in gaps: valid &= ~((starts<b)&(starts+n>a))
    f=np.fft.rfftfreq(n,1/FS)
    energy=p[:,(f>=100)&(f<7000)].sum(axis=1)
    valid &= energy>1e-18
    if louder and valid.any():valid &= energy>=np.quantile(energy[valid],.4)
    assert valid.any()
    return f,p[valid].mean(axis=0),{'total_frames':len(starts),'selected_frames':int(valid.sum())}

def peq(f0,q,amount):
    w=2*np.pi*f0/FS;a=gain(amount/2);alpha=np.sin(w)/(2*q)
    sos=np.array([1+alpha*a,-2*np.cos(w),1-alpha*a,1+alpha/a,-2*np.cos(w),1-alpha/a])
    return sos/sos[3]

def shelf(f0,amount):
    a=gain(amount/2);w=2*np.pi*f0/FS;c=np.cos(w);s=np.sin(w)
    alpha=s/np.sqrt(2);beta=2*np.sqrt(a)*alpha
    b=[a*((a+1)+(a-1)*c+beta),-2*a*((a-1)+(a+1)*c),a*((a+1)+(a-1)*c-beta)]
    d=[(a+1)-(a-1)*c+beta,2*((a-1)-(a+1)*c),(a+1)-(a-1)*c-beta]
    sos=np.r_[b,d];return sos/sos[3]

def response(config,f):
    h=np.ones(len(f),dtype=float)
    if config.get('hp'):
        _,v=signal.sosfreqz(signal.butter(2,config['hp'],btype='highpass',fs=FS,output='sos'),worN=f,fs=FS);h*=abs(v)
    if config.get('peq'):
        p=config['peq'];_,v=signal.sosfreqz(peq(p['fc'],p['q'],p['gain'])[None],worN=f,fs=FS);h*=abs(v)
    if config.get('shelf'):
        p=config['shelf'];_,v=signal.sosfreqz(shelf(p['fc'],p['gain'])[None],worN=f,fs=FS);h*=abs(v)
    if config.get('presence'):
        p=config['presence'];_,v=signal.sosfreqz(peq(p['fc'],1.,p['gain'])[None],worN=f,fs=FS);h*=abs(v)
    if config.get('inverse_cap'):
        original=abs(np.sinc(3*f/FS)/np.sinc(f/FS))
        h*=np.minimum(1/np.maximum(original,1e-12),gain(config['inverse_cap']))
    if config.get('lp'):
        _,v=signal.sosfreqz(signal.butter(2,config['lp'],btype='lowpass',fs=FS,output='sos'),worN=f,fs=FS);h*=abs(v)
    return h

def fft_eq(x,gaps,config):
    """Offline zero-phase magnitude EQ, reflected padding, reset at missing regions."""
    if not config or not any(config.values()):return x.copy()
    y=np.zeros_like(x)
    for a,b in regions(len(x),gaps):
        part=x[a:b]
        if len(part)<4:y[a:b]=part;continue
        pad=min(2048,len(part)-1)
        extended=np.pad(part,(pad,pad),mode='reflect')
        nfft=fft.next_fast_len(len(extended))
        f=np.fft.rfftfreq(nfft,1/FS)
        z=np.fft.irfft(np.fft.rfft(extended,nfft)*response(config,f),nfft)
        y[a:b]=z[pad:pad+len(part)]
    return y

def gap_fades(x,gaps,milliseconds):
    y=x.copy();length=max(1,round(milliseconds*FS/1000))
    for a,b in regions(len(x),gaps):
        m=min(length,(b-a)//3)
        if m:
            ramp=np.sin(np.linspace(0,np.pi/2,m))**2
            if a>0:y[a:a+m]*=ramp
            if b<len(x):y[b-m:b]*=ramp[::-1]
    return y

def compact_gaps(x,gaps,crossfade_ms=4):
    pieces=[x[a:b].copy() for a,b in regions(len(x),gaps)]
    if not pieces:return x.copy()
    y=pieces[0]
    for part in pieces[1:]:
        m=min(round(crossfade_ms*FS/1000),len(part)//3,len(y)//3)
        if m:
            w=np.linspace(0,1,m)
            y=np.r_[y[:-m],y[-m:]*(1-w)+part[:m]*w,part[m:]]
        else:y=np.r_[y,part]
    return y

def plc_short(x,gaps,max_ms=80):
    """Pitch-cycle repetition only; synthetic concealment, never word restoration."""
    y=x.copy()
    for a,b in gaps:
        if b-a>max_ms*FS/1000 or a<FS//10 or b>=len(x):continue
        past=x[max(0,a-1600):a]
        ac=signal.correlate(past,past,mode='full',method='fft')[len(past)-1:]
        lag=80+int(np.argmax(ac[80:240]))
        pattern=x[a-lag:a]
        fill=np.resize(pattern,b-a)
        envelope=np.exp(-np.linspace(0,1.5,b-a))
        fill*=envelope
        ramp=min(80,(b-a)//3)
        if ramp:
            fill[-ramp:]=fill[-ramp:]*(1-np.linspace(0,1,ramp))+x[b]*np.linspace(0,1,ramp)
        y[a:b]=fill
    return y

def stft_denoise(x,strength=.7,floor_db=-9):
    f,t,z=signal.stft(x,FS,nperseg=512,noverlap=384,boundary='zeros')
    p=abs(z)**2;energy=p.sum(axis=0)
    eligible=energy>1e-16
    noise=np.median(p[:,eligible & (energy<=np.quantile(energy[eligible],.15))],axis=1)
    noise=signal.savgol_filter(noise,11,2)
    mask=np.maximum(gain(floor_db),1-strength*np.maximum(noise[:,None],0)/np.maximum(p,1e-20))
    mask=ndimage.uniform_filter(mask,size=(3,5),mode='nearest')
    _,y=signal.istft(z*mask,FS,nperseg=512,noverlap=384,boundary=True)
    return y[:len(x)]

def compress(x,ratio=2,threshold=-24,attack_ms=10,release_ms=120):
    from scipy.ndimage import maximum_filter1d
    # Running sums can leave tiny negative round-off inside exact-zero gaps.
    # Mean power is mathematically nonnegative; enforce that before sqrt.
    envelope=np.sqrt(np.maximum(ndimage.uniform_filter1d(x*x,size=160,mode='nearest'),0)+1e-20)
    level=20*np.log10(np.maximum(envelope,1e-12))
    reduction=np.maximum(level-threshold,0)*(1-1/ratio)
    # Offline look-ahead smooths the gain envelope; never averages the waveform.
    reduction=maximum_filter1d(reduction,size=max(1,round(attack_ms*FS/1000)))
    reduction=signal.lfilter([1-np.exp(-1/(release_ms*FS/1000))],[1,-np.exp(-1/(release_ms*FS/1000))],reduction)
    return x*10**(-reduction/20)

def deess(x,amount=.5):
    f,t,z=signal.stft(x,FS,nperseg=512,noverlap=384,boundary='zeros')
    high=(f>=2500);total=np.sqrt(np.mean(abs(z)**2,axis=0)+1e-20)
    hf=np.sqrt(np.mean(abs(z[high])**2,axis=0)+1e-20)
    r=hf/total
    target=np.quantile(r,.85)
    scale=np.minimum(1,(target/np.maximum(r,1e-8))**amount)
    z[high]*=scale
    _,y=signal.istft(z,FS,nperseg=512,noverlap=384,boundary=True)
    return y[:len(x)]

def declick(x):
    from scipy.ndimage import median_filter
    median=median_filter(x,size=5,mode='nearest');delta=x-median
    spread=median_filter(abs(delta),size=161,mode='nearest')+1e-7
    mask=(abs(delta)>12*spread)&(abs(delta)>.015)
    # Isolated one/two-sample impulses only; longer speech attacks are retained.
    d=np.diff(np.r_[False,mask,False].astype(np.int8))
    y=x.copy();count=0
    for a,b in zip(np.flatnonzero(d==1),np.flatnonzero(d==-1)):
        if b-a<=2 and a>0 and b<len(x):y[a:b]=np.linspace(y[a-1],y[b],b-a+2)[1:-1];count+=b-a
    return y,int(count)

def loudness(x):
    cmd=[shutil.which('ffmpeg'),'-hide_banner','-nostats','-f','f32le','-ar',str(FS),'-ac','1','-i','pipe:0',
         '-af','loudnorm=I=-23:TP=-1.5:LRA=11:print_format=json','-f','null','-']
    p=subprocess.run(cmd,input=x.astype('<f4').tobytes(),stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,check=True)
    text=p.stderr.decode('utf8',errors='replace')
    measurement=json.loads(text[text.rfind('{'):text.rfind('}')+1])
    return float(measurement['input_i']),float(measurement['input_tp'])

def normalize_audio(x,target=-23):
    li,tp=loudness(x)
    amount=min(target-li,-1.5-tp)
    y=x*gain(amount)
    assert np.isfinite(y).all() and max(abs(y))<1
    return y,{'input_lufs':li,'input_true_peak_dbtp':tp,'gain_db':amount,
              'output_lufs_estimate':li+amount,'output_true_peak_estimate':tp+amount,
              'target_lufs':target,'headroom_limited':amount<target-li-.001}

def normalize_text(text,spoken=True):
    text=unicodedata.normalize('NFKC',text).lower()
    if spoken:
        text=text.replace('1万+','一万多').replace('1万多','一万多').replace('一万+','一万多')
        text=text.replace('2万','两万').replace('二万','两万').replace('1万','一万')
    return ''.join(c for c in text if unicodedata.category(c)[0] in ['L','N'])

def cer(reference,hypothesis,spoken=True):
    a=normalize_text(reference,spoken);b=normalize_text(hypothesis,spoken)
    row=list(range(len(b)+1))
    for i,c in enumerate(a,1):
        nxt=[i]
        for j,d in enumerate(b,1):nxt.append(min(nxt[-1]+1,row[j]+1,row[j-1]+(c!=d)))
        row=nxt
    return {'cer':row[-1]/max(1,len(a)),'errors':row[-1],'reference_characters':len(a),'hypothesis_characters':len(b)}

class Models:
    def __init__(self,p808=False):
        import sherpa_onnx
        import onnxruntime as ort
        model_dir=next(p.parent for p in CACHE.glob('**/model.int8.onnx') if 'sense-voice' in str(p))
        self.asr=sherpa_onnx.OfflineRecognizer.from_sense_voice(model=str(model_dir/'model.int8.onnx'),
                    tokens=str(model_dir/'tokens.txt'),num_threads=2,language='zh',use_itn=True,debug=False)
        opts=ort.SessionOptions();opts.intra_op_num_threads=2;opts.inter_op_num_threads=1
        self.dns=ort.InferenceSession(str(CACHE/'dnsmos_sig_bak_ovr.onnx'),sess_options=opts,providers=['CPUExecutionProvider'])
        self.p808=ort.InferenceSession(str(CACHE/'dnsmos_p808.onnx'),sess_options=opts,providers=['CPUExecutionProvider']) if p808 else None
        self.gtcrn=None

    def transcribe(self,x):
        stream=self.asr.create_stream();stream.accept_waveform(FS,x.astype(np.float32))
        self.asr.decode_stream(stream)
        return stream.result.text

    def mos(self,x,stride=1,official_hops=False):
        length=144160
        while len(x)<length:x=np.r_[x,x]
        outputs=[];p808_outputs=[]
        if official_hops:
            # Match the current Microsoft reference script's int/floor order.
            count=int(np.floor(len(x)/FS)-9.01)+1
            starts=range(0,max(1,count)*FS,FS*stride)
        else:starts=range(0,len(x)-length+1,FS*stride)
        for start in starts:
            p=self.dns.run(None,{'input_1':x[start:start+length].astype(np.float32)[None]})[0][0]
            sig,bak,ovr=[float(v) for v in p]
            outputs.append([np.polyval([-.08397278,1.22083953,.0052439],sig),
                            np.polyval([-.13166888,1.60915514,-.39604546],bak),
                            np.polyval([-.06766283,1.11546468,.04602535],ovr)])
            if self.p808 is not None:
                import librosa
                mel=librosa.feature.melspectrogram(y=x[start:start+length-160],sr=FS,n_fft=321,hop_length=160,n_mels=120)
                mel=(librosa.power_to_db(mel,ref=np.max)+40)/40
                p808_outputs.append(float(self.p808.run(None,{'input_1':mel.T.astype(np.float32)[None]})[0][0][0]))
        mean=np.mean(outputs,axis=0)
        result={'dnsmos_sig':float(mean[0]),'dnsmos_bak':float(mean[1]),'dnsmos_ovrl':float(mean[2]),'dnsmos_windows':len(outputs),'dnsmos_stride_seconds':stride}
        if p808_outputs:result['dnsmos_p808']=float(np.mean(p808_outputs))
        if official_hops:result['dnsmos_hop_policy']='Microsoft reference int(floor(seconds)-9.01)+1'
        return result

    def neural_denoise(self,x):
        import sherpa_onnx
        if self.gtcrn is None:
            config=sherpa_onnx.OfflineSpeechDenoiserConfig(model=sherpa_onnx.OfflineSpeechDenoiserModelConfig(
                gtcrn=sherpa_onnx.OfflineSpeechDenoiserGtcrnModelConfig(model=str(CACHE/'gtcrn_simple.onnx')),
                num_threads=2,provider='cpu',debug=False))
            assert config.validate();self.gtcrn=sherpa_onnx.OfflineSpeechDenoiser(config)
        y=self.gtcrn(x.astype(np.float32),FS)
        result=np.asarray(y.samples,dtype=float)
        if len(result)<len(x):result=np.pad(result,(0,len(x)-len(result)))
        return result[:len(x)]
