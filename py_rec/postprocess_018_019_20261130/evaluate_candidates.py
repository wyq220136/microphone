"""Render every selected candidate and measure its actual local ASR / DNSMOS."""
import argparse
import copy
import csv
import json
import itertools
import shutil
import sys
import time
import soundfile as sf
from audio_core import *

def utility(rows):
    values=[r['cer']+.04*(4-r['dnsmos_sig'])+.04*(4-r['dnsmos_ovrl']) for r in rows]
    return float(np.mean(values))

def recipe_id(recipe):
    if recipe['kind']=='eq':return 'eq_'+hashlib.sha256(json.dumps(recipe['eq'],sort_keys=True).encode()).hexdigest()[:10]
    obj={k:v for k,v in recipe.items() if k not in ['id','label','family','grid_id','spectral_proxy_score']}
    return recipe['kind']+'_'+hashlib.sha256(json.dumps(obj,sort_keys=True).encode()).hexdigest()[:10]

def records():
    p=HERE/'evaluations.jsonl'
    if not p.exists():return []
    return [json.loads(s) for s in p.read_text(encoding='utf8').splitlines() if s.strip()]

def groups(rows):
    result={}
    for row in rows:result.setdefault(row['candidate_id'],[]).append(row)
    return {k:v for k,v in result.items() if len({r['recording'] for r in v})==2}

def wpe_audio(x,gaps,taps,delay,wet):
    from nara_wpe.wpe import wpe_v7
    y=x.copy();processed=0;fallback=0
    for a,b in regions(len(x),gaps):
        if b-a<(taps+delay+3)*128+512:continue
        _,_,z=signal.stft(x[a:b],FS,nperseg=512,noverlap=384,boundary='zeros')
        try:
            result=wpe_v7(z[:,None,:],taps=taps,delay=delay,iterations=2,statistics_mode='full')[:,0,:]
            _,v=signal.istft(result,FS,nperseg=512,noverlap=384,boundary=True)
            if np.isfinite(v).all():y[a:b]=(1-wet)*x[a:b]+wet*v[:b-a];processed+=1
            else:fallback+=1
        except np.linalg.LinAlgError:fallback+=1
    return y,{'wpe_processed_regions':processed,'wpe_fallback_regions':fallback}

