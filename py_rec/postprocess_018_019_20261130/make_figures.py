"""Paired source-window spectra and evidence figures, Python/matplotlib only."""
import argparse
import csv
import textwrap
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib as mpl
from audio_core import *
from evaluate_candidates import records,groups,utility

mpl.rcParams.update({'font.family':'sans-serif','font.sans-serif':['Arial','DejaVu Sans'],
    'font.size':8,'axes.titlesize':9,'axes.labelsize':8,'xtick.labelsize':8,'ytick.labelsize':8,
    'legend.fontsize':8,'legend.frameon':False,'pdf.fonttype':42,'svg.fonttype':'none',
    'axes.spines.top':False,'axes.spines.right':False,'axes.linewidth':.7,'lines.linewidth':1.15})
BLUE='#287B9B';GRAY='#777777';ORANGE='#B36A2E';PURPLE='#8064A2'
FIG=HERE/'figures';SPEC=HERE/'spectra';FIG.mkdir(exist_ok=True);SPEC.mkdir(exist_ok=True)
WIDTH=183/25.4

def save(fig,name,vector=False):
    fig.savefig(FIG/(name+'.png'),dpi=300)
    if vector:
        fig.savefig(FIG/(name+'.pdf'))
        fig.savefig(FIG/(name+'.svg'))
    plt.close(fig)

def frames(x,n=1024,hop=256):
    frame=np.lib.stride_tricks.sliding_window_view(x,n)[::hop].copy()
    frame-=frame.mean(axis=1,keepdims=True)
    win=signal.windows.hann(n,sym=False)
    p=abs(np.fft.rfft(frame*win,axis=1))**2/(FS*np.sum(win**2))
    p[:,1:-1]*=2
    return np.fft.rfftfreq(n,1/FS),p

def mask_for(x,gaps):
    f,p=frames(x);starts=np.arange(0,len(x)-1024+1,256)
    valid=np.ones(len(starts),dtype=bool)
    for a,b in gaps:valid&=~((starts<b)&(starts+1024>a))
    e=p[:,(f>=100)&(f<7000)].sum(axis=1)
    valid&=e>1e-18
    valid&=e>=np.quantile(e[valid],.4)
    return valid

def shape(p,f):
    v=db(p);return v-v[(f>=500)&(f<=2000)].mean()

def gt_shape(f):
    archive=HERE/'gt_prior_spectra.csv'
    if not archive.exists():archive=ROOT/'py_rec/res_1126_spectrum_20261127/tables/03_spectra.csv'
    with archive.open(encoding='utf-8-sig') as file:rows=list(csv.DictReader(file))
    out=[]
    for n in range(1,8):
        part=[r for r in rows if r['kind']=='gt' and int(r['pair'])==n]
        xp=np.array([float(r['frequency_hz']) for r in part]);assert np.all(np.diff(xp)>0)
        v=np.interp(f,xp,[float(r['louder60_psd_dbfs_hz']) for r in part])
        out.append(v-v[(f>=500)&(f<=2000)].mean())
    return np.median(out,axis=0)

def source_cache():
    result={}
    for n in [18,19]:
        x,pcm=read(n);gaps=gaps_of(pcm);mask=mask_for(x,gaps);f,p=frames(x)
        result[n]={'x':x,'gaps':gaps,'mask':mask,'f':f,'psd':p[mask].mean(axis=0)}
    return result

def diagnostics(data):
    fig,axs=plt.subplots(2,2,figsize=(WIDTH,145/25.4),layout='constrained')
    info={}
    for row,n in enumerate([18,19]):
        source=data[n];x=source['x'];f=source['f'];gaps=source['gaps']
        ax=axs[row,0]
        bins=np.arange(0,len(x),160)
        peak=np.maximum.reduceat(abs(x),bins)
        ax.fill_between(bins/FS,-peak,peak,color=BLUE,lw=0)
        for a,b in gaps:ax.axvspan(a/FS,b/FS,color=ORANGE,alpha=.4,lw=0)
        fraction=sum(b-a for a,b in gaps)/len(x)
        info[n]={'samples':len(x),'duration_s':len(x)/FS,'zero_runs':gaps,'missing_samples':sum(b-a for a,b in gaps),
                 'missing_seconds':sum(b-a for a,b in gaps)/FS,'missing_fraction':fraction,'selected_spectral_frames':int(source['mask'].sum())}
        ax.set(xlim=(0,len(x)/FS),xlabel='Time (s)',ylabel='Amplitude',title=f'{n:03d}: {100*fraction:.2f}% exact-zero gaps')
        ax.text(0,1.04,'ac'[row],transform=ax.transAxes,fontweight='bold')
        ax=axs[row,1]
        ax.plot(f,shape(source['psd'],f),color=BLUE,label='Current recording')
        ax.plot(f,gt_shape(f),color=GRAY,ls='--',label='Older GT spectral prior')
        ax.axvline(FS/3,color=ORANGE,ls=':',lw=1)
        ax.set(xscale='log',xlim=(70,8000),ylim=(-70,50),xlabel='Frequency (Hz)',ylabel='Anchored PSD (dB)',title=f'{n:03d}: gap-free source windows')
        ax.set_xticks([100,300,1000,3000,8000],['100','300','1k','3k','8k'])
        ax.text(0,1.04,'bd'[row],transform=ax.transAxes,fontweight='bold')
        ax.legend(loc='lower left')
    save(fig,'00_source_diagnostics',True)
    dump(HERE/'source_diagnostics.json',info)

