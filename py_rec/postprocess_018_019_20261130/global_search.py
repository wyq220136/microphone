"""Exhaustive bounded response-domain search, followed by local ASR/MOS tests.

The exhaustive optimum is for the explicitly documented spectral proxy only;
unevaluated parameter points have no claimed ASR/MOS scores.
"""
import csv
import gzip
import itertools
import json
import time
import numpy as np
from scipy.stats import qmc
from audio_core import *

def build_grid():
    return {
      'hp':[0,50,70,100],
      'peq':[None]+[{'fc':fc,'q':q,'gain':g} for fc,q,g in itertools.product([180,240,300,350,450,550],[.5,1,2],[-6,-3,3,6])],
      'shelf':[None]+[{'fc':fc,'gain':g} for fc,g in itertools.product([1500,2500,3500,4500],[3,6,9,12])],
      'presence':[None]+[{'fc':fc,'gain':g} for fc,g in itertools.product([2000,3000,4000],[3,6])],
      'inverse_cap':[0,3,6,9],
      'lp':[0,4500,6000,7500]}

def main():
    started=time.monotonic();grid=build_grid();keys=list(grid);shape=tuple(map(len,grid.values()))
    total=int(np.prod(shape));assert total==555968,total
    freq=np.geomspace(160,7500,96)
    weights=np.ones(len(freq));weights[freq<300]=.35;weights[(freq>=500)&(freq<=4000)]=1.5
    weights[abs(freq-16000/3)<250]=.05  # do not chase the exact captured MA3 null
    weights/=weights.mean();anchor=(freq>=500)&(freq<=2000)
    archive=HERE/'gt_prior_spectra.csv'
    if not archive.exists():archive=ROOT/'py_rec/res_1126_spectrum_20261127/tables/03_spectra.csv'
    with archive.open(encoding='utf-8-sig') as file: rows=list(csv.DictReader(file))
    target_shapes=[]
    for pair in range(1,8):
        part=[r for r in rows if r['kind']=='gt' and int(r['pair'])==pair]
        f=np.array([float(r['frequency_hz']) for r in part]); assert np.all(np.diff(f)>0)
        v=np.interp(freq,f,np.array([float(r['louder60_psd_dbfs_hz']) for r in part]))
        target_shapes.append(v-v[anchor].mean())
    target_gt=np.median(target_shapes,axis=0)
    desired=[];profiles={}
    for n in [18,19]:
        x,pcm=read(n);gaps=gaps_of(pcm)
        f,p,frames=psd(x,gaps,n=1024,hop=256,louder=True)
        v=np.interp(freq,f,db(p));v-=v[anchor].mean();desired.append(target_gt-v)
        profiles[str(n)]={'duration_s':len(x)/FS,'gaps':len(gaps),'gap_fraction':sum(b-a for a,b in gaps)/len(x),'frames':frames}
    desired=np.array(desired)
    tables=[]
    for key,values in grid.items():
        tables.append(np.array([20*np.log10(np.maximum(response({key:v},freq),1e-15)) for v in values]))
    all_scores=np.full(total,np.inf,dtype=float)
    families={key:{'allowed':{key},'score':float('inf'),'id':None} for key in keys}
    families.update({'peq_shelf':{'allowed':{'peq','shelf'},'score':float('inf'),'id':None},
                     'peq_shelf_inverse':{'allowed':{'peq','shelf','inverse_cap'},'score':float('inf'),'id':None},
                     'full_eq':{'allowed':set(keys),'score':float('inf'),'id':None}})
    dump(HERE/'global_grid.json',{'grid':grid,'shape':shape,'total_unique_configs':total,'frequency_hz':freq.tolist(),
         'weights':weights.tolist(),'desired_compensation_db_by_recording':desired.tolist(),
         'objective':'Mean over two recordings and frequencies of weighted squared error to archived GT geometric-normalized log spectral shape + 0.10 weighted response energy + 0.01 maximum positive gain squared.',
         'constraints':'At the 96 screening frequencies: total boost <=18 dB and cut >=-36 dB. These bounds are only screening bounds; actual response is evaluated at the FFT frequencies for rendering.',
         'screening_only':'Spectral objective is not CER or human hearing. Actual ASR/MOS are evaluated only for exported candidates.', 'profiles':profiles})
    with gzip.open(HERE/'global_grid_scores.csv.gz','wt',encoding='utf8',newline='') as file:
        writer=csv.writer(file);writer.writerow(['grid_id','spectral_proxy_score','feasible'])
        for start in range(0,total,4096):
            ids=np.arange(start,min(start+4096,total))
            indices=np.array(np.unravel_index(ids,shape)).T
            raw=sum(table[indices[:,j]] for j,table in enumerate(tables))
            norm=raw-raw[:,anchor].mean(axis=1,keepdims=True)
            delta=norm[:,None,:]-desired[None,:,:]
            score=np.mean(delta*delta*weights,axis=(1,2))+.10*np.mean(norm*norm*weights,axis=1)+.01*np.maximum(raw.max(axis=1),0)**2
            valid=(raw.max(axis=1)<=18.001)&(raw.min(axis=1)>=-36)
            score[~valid]=np.inf;all_scores[ids]=score
            for name,state in families.items():
                mask=np.ones(len(ids),dtype=bool)
                for j,key in enumerate(keys):
                    if key not in state['allowed']:mask &= indices[:,j]==0
                test=np.where(mask,score,np.inf);local=int(np.argmin(test))
                if test[local]<state['score']:state.update(score=float(test[local]),id=int(ids[local]))
            writer.writerows((int(i),round(float(s),8) if np.isfinite(s) else '',int(ok)) for i,s,ok in zip(ids,score,valid))
            if start%65536==0:print(f'Global grid {start}/{total}',flush=True)
    np.save(HERE/'global_grid_scores.npy',all_scores)
    def config_of(index):
        choices=np.unravel_index(index,shape)
        return {key:grid[key][int(i)] for key,i in zip(keys,choices)}
    selected=[];seen=set()
    def add(index,label):
        c=config_of(int(index));token=json.dumps(c,sort_keys=True)
        if token in seen:return
        seen.add(token);selected.append({'id':'eq_'+hashlib.sha256(token.encode()).hexdigest()[:10],
                                        'label':label,'kind':'eq','eq':c,'grid_id':int(index),
                                        'spectral_proxy_score':float(all_scores[index])})
    for name,state in families.items():
        if state['id'] is not None:add(state['id'],'Best spectral proxy: '+name)
    best=np.argsort(all_scores)[:12000]
    diverse=[]
    for index in best:
        h=20*np.log10(np.maximum(response(config_of(int(index)),freq),1e-15));h-=h[anchor].mean()
        if not diverse or min(np.mean((h-v)**2) for v in diverse)>=1.0:
            add(index,f'Global diverse rank {len(diverse)+1}');diverse.append(h)
            if len(diverse)>=20:break
    # Search coverage across the bounded space, independent of its top-ranked region.
    samples=qmc.Sobol(d=len(shape),scramble=True,seed=112630).random_base2(8)
    threshold=np.quantile(all_scores[np.isfinite(all_scores)],.65)
    count=0
    for point in samples:
        idx=np.minimum((point*np.array(shape)).astype(int),np.array(shape)-1)
        index=int(np.ravel_multi_index(idx,shape))
        if all_scores[index]<=threshold:
            add(index,f'Global coverage {count+1}');count+=1
            if count>=16:break
    for cap in [3,6,9]:
        index=np.ravel_multi_index((0,0,0,0,grid['inverse_cap'].index(cap),0),shape)
        add(index,f'Bounded MA3 inverse {cap} dB')
    dump(HERE/'initial_eq_candidates.json',selected)
    dump(HERE/'global_search_summary.json',{'total_unique_configs':total,'feasible_configs':int(np.isfinite(all_scores).sum()),
         'spectral_proxy_global_minimum':float(all_scores.min()),'spectral_proxy_baseline':float(all_scores[0]),
         'best_grid_id':int(np.argmin(all_scores)),'best_config':config_of(int(np.argmin(all_scores))),
         'family_proxy_winners':{name:{'score':state['score'],'id':state['id'],'eq':config_of(state['id'])} for name,state in families.items()},
         'selected_for_actual_asr_mos':len(selected),'seconds':time.monotonic()-started})
    print(json.dumps({'total':total,'selected':len(selected),'seconds':time.monotonic()-started}),flush=True)

if __name__=='__main__': main()
