"""Fit only a fixed target response; no ASR text or audio used in coefficient design."""
import json
import numpy as np
from scipy import signal,optimize
from causal_dsp import *

def adb(x):return 20*np.log10(np.maximum(abs(x),1e-12))
def main():
    cfg=load_config();target=cfg['target_eq'];rng=np.random.default_rng(20261130)
    out=HERE/'coefficients';out.mkdir(exist_ok=True)
    f=np.unique(np.r_[np.geomspace(50,7800,450),np.linspace(50,7800,450)])
    original=abs(np.sinc(3*f/FS)/np.sinc(f/FS));desired=np.minimum(-adb(original),target['inverse_cap'])
    def residual(p):
        _,h=signal.sosfreqz(inverse_sections(p),worN=f,fs=FS)
        return adb(h)-desired
    bounds=([500,0,500,.25,-12,1000,.25,-12],[7000,15,7000,5,12,7500,5,12])
    runs=[];best=None
    for k in range(12):
        p=[3000,9,2500,1,2,4500,1,-1] if k==0 else [rng.uniform(1700,4300),rng.uniform(7,11),rng.uniform(1700,5000),rng.uniform(.4,2),rng.uniform(-3,3),rng.uniform(3500,6500),rng.uniform(.4,2),rng.uniform(-3,3)]
        fit=optimize.least_squares(residual,p,bounds=bounds,max_nfev=500,xtol=1e-10,ftol=1e-10,gtol=1e-10)
        rms=float(np.sqrt(np.mean(residual(fit.x)**2)));runs.append({'seed':k,'rms_db':rms,'parameters':fit.x.tolist()})
        if best is None or rms<best[0]:best=(rms,fit.x)
    coeff={'iir_sos':np.vstack([exact_sections(target),inverse_sections(best[1])])}
    freqs=np.linspace(0,FS/2,8193);amp=response(target,freqs)
    # Odd linear FIR avoids the compulsory Nyquist zero of an even Type-II FIR.
    coeff['fir_linear513_taps']=signal.firwin2(cfg['fir_linear_taps'],freqs,amp,nfreqs=16385,window=('kaiser',6.5),fs=FS)
    for length in cfg['fir_minimum_taps']:
        # SciPy 1.12 minimum_phase returns sqrt(|H|): design the POWER first.
        proto=signal.firwin2(2*length-1,freqs,amp**2,nfreqs=16385,window=('kaiser',6.5),fs=FS)
        taps=signal.minimum_phase(proto,method='homomorphic',n_fft=131072)
        # Correct only the small overall design offset, not the response shape.
        probe=np.linspace(500,7000,700);_,v=signal.freqz(taps,worN=probe,fs=FS)
        taps*=np.exp(np.mean(np.log(np.maximum(response(target,probe),1e-12)/np.maximum(abs(v),1e-12))))
        coeff[f'fir_min{length}_taps']=taps
    np.savez(out/'filters.npz',**coeff)
    for name,values in coeff.items():np.savetxt(out/f'{name}.csv',values,delimiter=',',header='b0,b1,b2,a0,a1,a2' if name=='iir_sos' else 'tap',comments='')
    metadata={'fit_method':'12-start bounded nonlinear least squares of bounded MA3 inverse magnitude, fixed target only','fit_runs':runs,'selected_inverse_parameters':best[1].tolist(),'filters':{}}
    for name,values in coeff.items():
        if name=='iir_sos':
            _,h=signal.sosfreqz(values,worN=freqs,fs=FS);radii=[float(max(abs(np.roots(row[3:])))) for row in values]
            meta={'sections':len(values),'order':2*len(values),'maximum_pole_radius':max(radii),'pole_radii':radii,'mac_per_sample_estimate':5*len(values),'fixed_buffer_delay_samples':0}
        else:
            _,h=signal.freqz(values,worN=freqs,fs=FS)
            meta={'taps':len(values),'mac_per_sample_estimate':len(values),'fixed_buffer_delay_samples':0,'linear_phase_group_delay_samples':(len(values)-1)//2 if 'linear' in name else None}
        band=(freqs>=120)&(freqs<=7000);err=adb(h)[band]-adb(amp)[band]
        gd=-np.gradient(np.unwrap(np.angle(h)),2*np.pi*freqs/FS)/FS*1000
        meta.update({'magnitude_rms_error_db_120_7000':float(np.sqrt(np.mean(err**2))),'magnitude_max_error_db_120_7000':float(max(abs(err))),'group_delay_ms_p10_p50_p90_300_6000':np.percentile(gd[(freqs>=300)&(freqs<=6000)],[10,50,90]).tolist(),'l1_impulse_gain_bound':float(np.sum(abs(signal.sosfilt(values,np.r_[1.,np.zeros(32767)])))) if name=='iir_sos' else float(np.sum(abs(values)))})
        metadata['filters'][name]=meta
    (out/'design.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf8')
    header=['// 自动生成的因果滤波系数；仅供后续移植，本次未修改 singlemic。','#pragma once','// SOS 列顺序 b0,b1,b2,a0(=1),a1,a2；差分方程使用 -a1*y[n-1]-a2*y[n-2]。']
    for name,v in coeff.items():
        if v.ndim==2:
            header.append(f'static const float {name}[{len(v)}][6] = {{')
            header.extend('  {'+', '.join(f'{a:.10e}f' for a in row)+'},' for row in v);header.append('};')
        else:header.append(f'static const float {name}[{len(v)}] = {{\n'+',\n'.join('  '+f'{a:.10e}f' for a in v)+'\n};')
    (out/'causal_coefficients.h').write_text('\n'.join(header),encoding='utf8')
    print(json.dumps(metadata['filters'],indent=2),flush=True)

if __name__=='__main__':main()