def per_candidate(data,force=False):
    by=groups(records());manifest=[]
    for i,(cid,pair) in enumerate(by.items(),1):
        path=FIG/('candidate_'+cid+'.png')
        if path.exists() and not force:continue
        pair=sorted(pair,key=lambda r:r['recording'])
        fig,axs=plt.subplots(2,1,figsize=(WIDTH,132/25.4),layout='constrained',sharex=True)
        fig.suptitle(cid+' | '+pair[0]['recipe']['kind'],fontsize=9)
        spectrum_rows=[]
        for ax,r in zip(axs,pair):
            n=r['recording'];src=data[n];x,sr=__import__('soundfile').read(HERE/r['audio_path']);assert sr==FS
            f,p=frames(x)
            if len(x)==len(src['x']):mask=src['mask'];policy='Fixed original windows'
            else:mask=mask_for(x,gaps_of(x));policy='Compacted timeline: new windows'
            p=p[mask].mean(axis=0);raw=shape(src['psd'],f);out=shape(p,f);gt=gt_shape(f)
            ax.plot(f/1000,raw,color=GRAY,lw=1,label='Current input')
            ax.plot(f/1000,out,color=BLUE,label='Processed')
            ax.plot(f/1000,gt,color=ORANGE,lw=.9,ls='--',label='Older GT prior')
            ax.axvline(FS/3000,color=PURPLE,ls=':',lw=.8)
            ax.set(xlim=(0,8),ylim=(-70,55),ylabel='Anchored PSD (dB)',title=f'{n:03d} | CER {100*r["cer"]:.1f}% | Screening DNSMOS {r["dnsmos_ovrl"]:.2f}')
            ax.text(.99,.97,policy,transform=ax.transAxes,ha='right',va='top',fontsize=8)
            for j in range(len(f)):
                spectrum_rows.append([n,f[j],db(src['psd'][j]),db(p[j]),raw[j],out[j],gt[j],int(mask.sum()),policy])
        axs[0].legend(loc='lower left',ncol=3);axs[-1].set_xlabel('Frequency (kHz)')
        save(fig,'candidate_'+cid)
        with (SPEC/(cid+'.csv')).open('w',encoding='utf-8-sig',newline='') as file:
            w=csv.writer(file);w.writerow(['recording','frequency_hz','input_psd_dbfs_hz','output_psd_dbfs_hz','input_shape_db','output_shape_db','older_gt_prior_shape_db','selected_frames','window_policy']);w.writerows(spectrum_rows)
        if i%10==0:print(f'Candidate spectra {i}/{len(by)}',flush=True)
    for cid,pair in by.items():manifest.append({'id':cid,'figure':f'figures/candidate_{cid}.png','data':f'spectra/{cid}.csv'})
    dump(HERE/'spectra_manifest.json',manifest)