class Runner:
    def __init__(self):
        self.models=Models();self.data={};self.neural_cache={};self.eq_cache={}
        self.done={(r['candidate_id'],r['recording']):r for r in records()}
        for n in [18,19]:
            x,pcm=read(n)
            self.data[n]={'x':x,'gaps':gaps_of(pcm),'reference':(HERE/f'reference_{n:03d}.txt').read_text(encoding='utf8')}
        (HERE/'audio').mkdir(exist_ok=True)

    def render(self,recipe,n):
        source=self.data[n];x=source['x'];gaps=source['gaps'];eq=recipe.get('eq',{})
        key=(n,json.dumps(eq,sort_keys=True))
        if key not in self.eq_cache:
            if len(self.eq_cache)>8:self.eq_cache.clear()
            self.eq_cache[key]=fft_eq(x,gaps,eq)
        y=self.eq_cache[key].copy();kind=recipe['kind'];extra={}
        if kind=='wiener':y=stft_denoise(y,recipe['strength'],recipe['floor_db'])
        elif kind=='gtcrn':
            if key not in self.neural_cache:self.neural_cache[key]=self.models.neural_denoise(y)
            y=(1-recipe['wet'])*y+recipe['wet']*self.neural_cache[key]
        elif kind=='compress':y=compress(y,recipe['ratio'],recipe['threshold'],recipe.get('attack_ms',10),recipe.get('release_ms',120))
        elif kind=='deess':y=deess(y,recipe['amount'])
        elif kind=='declick':y,extra['replaced_impulse_samples']=declick(y)
        elif kind=='wpe':y,extra=wpe_audio(y,gaps,recipe['taps'],recipe['delay'],recipe['wet'])
        elif kind=='chain':
            for step in recipe['steps']:
                operation=step['kind']
                if operation=='wpe':y,extra_wpe=wpe_audio(y,gaps,step['taps'],step['delay'],step['wet']);extra.update(extra_wpe)
                elif operation=='gtcrn':y=(1-step['wet'])*y+step['wet']*self.models.neural_denoise(y)
                elif operation=='wiener':y=stft_denoise(y,step['strength'],step['floor_db'])
                elif operation=='compress':y=compress(y,step['ratio'],step['threshold'])
                elif operation=='fade':y=gap_fades(y,gaps,step['fade_ms'])
                else:raise ValueError(operation)
                for a,b in gaps:y[a:b]=0
        # Restore all genuinely missing regions unless the explicitly labeled
        # experiment intentionally conceals or removes them.
        for a,b in gaps:y[a:b]=0
        if recipe.get('fade_ms'):y=gap_fades(y,gaps,recipe['fade_ms'])
        if kind=='plc':y=plc_short(y,gaps,recipe['max_ms'])
        elif kind=='compact':y=compact_gaps(y,gaps,recipe['crossfade_ms'])
        return y,extra

    def evaluate(self,recipe):
        recipe=dict(recipe);recipe.setdefault('id',recipe_id(recipe));pair=[]
        for n in [18,19]:
            cache_key=(recipe['id'],n)
            if cache_key in self.done:pair.append(self.done[cache_key]);continue
            y,extra=self.render(recipe,n)
            if recipe['kind']=='source':
                li,tp=loudness(y);norm={'input_lufs':li,'input_true_peak_dbtp':tp,'gain_db':0.,'output_lufs_estimate':li,'output_true_peak_estimate':tp,'target_lufs':None,'headroom_limited':False}
            else:y,norm=normalize_audio(y,target=-23)
            folder=HERE/'audio'/f'{n:03d}';folder.mkdir(exist_ok=True)
            path=folder/(recipe['id']+'.wav')
            if recipe['kind']=='source':shutil.copy2(ROOT/f'py_rec/spp_capture_{n:03d}.wav',path)
            else:sf.write(path,y,FS,subtype='PCM_24')
            y,sr=sf.read(path,dtype='float64');assert sr==FS and np.isfinite(y).all()
            started=time.monotonic();text=self.models.transcribe(y)
            score=cer(self.data[n]['reference'],text)
            mos=self.models.mos(y,stride=3)
            row={'candidate_id':recipe['id'],'recording':n,'label':recipe['label'],'family':recipe.get('family',recipe['kind']),
                 'recipe':recipe,'audio_path':path.relative_to(HERE).as_posix(),'sha256':sha(path),
                 'samples':len(y),'duration_s':len(y)/FS,'duration_change_s':(len(y)-len(self.data[n]['x']))/FS,
                 'normalization':norm,'text':text,**score,
                 'cer_strict':cer(self.data[n]['reference'],text,False)['cer'],**mos,**extra,
                 'peak_dbfs':float(db(max(abs(y))**2)),'eval_seconds':time.monotonic()-started}
            with (HERE/'evaluations.jsonl').open('a',encoding='utf8') as file:file.write(json.dumps(row,ensure_ascii=False)+'\n')
            self.done[cache_key]=row;pair.append(row)
        return pair

    def batch(self,recipes,stage):
        dump(HERE/(stage+'_recipes.json'),recipes)
        for i,recipe in enumerate(recipes,1):
            result=self.evaluate(recipe)
            print(json.dumps({'stage':stage,'candidate':i,'total':len(recipes),'id':result[0]['candidate_id'],
                 'cer18':round(result[0]['cer'],4),'cer19':round(result[1]['cer'],4),
                 'mos18':round(result[0]['dnsmos_ovrl'],3),'mos19':round(result[1]['dnsmos_ovrl'],3),
                 'utility':round(utility(result),4)}),flush=True)

def initial_recipes():
    result=[{'id':'00_original_exact','kind':'source','label':'Original exact PCM32','family':'control'},
            {'id':'01_loudness_control','kind':'gain','label':'Only loudness matching','family':'control'}]
    result+=json.loads((HERE/'initial_eq_candidates.json').read_text(encoding='utf8'))
    return result

