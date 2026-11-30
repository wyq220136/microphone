"""Stateful causal DSP; no zero-phase filtering, future scans, or gap resets."""
from pathlib import Path
import sys, json
from collections import deque
import numpy as np
from scipy import signal

HERE=Path(__file__).resolve().parent
PREVIOUS=HERE.parent/'postprocess_018_019_20261130'
sys.path.insert(0,str(PREVIOUS))
from audio_core import FS, peq, shelf, response, gain

def load_config():
    return json.loads((HERE/'config.json').read_text(encoding='utf8'))

class LinearFilter:
    """Block output depends only on current/past input, with persistent state."""
    def __init__(self, *, sos=None, taps=None, pre_gain=1., dtype=np.float64):
        self.dtype=dtype; self.sos=None if sos is None else np.array(sos,dtype=dtype)
        self.taps=None if taps is None else np.array(taps,dtype=dtype)
        self.pre_gain=pre_gain
        self.state=np.zeros((len(sos),2),dtype=dtype) if sos is not None else np.zeros(len(taps)-1,dtype=dtype)
    def process(self, block):
        x=np.asarray(block,dtype=self.dtype)*self.dtype(self.pre_gain)
        if self.sos is not None:
            y,self.state=signal.sosfilt(self.sos,x,zi=self.state)
        else:
            y,self.state=signal.lfilter(self.taps,np.array([1],dtype=self.dtype),x,zi=self.state)
        return y

class Declick:
    """Only flagged samples replaced; 4-sample fixed delay, no future access.

    At clock n, detect sample n-2 using x[n-4:n+1], then wait another two
    points to confirm a one/two-point event. Background
    statistics use earlier residuals only. Long runs bypass instead of smoothing.
    """
    delay_samples=4
    def __init__(self, config):
        self.cfg=config;self.history=deque([0.]*5,maxlen=5)
        self.pending=deque();self.last_out=0.;self.background=1e-5;self.count=0
        self.position=-1;self.events=[];self.long_run=False;self.a=np.exp(-1/(FS*config['background_ms']/1000))
    def process(self,block):
        out=[]
        for value in block:
            self.position+=1;self.history.append(float(value))
            h=list(self.history);center=h[2];med=float(np.median(h));res=abs(center-med)
            warm=self.position<round(FS*self.cfg['warmup_ms']/1000)
            flag=(not warm) and res>max(self.cfg['minimum_residual'],self.cfg['threshold_ratio']*self.background)
            # Clip the background update so a defect does not set its own threshold.
            update=res if warm else min(res,max(self.background*3,1e-5))
            self.background=self.a*self.background+(1-self.a)*update
            self.pending.append([center,med,flag,self.position-2])
            if len(self.pending)<3:out.append(0.);continue
            cur=self.pending[0]
            # Confirmation is bounded to the configured two-sample maximum.
            if not cur[2]:self.long_run=False
            elif all(v[2] for v in self.pending):self.long_run=True
            short=cur[2] and not self.long_run
            if short:
                y=cur[1];self.count+=1;self.events.append(cur[3])
            else:y=cur[0]
            out.append(y);self.pending.popleft()
        return np.array(out)

class TransientSuppressor:
    """Causal nonlinear HF gain; unity bypass has exactly identity response."""
    delay_samples=0
    def __init__(self,config):
        self.cfg=config;self.lp=LinearFilter(sos=signal.butter(2,config['split_hz'],fs=FS,output='sos'))
        self.background=gain(config['absolute_floor_dbfs'])/gain(config['threshold_ratio_db'])
        self.base_a=np.exp(-1/(FS*config['baseline_ms']/1000))
        self.attack=np.exp(-1/(FS*config['attack_ms']/1000));self.release=np.exp(-1/(FS*config['release_ms']/1000))
        self.reduction=0.;self.run=0;self.count=0;self.position=-1;self.events=[]
    def process(self,block):
        x=np.asarray(block);low=self.lp.process(x);high=x-low;out=np.empty(len(x))
        for i,v in enumerate(high):
            self.position+=1;p=abs(v)
            threshold=max(gain(self.cfg['absolute_floor_dbfs']), self.background*gain(self.cfg['threshold_ratio_db']))
            flag=p>threshold
            self.run=self.run+1 if flag else 0
            active=flag and self.run<=round(FS*self.cfg['maximum_event_ms']/1000)
            target=min(self.cfg['maximum_reduction_db'],20*np.log10(max(p/threshold,1.))) if active else 0.
            a=self.attack if target>self.reduction else self.release
            self.reduction=a*self.reduction+(1-a)*target
            g=gain(-self.reduction)
            out[i]=low[i]+g*v
            if self.reduction>.5:self.count+=1;self.events.append(self.position)
            self.background=self.base_a*self.background+(1-self.base_a)*min(p,threshold)
        return out

def stream(x,factory,block_size=76):
    processor=factory();out=[]
    for start in range(0,len(x),block_size):out.append(processor.process(x[start:start+block_size]))
    return np.concatenate(out),processor

def exact_sections(config):
    sections=[]
    if config.get('hp'):sections.extend(signal.butter(2,config['hp'],btype='highpass',fs=FS,output='sos'))
    if config.get('peq'):
        p=config['peq'];sections.append(peq(p['fc'],p['q'],p['gain']))
    if config.get('presence'):
        p=config['presence'];sections.append(peq(p['fc'],1.,p['gain']))
    if config.get('shelf'):
        p=config['shelf'];sections.append(shelf(p['fc'],p['gain']))
    if config.get('lp'):sections.extend(signal.butter(2,config['lp'],btype='lowpass',fs=FS,output='sos'))
    return np.array(sections)

def inverse_sections(p):
    return np.array([shelf(p[0],p[1]),peq(p[2],p[3],p[4]),peq(p[5],p[6],p[7])])

def make_processor(name,coeff,config,dtype=np.float64):
    kwargs={'pre_gain':gain(config['runtime_pre_gain_db']),'dtype':dtype}
    if name=='iir':return LinearFilter(sos=coeff['iir_sos'],**kwargs)
    return LinearFilter(taps=coeff[name+'_taps'],**kwargs)