def summary(data):
    by=groups(records())
    if not by:return
    fig,axs=plt.subplots(1,2,figsize=(WIDTH,93/25.4),layout='constrained')
    for ax,n in zip(axs,[18,19]):
        pts=[r for pair in by.values() for r in pair if r['recording']==n]
        for kind,color,marker in [('eq',BLUE,'o'),('other',PURPLE,'s'),('compact',ORANGE,'^')]:
            use=[r for r in pts if (r['recipe']['kind']==kind if kind!='other' else r['recipe']['kind'] not in ['eq','compact','source','gain'])]
            if use:ax.scatter([100*r['cer'] for r in use],[r['dnsmos_ovrl'] for r in use],s=14,color=color,marker=marker,alpha=.65,label={'eq':'Static EQ','other':'Other processing','compact':'Gap compaction'}[kind])
        r=next(r for r in pts if r['candidate_id']=='01_loudness_control')
        ax.scatter([100*r['cer']],[r['dnsmos_ovrl']],s=40,marker='x',color='#202020',lw=1.3,label='Level-matched input')
        ax.set(xlabel='Character error rate (%) — lower is better',ylabel='DNSMOS OVRL — higher is better',title=f'{n:03d}: all evaluated candidates')
        ax.legend(loc='best')
    save(fig,'01_all_candidate_tradeoffs',True)
    # Complete finite global grid, not only successful output examples.
    grid=json.loads((HERE/'global_grid.json').read_text(encoding='utf8'))
    scores=np.load(HERE/'global_grid_scores.npy');finite=scores[np.isfinite(scores)]
    fig,axs=plt.subplots(1,2,figsize=(WIDTH,92/25.4),layout='constrained')
    axs[0].hist(finite,bins=60,color=BLUE,edgecolor='white',lw=.3)
    axs[0].set(xlabel='Spectral proxy objective — lower is better',ylabel='Number of configurations',title=f'{len(scores):,} global grid points; {len(finite):,} feasible')
    points=[]
    for pair in by.values():
        recipe=pair[0]['recipe']
        if recipe.get('spectral_proxy_score') is not None:
            points.append((recipe['spectral_proxy_score'],100*np.mean([r['cer'] for r in pair])))
    axs[1].scatter([p[0] for p in points],[p[1] for p in points],color=BLUE,s=18)
    axs[1].set(xlabel='Spectral proxy objective',ylabel='Mean measured CER (%)',title='Exported global candidates: proxy vs ASR')
    save(fig,'04_global_search_audit',True)
    selected_path=HERE/'final_selection.json'
    if not selected_path.exists():return
    selected=json.loads(selected_path.read_text(encoding='utf8'))
    labels={'balanced':'Balanced','asr':'Lowest SenseVoice CER','quality':'Highest model quality','conservative':'Protect low main lobe'}
    colors=[BLUE,ORANGE,PURPLE,'#507750']
    fig,axs=plt.subplots(2,1,figsize=(WIDTH,134/25.4),layout='constrained')
    for ax,n in zip(axs,[18,19]):
        src=data[n];f=src['f'];ax.plot(f/1000,shape(src['psd'],f),color=GRAY,label='Current input',lw=1)
        seen=set()
        for (role,item),color in zip(selected['by_recording'][str(n)].items(),colors):
            cid=item['candidate_id']
            if cid in seen:continue
            seen.add(cid);x,sr=__import__('soundfile').read(HERE/item['audio_path']);f,p=frames(x)
            mask=src['mask'] if len(x)==len(src['x']) else mask_for(x,gaps_of(x))
            ax.plot(f/1000,shape(p[mask].mean(axis=0),f),color=color,label=labels.get(role,role))
        ax.plot(f/1000,gt_shape(f),color='#444444',ls='--',lw=.8,label='Older GT prior')
        ax.set(xlim=(0,8),ylim=(-70,55),ylabel='Anchored PSD (dB)',title=f'{n:03d}: selected outputs')
        ax.legend(loc='lower left',ncol=2)
    axs[-1].set_xlabel('Frequency (kHz)');save(fig,'02_recommended_spectra',True)
    fig,ax=plt.subplots(figsize=(WIDTH,90/25.4),layout='constrained')
    f=np.geomspace(30,7999,2048);seen=set()
    for n in [18,19]:
        for role,item in selected['by_recording'][str(n)].items():
            eq=item['recipe'].get('eq',{});token=json.dumps(eq,sort_keys=True)
            if token in seen:continue
            seen.add(token);h=20*np.log10(np.maximum(response(eq,f),1e-15))
            ax.plot(f,h,label=f'{n:03d} {labels.get(role,role)} EQ')
    ax.axhline(0,color=GRAY,lw=.7);ax.axvline(FS/3,color=ORANGE,ls=':',lw=1)
    ax.set(xscale='log',xlim=(30,8000),ylim=(-36,30),xlabel='Frequency (Hz)',ylabel='Additional EQ magnitude (dB)',title='Selected static responses before loudness matching')
    ax.legend(loc='upper left',ncol=2);save(fig,'03_selected_eq_responses',True)
    fig,axs=plt.subplots(2,1,figsize=(WIDTH,134/25.4),layout='constrained')
    for ax,n in zip(axs,[18,19]):
        base=next(r for r in by['01_loudness_control'] if r['recording']==n)
        item=selected['by_recording'][str(n)]['balanced'];src=data[n]
        for role,path,color in [('Input',base['audio_path'],GRAY),('Balanced',item['audio_path'],BLUE)]:
            x,sr=__import__('soundfile').read(HERE/path);f,p=frames(x)
            ax.plot(f/1000,db(p.mean(axis=0)),color=color,label=role+' / all windows')
            ax.plot(f/1000,db(p[src['mask']].mean(axis=0)),color=color,ls='--',lw=.9,label=role+' / fixed gap-free windows')
        ax.set(xlim=(0,8),ylim=(-140,-25),ylabel='PSD (dBFS/Hz)',title=f'{n:03d}: packet edges included vs excluded')
        ax.legend(loc='lower left',ncol=2)
    axs[-1].set_xlabel('Frequency (kHz)');save(fig,'05_allframe_vs_gapfree',True)

if __name__=='__main__':
    import sys
    sys.stdout.reconfigure(encoding='utf8')
    p=argparse.ArgumentParser();p.add_argument('stage',choices=['diagnostics','all']);p.add_argument('--force',action='store_true');args=p.parse_args()
    data=source_cache();diagnostics(data)
    if args.stage=='all':per_candidate(data,args.force);summary(data)
