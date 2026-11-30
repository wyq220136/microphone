"""Regenerate firmware FIRs from cfg.h; requires numpy/scipy, no neural model."""
from pathlib import Path
import re,json,hashlib
import numpy as np
from scipy import signal

ROOT=Path(__file__).resolve().parents[1]
def settings():
    text=(ROOT/'cfg.h').read_text(encoding='utf8')
    names=['CAUSAL_HIGHPASS_HZ','CAUSAL_LOWPASS_HZ','CAUSAL_PEQ_CENTER_HZ','CAUSAL_PEQ_Q','CAUSAL_PEQ_GAIN_DB',
           'CAUSAL_PRESENCE_HZ','CAUSAL_PRESENCE_Q','CAUSAL_PRESENCE_GAIN_DB','CAUSAL_SHELF_HZ','CAUSAL_SHELF_GAIN_DB']
    return {n:float(re.search(r'constexpr float\s+'+n+r'\s*=\s*([-+0-9.eE]+)f?\s*;',text).group(1)) for n in names}

def peak(fc,q,db):
    a=10**(db/40);w=2*np.pi*fc/16000;alpha=np.sin(w)/(2*q)
    v=np.array([1+alpha*a,-2*np.cos(w),1-alpha*a,1+alpha/a,-2*np.cos(w),1-alpha/a]);return v/v[3]

def shelf(fc,db):
    a=10**(db/40);w=2*np.pi*fc/16000;c=np.cos(w);beta=2*np.sqrt(a)*np.sin(w)/np.sqrt(2)
    v=np.array([a*((a+1)+(a-1)*c+beta),-2*a*((a-1)+(a+1)*c),a*((a+1)+(a-1)*c-beta),
                (a+1)-(a-1)*c+beta,2*((a-1)-(a+1)*c),(a+1)-(a-1)*c-beta]);return v/v[3]

def sections(cfg):
    return np.vstack([signal.butter(2,cfg['CAUSAL_HIGHPASS_HZ'],btype='highpass',fs=16000,output='sos'),
        peak(cfg['CAUSAL_PEQ_CENTER_HZ'],cfg['CAUSAL_PEQ_Q'],cfg['CAUSAL_PEQ_GAIN_DB']),
        peak(cfg['CAUSAL_PRESENCE_HZ'],cfg['CAUSAL_PRESENCE_Q'],cfg['CAUSAL_PRESENCE_GAIN_DB']),
        shelf(cfg['CAUSAL_SHELF_HZ'],cfg['CAUSAL_SHELF_GAIN_DB']),
        signal.butter(2,cfg['CAUSAL_LOWPASS_HZ'],fs=16000,output='sos')])

def design(cfg):
    f=np.linspace(0,8000,8193);_,h=signal.sosfreqz(sections(cfg),worN=f,fs=16000);amp=abs(h)
    result={'kLinear513':signal.firwin2(513,f,amp,nfreqs=16385,window=('kaiser',6.5),fs=16000)}
    for length in [257,513]:
        proto=signal.firwin2(2*length-1,f,amp**2,nfreqs=16385,window=('kaiser',6.5),fs=16000)
        taps=signal.minimum_phase(proto,method='homomorphic',n_fft=131072)
        band=(f>=500)&(f<=7000);_,v=signal.freqz(taps,worN=f,fs=16000)
        taps*=np.exp(np.mean(np.log(np.maximum(amp[band],1e-12)/np.maximum(abs(v[band]),1e-12))))
        result[f'kMinimum{length}']=taps
    return result

def main():
    cfg=settings();coeff=design(cfg)
    out=['// 自动生成：python tools/generate_causal_fir.py。当前目标不包含滑均或 MA3 逆补偿。',
         '#ifndef SINGLEMIC_CAUSAL_FIR_COEFFICIENTS_H_','#define SINGLEMIC_CAUSAL_FIR_COEFFICIENTS_H_',
         '#include "cfg.h"','namespace CausalFir {']
    for name,value in cfg.items():
        literal=f'{value:.10g}'
        if '.' not in literal and 'e' not in literal:literal+='.0'
        out.append(f'static_assert(AudioConfig::{name} == {literal}f, "FIR parameters changed: run tools/generate_causal_fir.py");')
    for name,taps in coeff.items():
        out.append(f'static const float {name}[{len(taps)}] = {{')
        out.extend('  '+', '.join(f'{v:.10e}f' for v in taps[a:a+4])+',' for a in range(0,len(taps),4));out.append('};')
    out.extend(['}  // namespace CausalFir','#endif',''])
    (ROOT/'causal_fir_coefficients.h').write_text('\n'.join(out),encoding='utf8')
    summary={};f=np.linspace(120,7000,4096);_,ref=signal.sosfreqz(sections(cfg),worN=f,fs=16000)
    for name,taps in coeff.items():
        _,h=signal.freqz(taps,worN=f,fs=16000);err=20*np.log10(np.maximum(abs(h),1e-12)/np.maximum(abs(ref),1e-12))
        summary[name]={'taps':len(taps),'rms_error_db_120_7000':float(np.sqrt(np.mean(err**2))),'max_error_db_120_7000':float(max(abs(err)))}
    print(json.dumps(summary,indent=2))

if __name__=='__main__':main()
