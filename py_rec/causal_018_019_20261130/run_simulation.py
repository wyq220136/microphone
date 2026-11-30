"""Render stateful streaming DSP, test causality, and score the exported PCM."""
import sys,json,time,csv,hashlib,shutil,argparse
import numpy as np
import soundfile as sf
from scipy import signal
from causal_dsp import *
from audio_core import read,gaps_of,sha,dump,normalize_audio,Models,cer

ROOT=HERE.parents[1]
NAMES=['input','offline_reference','iir','fir_linear513','fir_min257','fir_min513','declick_only','transient_only','iir_declick','iir_transient']

def protected():
    paths=list((ROOT/'singlemic').glob('*'))+[ROOT/f'py_rec/spp_capture_{n:03d}.wav' for n in [18,19]]
    paths+=[ROOT/'py_rec/explain/raw/3_raw.wav']
    return {str(p.relative_to(ROOT)):sha(p) for p in paths if p.is_file()}

def common_listening_loudness(rows):
    """One achievable LUFS target per recording; runtime files are untouched."""
    for n in [18,19]:
        group=[r for r in rows if r['recording']==n]
        common=float(np.floor(min(-23.,min(r['listening_normalization']['output_lufs_estimate'] for r in group))))
        for r in group:
            if abs(r['listening_normalization']['output_lufs_estimate']-common)>.02:
                x,sr=sf.read(HERE/r['fixed_path']);assert sr==FS
                y,norm=normalize_audio(x,target=common);sf.write(HERE/r['matched_path'],y,FS,subtype='PCM_24')
                r['listening_normalization']=norm;r['matched_sha256']=sha(HERE/r['matched_path'])
            r['common_listening_lufs_target']=common
    dump(HERE/'render_manifest.json',rows)

def validate(coeff,cfg):
    rng=np.random.default_rng(303);x=rng.normal(0,.03,5000);checks=[]
    factories={name:(lambda name=name:make_processor(name,coeff,cfg)) for name in ['iir','fir_linear513','fir_min257','fir_min513']}
    factories.update(declick=lambda:Declick(cfg['declick']),transient=lambda:TransientSuppressor(cfg['transient']))
    for name,factory in factories.items():
        y,_=stream(x,factory,76)
        for size in [1,37,256,1024]:
            alt,_=stream(x,factory,size);err=float(max(abs(y-alt)));assert err<1e-10,(name,size,err)
            checks.append({'method':name,'check':'block_invariance','block':size,'max_abs_error':err})
        for cut in [101,999,2501]:
            a,_=stream(x[:cut],factory,76);changed=x.copy();changed[cut:]=rng.normal(size=len(x)-cut)
            b,_=stream(changed,factory,76);err=float(max(abs(a-b[:cut])));assert err<1e-10
            checks.append({'method':name,'check':'future_change_invariance','prefix':cut,'max_abs_error':err})
    for name in ['iir','fir_linear513','fir_min257','fir_min513']:
        a,_=stream(x,lambda:make_processor(name,coeff,cfg),76)
        b,_=stream(x,lambda:make_processor(name,coeff,cfg,np.float32),76)
        rel=float(np.linalg.norm(a-b)/np.linalg.norm(a));assert rel<3e-4,(name,rel)
        checks.append({'method':name,'check':'float32_relative_rms_error','value':rel})
    # Validate selective bypass, and a controlled inserted defect. This is a
    # mechanism test, never substituted for measured real-recording quality.
    sine=.04*np.sin(2*np.pi*3400*np.arange(8000)/FS)
    quietcfg=dict(cfg['transient'],absolute_floor_dbfs=0)
    by,_=stream(sine,lambda:TransientSuppressor(quietcfg));assert max(abs(by-sine))<1e-12
    impulse=np.zeros(3000);impulse[1500]=.4
    clean,d=stream(impulse,lambda:Declick(cfg['declick']));assert d.count==1 and abs(clean[1504])<1e-12
    checks.append({'check':'injected_single_impulse','count':d.count,'delay_samples':d.delay_samples})
    clean_sine,d=stream(sine,lambda:Declick(cfg['declick']));rms=float(np.sqrt(np.mean((clean_sine[100:]-sine[96:-4])**2)))
    checks.append({'check':'unmodified_3400hz_sine_declick','rms_error_after_delay_alignment':rms,'flagged_samples':d.count})
    assert d.count==0 and rms<1e-12
    return checks