def extras_recipes():
    by=groups(records());eq_groups=[v for v in by.values() if v[0]['recipe']['kind']=='eq']
    best=min(eq_groups,key=utility)[0]['recipe']['eq']
    dump(HERE/'best_initial_joint_eq.json',best)
    result=[]
    def add(kind,label,eq=None,**kw):
        recipe={'kind':kind,'label':label,'eq':eq or {},**kw};recipe['id']=recipe_id(recipe)
        if recipe['id'] not in {r['id'] for r in result}:result.append(recipe)
    for eq,label in [({},'Original'),(best,'Joint EQ')]:
        for ms in [2,4,8]:add('fade',f'{label} + gap-edge fade {ms} ms',eq,fade_ms=ms)
        for strength,floor in itertools.product([.5,1.5],[-6,-12]):add('wiener',f'{label} + Wiener {strength}/{floor}',eq,strength=strength,floor_db=floor)
        for wet in [.25,.5,.75,1.]:add('gtcrn',f'{label} + GTCRN wet {wet}',eq,wet=wet)
        add('declick',f'{label} + isolated impulse removal',eq)
        for fade in [0,4]:add('compact',f'ASR-only {label} gap compaction {fade} ms',eq,crossfade_ms=fade)
    for ratio,threshold in itertools.product([1.5,2.,3.],[-30,-24]):
        add('compress',f'Joint EQ + compression {ratio}/{threshold}',best,ratio=ratio,threshold=threshold)
    for amount in [.25,.5,.75]:add('deess',f'Joint EQ + HF dynamics {amount}',best,amount=amount)
    for limit in [40,80,120]:add('plc',f'Synthetic short-gap pitch concealment <= {limit} ms',{},max_ms=limit,fade_ms=2)
    for taps,delay,wet in [(3,2,.5),(5,3,.5),(5,3,1.),(8,3,.5)]:
        add('wpe',f'Joint EQ + WPE {taps}/{delay}/{wet}',best,taps=taps,delay=delay,wet=wet)
    # Isolated hum-notch controls: retained even if they fail to improve scores.
    return result

def refinement_recipes():
    by=groups(records());eq_groups=[v for v in by.values() if v[0]['recipe']['kind']=='eq']
    winners=[]
    orders=[sorted(eq_groups,key=utility),sorted(eq_groups,key=lambda v:np.mean([r['cer'] for r in v])),
            sorted(eq_groups,key=lambda v:v[0]['cer']),sorted(eq_groups,key=lambda v:v[1]['cer'])]
    for order in orders:
        for pair in order[:2]:
            eq=pair[0]['recipe']['eq']
            if eq not in winners:winners.append(eq)
    result=[];seen=set(by)
    for base in winners[:4]:
        mutations=[]
        for key in ['shelf','peq','presence']:
            if base.get(key):
                for delta in [-3,3]:
                    c=copy.deepcopy(base);c[key]['gain']=float(np.clip(c[key]['gain']+delta,-6 if key=='peq' else 0,12))
                    if c[key]['gain']==0:c[key]=None
                    mutations.append(c)
        for cap in [0,3,6,9,12]:c=copy.deepcopy(base);c['inverse_cap']=cap;mutations.append(c)
        if base.get('peq'):
            for delta in [-60,60]:c=copy.deepcopy(base);c['peq']['fc']=float(np.clip(c['peq']['fc']+delta,150,600));mutations.append(c)
        for c in mutations:
            recipe={'kind':'eq','label':'Actual CER/MOS refinement','family':'eq_refinement','eq':c}
            recipe['id']=recipe_id(recipe)
            if recipe['id'] not in seen:seen.add(recipe['id']);result.append(recipe)
    return result[:32]