def render():
    cfg=load_config();assert cfg['declick']['maximum_width_samples']==2
    coeff=dict(np.load(HERE/'coefficients/filters.npz'));before=protected();dump(HERE/'protected_sources.json',before)
    checks=validate(coeff,cfg);rows=[]
    for n in [18,19]:
        x,pcm=read(n);gaps=gaps_of(pcm);tail=1024;extended=np.r_[x,np.zeros(tail)]
        start=time.monotonic()
        d,dp=stream(extended,lambda:Declick(cfg['declick']),cfg['block_size'])
        t,tp=stream(extended,lambda:TransientSuppressor(cfg['transient']),cfg['block_size'])
        # Never inspect/erase missing ranges in the processing path. Their
        # locations are used exclusively for diagnostics and spectral masks.
        base_gain=gain(cfg['runtime_pre_gain_db'])
        for name in NAMES:
            if name=='offline_reference':
                v,sr=sf.read(PREVIOUS/f'recommended/{n:03d}_balanced.wav');assert sr==FS
                y=np.r_[v,np.zeros(tail)];causal=False;delay=0
            elif name=='input':y=extended*base_gain;causal=True;delay=0
            elif name=='declick_only':y=d*base_gain;causal=True;delay=4
            elif name=='transient_only':y=t*base_gain;causal=True;delay=0
            else:
                source=d if name=='iir_declick' else t if name=='iir_transient' else extended
                method='iir' if name.startswith('iir') else name
                y,_=stream(source,lambda:make_processor(method,coeff,cfg),cfg['block_size']);causal=True
                delay=4 if name=='iir_declick' else 256 if name=='fir_linear513' else 0
            assert np.isfinite(y).all() and max(abs(y))<1
            folder=HERE/'audio'/f'{n:03d}';folder.mkdir(parents=True,exist_ok=True)
            fixed=folder/f'{name}_fixed.wav';matched=folder/f'{name}_matched.wav'
            sf.write(fixed,y,FS,subtype='PCM_24')
            z,norm=normalize_audio(y);sf.write(matched,z,FS,subtype='PCM_24')
            rows.append({'recording':n,'method':name,'causal_processing':causal,'algorithmic_delay_samples':delay,
                'source_samples':len(x),'tail_flush_samples':tail,'length_samples':len(y),'source_gaps':gaps,
                'fixed_path':str(fixed.relative_to(HERE)).replace('\\','/'),'matched_path':str(matched.relative_to(HERE)).replace('\\','/'),
                'fixed_sha256':sha(fixed),'matched_sha256':sha(matched),'fixed_peak':float(max(abs(y))),
                'listening_normalization':norm,'loudness_normalization_is_offline':True,
                'declick_changed_samples':dp.count if name in ['declick_only','iir_declick'] else 0,
                'transient_attenuated_samples':tp.count if name in ['transient_only','iir_transient'] else 0})
            print('rendered',n,name,flush=True)
        dump(HERE/f'events_{n:03d}.json',{'declick_input_indices':dp.events,'transient_input_indices':tp.events,'declick_delay':4,'no_ground_truth_event_labels':True})
        print('recording render seconds',n,time.monotonic()-start,flush=True)
    # Additional historical clip for inspecting the original start/end transients.
    path=ROOT/'py_rec/explain/raw/3_raw.wav';v,sr=sf.read(path);assert sr==FS
    ex=HERE/'transient_demo_pair3';ex.mkdir(exist_ok=True);extended=np.r_[v,np.zeros(64)]
    demo={'input':extended};demo['selective_declick'],dp=stream(extended,lambda:Declick(cfg['declick']))
    demo['selective_hf_transient'],tp=stream(extended,lambda:TransientSuppressor(cfg['transient']))
    # Use ONE common constant attenuation for the demo (not separate LUFS makeup).
    atten=min(1.,.85/max(float(max(abs(a))) for a in demo.values()))
    for name,a in demo.items():sf.write(ex/(name+'.wav'),a*atten,FS,subtype='PCM_24')
    dump(ex/'events.json',{'declick_indices':dp.events,'transient_indices':tp.events,'common_gain':atten,'source_samples':len(v)})
    after=protected();assert before==after
    common_listening_loudness(rows);dump(HERE/'validation.json',{'status':'PASS','checks':checks,'protected_sources_unchanged':before==after})

def evaluate():
    from final_validate import Paraformer
    models=Models();secondary=Paraformer();rows=json.loads((HERE/'render_manifest.json').read_text(encoding='utf8'))
    path=HERE/'evaluation.jsonl';done={}
    if path.exists():
        for line in path.read_text(encoding='utf8').splitlines():
            a=json.loads(line);done[(a['recording'],a['method'])]=a
    for r in rows:
        key=(r['recording'],r['method'])
        if key in done and done[key]['matched_sha256']==r['matched_sha256']:continue
        ref=(PREVIOUS/f"reference_{r['recording']:03d}.txt").read_text(encoding='utf8')
        a,sr=sf.read(HERE/r['matched_path']);b,br=sf.read(HERE/r['fixed_path']);assert sr==br==FS
        start=time.monotonic();text=models.transcribe(a);fixed_text=models.transcribe(b);other=secondary.transcribe(a)
        row={**r,'sensevoice_text':text,'sensevoice':cer(ref,text),'sensevoice_fixed_text':fixed_text,'sensevoice_fixed':cer(ref,fixed_text),
            'paraformer_text':other,'paraformer':cer(ref,other),'mos_matched':models.mos(a,stride=1,official_hops=True)}
        row['evaluation_seconds']=time.monotonic()-start
        with path.open('a',encoding='utf8') as file:file.write(json.dumps(row,ensure_ascii=False)+'\n')
        print('evaluated',key,'CER matched/fixed/paraformer',row['sensevoice']['cer'],row['sensevoice_fixed']['cer'],row['paraformer']['cer'],'MOS',row['mos_matched']['dnsmos_ovrl'],flush=True)
    latest={}
    for line in path.read_text(encoding='utf8').splitlines():
        r=json.loads(line);latest[(r['recording'],r['method'])]=r
    rows=list(latest.values())
    with (HERE/'scores.csv').open('w',encoding='utf-8-sig',newline='') as file:
        writer=csv.DictWriter(file,fieldnames=['recording','method','causal_processing','sensevoice_cer_matched','sensevoice_cer_fixed','paraformer_cer_matched','dnsmos_ovrl_matched','declick_changed_samples','transient_attenuated_samples','matched_path','fixed_path'])
        writer.writeheader()
        for r in rows:writer.writerow({k:r[k] for k in ['recording','method','causal_processing','declick_changed_samples','transient_attenuated_samples','matched_path','fixed_path']}|{'sensevoice_cer_matched':r['sensevoice']['cer'],'sensevoice_cer_fixed':r['sensevoice_fixed']['cer'],'paraformer_cer_matched':r['paraformer']['cer'],'dnsmos_ovrl_matched':r['mos_matched']['dnsmos_ovrl']})

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('stage',choices=['render','evaluate']);args=parser.parse_args()
    render() if args.stage=='render' else evaluate()