def combination_recipes():
    """Exhaustive 2^4 on/off interactions around the measured joint EQ.

    Four single-stage effects and identity already exist; export all 11
    multi-stage combinations. Their internal parameters are frozen category
    winners, not an exhaustive joint search of all nonlinear parameters.
    """
    by=groups(records());base=json.loads((HERE/'best_initial_joint_eq.json').read_text(encoding='utf8'))
    choices=[]
    for kinds in [['wpe'],['wiener','gtcrn'],['compress']]:
        eligible=[p for p in by.values() if p[0]['recipe']['kind'] in kinds and p[0]['recipe'].get('eq')==base]
        recipe=copy.deepcopy(min(eligible,key=utility)[0]['recipe'])
        choices.append({k:v for k,v in recipe.items() if k not in ['id','label','family','eq']})
    choices.append({'kind':'fade','fade_ms':2})
    result=[]
    for active in itertools.product([False,True],repeat=4):
        if sum(active)<2:continue
        steps=[copy.deepcopy(c) for c,on in zip(choices,active) if on]
        recipe={'kind':'chain','label':'Finite interaction grid: '+','.join(s['kind'] for s in steps),
                'eq':base,'steps':steps,'family':'interaction_grid'}
        recipe['id']=recipe_id(recipe);result.append(recipe)
    # Test the user's earlier preference to protect the low-frequency main
    # lobe explicitly. These alter one PEQ decision around the calibrated EQ.
    conservative_peqs=[None,{'fc':350,'q':1.75,'gain':3},
        {'fc':350,'q':2,'gain':-3},{'fc':450,'q':2,'gain':-3},{'fc':550,'q':2,'gain':-3}]
    for peq_config in conservative_peqs:
        config=copy.deepcopy(base);config['peq']=peq_config
        recipe={'kind':'eq','label':'Voice-body control: protect low main lobe','family':'voice_body_control','eq':config}
        recipe['id']=recipe_id(recipe)
        if recipe['id'] not in by:result.append(recipe)
    gentle=copy.deepcopy(base);gentle.update(hp=0,peq=None,inverse_cap=6,
        shelf={'fc':4500,'gain':6},presence={'fc':2000,'gain':3})
    recipe={'kind':'eq','label':'Conservative HF compensation, no extra low PEQ','family':'voice_body_control','eq':gentle}
    recipe['id']=recipe_id(recipe)
    if recipe['id'] not in by:result.append(recipe)
    dump(HERE/'interaction_grid.json',{'base_eq':base,'frozen_stage_parameters':choices,'on_off_configs':16,'existing_identity_and_single_stage':5,'new_multistage_configs':11,'voice_body_controls':len(result)-11,'order':'EQ -> WPE -> noise reduction -> compressor -> edge fades'})
    return result

def summarize():
    rows=records();by=groups(rows);ranking=[]
    for cid,pair in by.items():
        pair=sorted(pair,key=lambda r:r['recording'])
        ranking.append({'candidate_id':cid,'label':pair[0]['label'],'kind':pair[0]['recipe']['kind'],
                        'utility':utility(pair),'mean_cer':float(np.mean([r['cer'] for r in pair])),
                        'cer18':pair[0]['cer'],'cer19':pair[1]['cer'],
                        'mean_sig':float(np.mean([r['dnsmos_sig'] for r in pair])),
                        'mean_ovrl':float(np.mean([r['dnsmos_ovrl'] for r in pair]))})
    ranking.sort(key=lambda r:r['utility']);dump(HERE/'ranking_screening.json',ranking)
    with (HERE/'ranking_screening.csv').open('w',encoding='utf-8-sig',newline='') as file:
        writer=csv.DictWriter(file,fieldnames=list(ranking[0]));writer.writeheader();writer.writerows(ranking)
    print(json.dumps({'completed_candidates':len(by),'top':ranking[:6]},indent=2),flush=True)

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8')
    parser=argparse.ArgumentParser();parser.add_argument('stage',choices=['initial','extras','refine','combinations','replay','summary'])
    args=parser.parse_args()
    if args.stage!='summary':
        runner=Runner()
        frozen=HERE/(args.stage+'_recipes.json')
        recipes=json.loads(frozen.read_text(encoding='utf8')) if frozen.exists() else (json.loads((HERE/'all_parameters.json').read_text(encoding='utf8')) if args.stage=='replay' else {'initial':initial_recipes,'extras':extras_recipes,'refine':refinement_recipes,'combinations':combination_recipes}[args.stage]())
        runner.batch(recipes,args.stage)
    summarize()
