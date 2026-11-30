"""Python-only figures and local listening catalogue; no changes to DSP samples."""
import csv,json,html,hashlib,shutil,subprocess,zipfile
from pathlib import Path
import numpy as np
import soundfile as sf
from scipy import signal,ndimage
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib as mpl
from causal_dsp import *
from audio_core import read,gaps_of,sha

mpl.rcParams.update({'font.family':'sans-serif','font.sans-serif':['Arial','DejaVu Sans'],'font.size':8,
    'axes.titlesize':9,'axes.labelsize':8,'xtick.labelsize':8,'ytick.labelsize':8,'legend.fontsize':7,
    'legend.frameon':False,'pdf.fonttype':42,'svg.fonttype':'none','axes.spines.top':False,'axes.spines.right':False})
W=183/25.4
COL={'input':'#777777','offline_reference':'#333333','iir':'#237894','fir_min257':'#70A39A','fir_min513':'#B36A2E','fir_linear513':'#8064A2','declick_only':'#B36A2E','transient_only':'#237894'}
LABEL={'input':'Input','offline_reference':'Offline zero-phase','iir':'IIR, 8 SOS','fir_linear513':'Linear FIR, 513','fir_min257':'Min-phase FIR, 257','fir_min513':'Min-phase FIR, 513','declick_only':'Selective declick','transient_only':'HF transient control','iir_declick':'IIR + declick','iir_transient':'IIR + HF transient'}
ZH={'input':'原音','offline_reference':'上版非因果 balanced 参考','iir':'因果 IIR：8 个双二阶','fir_linear513':'因果线性相位 FIR：513 点，16 ms','fir_min257':'因果最小相位设计 FIR：257 点','fir_min513':'因果最小相位设计 FIR：513 点','declick_only':'仅选择性爆点修补，延迟 0.25 ms','transient_only':'仅选择性高频瞬态抑制','iir_declick':'IIR + 选择性爆点修补','iir_transient':'IIR + 选择性高频瞬态抑制'}
FIG=HERE/'figures';DATA=HERE/'plot_data';FIG.mkdir(exist_ok=True);DATA.mkdir(exist_ok=True)

def dump(path,value):Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf8')
def adb(x):return 20*np.log10(np.maximum(abs(x),1e-12))
def save(fig,name):
    for ext in ['png','pdf','svg']:fig.savefig(FIG/(name+'.'+ext),dpi=300)
    plt.close(fig)

def response_figure(coeff,cfg):
    f=np.linspace(0,8000,8193);target=response(cfg['target_eq'],f);cols={'frequency_hz':f,'target_db':adb(target)}
    fig,axs=plt.subplots(3,1,figsize=(W,157/25.4),layout='constrained')
    axs[0].plot(f,adb(target),color='#333333',ls='--',lw=1.5,label='Target (offline magnitude)')
    for name in ['iir','fir_min257','fir_min513','fir_linear513']:
        _,h=signal.sosfreqz(coeff['iir_sos'],worN=f,fs=FS) if name=='iir' else signal.freqz(coeff[name+'_taps'],worN=f,fs=FS)
        value=adb(h);gd=-np.gradient(np.unwrap(np.angle(h)),2*np.pi*f/FS)/FS*1000
        axs[0].plot(f,value,color=COL[name],lw=1,label=LABEL[name]);axs[1].plot(f,value-adb(target),color=COL[name],lw=1)
        axs[2].plot(f,gd,color=COL[name],lw=1)
        cols[name+'_db']=value;cols[name+'_group_delay_ms']=gd
    axs[0].set(xscale='log',xlim=(50,7900),ylim=(-30,22),ylabel='Gain (dB)',title='Causal filters approximate the fixed balanced magnitude target')
    axs[0].legend(loc='lower left',ncol=2)
    axs[1].set(xlim=(120,7000),ylim=(-1.5,1.5),ylabel='Error (dB)',title='Magnitude error relative to the same target (120–7000 Hz)')
    axs[1].axhline(0,color='#777777',ls=':',lw=.6)
    axs[2].set(xlim=(300,6000),ylim=(-.5,18),xlabel='Frequency (Hz)',ylabel='Group delay (ms)',title='Linear FIR has 16 ms group delay; IIR / min-phase vary with frequency')
    for i,ax in enumerate(axs):ax.text(-.09,1.02,'abc'[i],transform=ax.transAxes,fontweight='bold')
    save(fig,'01_filter_response_error_delay')
    np.savetxt(DATA/'filter_responses.csv',np.column_stack(list(cols.values())),delimiter=',',header=','.join(cols),comments='')

def frame_psd(x):
    n=1024;frames=np.lib.stride_tricks.sliding_window_view(x,n)[::256].copy();frames-=frames.mean(axis=1,keepdims=True)
    w=signal.windows.hann(n,sym=False);p=abs(np.fft.rfft(frames*w,axis=1))**2/(FS*np.sum(w*w));p[:,1:-1]*=2
    return np.fft.rfftfreq(n,1/FS),p

def spectrum_figure(manifest):
    fig,axs=plt.subplots(2,1,figsize=(W,146/25.4),layout='constrained');info={}
    names=['input','offline_reference','iir','fir_min257','fir_min513','fir_linear513']
    for ax,n in zip(axs,[18,19]):
        source,pcm=read(n);f,p=frame_psd(source);starts=np.arange(0,len(source)-1024+1,256)
        valid=np.ones(len(starts),dtype=bool)
        for a,b in gaps_of(pcm):valid &= ~((starts<b+512)&(starts+1024>a-512))
        energy=p[:,(f>=100)&(f<=7000)].sum(axis=1);valid &= energy>1e-18
        before=int(valid.sum());valid &= energy>=np.quantile(energy[valid],.4)
        info[n]={'total_frames':len(starts),'gap_margin_samples':512,'gapfree_with_margin':before,'selected_louder60_frames':int(valid.sum()),'nfft':1024,'hop':256,'analysis_only_delay_alignment':True}
        cols=[f]
        for name in names:
            r=next(r for r in manifest if r['recording']==n and r['method']==name)
            y,sr=sf.read(HERE/r['matched_path']);assert sr==FS;d=r['algorithmic_delay_samples']
            y=y[d:d+len(source)];_,q=frame_psd(y);v=10*np.log10(np.maximum(q[valid].mean(axis=0),1e-30));v-=v[(f>=500)&(f<=2000)].mean()
            ax.plot(f,v,color=COL[name],ls='--' if name=='offline_reference' else '-',lw=1.,alpha=.9,label=LABEL[name]);cols.append(v)
        ax.axvline(FS/3,color='#aaaaaa',ls=':',lw=.7)
        ax.set(xscale='log',xlim=(70,7800),ylim=(-65,55),xlabel='Frequency (Hz)',ylabel='Anchored PSD (dB)',title=f'{n:03d}: identical input-selected windows, n = {int(valid.sum())}')
        ax.set_xticks([100,300,1000,3000,7000],['100','300','1k','3k','7k'])
        ax.legend(loc='lower left',ncol=3)
        np.savetxt(DATA/f'spectrum_{n:03d}.csv',np.column_stack(cols),delimiter=',',header='frequency_hz,'+','.join(names),comments='')
    save(fig,'02_recording_spectra');dump(DATA/'spectrum_window_policy.json',info)

def transient_figure():
    folder=HERE/'transient_demo_pair3';events=json.loads((folder/'events.json').read_text(encoding='utf8'))
    methods=['input','selective_declick','selective_hf_transient'];signals={name:sf.read(folder/(name+'.wav'))[0] for name in methods}
    signals['selective_declick']=np.r_[signals['selective_declick'][4:],np.zeros(4)]
    n=events['source_samples'];tt=np.arange(n)/FS
    fig,axs=plt.subplots(2,2,figsize=(W,129/25.4),layout='constrained');stats=[]
    sos=signal.butter(4,2000,btype='highpass',fs=FS,output='sos')
    for col,(title,t) in enumerate([('Start transient',.2485),('End transient',18.5605)]):
        a=max(0,round((t-.003)*FS));b=min(n,round((t+.003)*FS))
        for method,color,label in zip(methods,['#777777','#B36A2E','#237894'],['Input','Selective declick','HF transient control']):
            y=signals[method];axs[0,col].plot((tt[a:b]-t)*1000,y[a:b],color=color,lw=1,label=label)
            h=signal.sosfilt(sos,y);power=ndimage.uniform_filter1d(h*h,size=16,mode='constant')
            c=max(0,round((t-.012)*FS));d=min(n,round((t+.012)*FS));v=10*np.log10(np.maximum(power[c:d],1e-18))
            axs[1,col].plot((tt[c:d]-t)*1000,v,color=color,lw=1)
            left=max(0,round((t-.005)*FS));right=min(n,round((t+.005)*FS))
            stats.append({'event':title,'time_s':t,'method':method,'hf_2khz_1ms_peak_rms_dbfs':float(10*np.log10(max(power[left:right])+1e-30))})
        axs[0,col].set(title=title+' (historical pair 3)',xlabel='Relative time (ms)',ylabel='Amplitude')
        axs[1,col].set(xlabel='Relative time (ms)',ylabel='HF 1 ms RMS (dBFS)',ylim=(-70,-10))
    axs[0,0].legend(loc='lower left',fontsize=7)
    save(fig,'03_selective_transient_examples');dump(DATA/'transient_events.json',stats)
    for event in ['Start transient','End transient']:
        base=next(r['hf_2khz_1ms_peak_rms_dbfs'] for r in stats if r['event']==event and r['method']=='input')
        for r in stats:
            if r['event']==event:r['change_vs_input_db']=r['hf_2khz_1ms_peak_rms_dbfs']-base
    dump(DATA/'transient_events.json',stats)
    # Preview-only excerpts have identical 5 ms boundary fades. Main causal files
    # are unaltered and keep the algorithm's delays and all original missing data.
    ex=folder/'excerpts';ex.mkdir(exist_ok=True)
    for label,left,right in [('start',.13,.38),('end',18.43,n/FS),('speech',5.75,6.05)]:
        for method in methods:
            y=signals[method][round(left*FS):round(right*FS)].copy();m=min(80,len(y)//3);ramp=np.linspace(0,1,m)
            y[:m]*=ramp;y[-m:]*=ramp[::-1];sf.write(ex/(label+'_'+method+'.wav'),y,FS,subtype='PCM_24')

def scores_figure(rows):
    names=['input','offline_reference','iir','fir_min257','fir_min513','fir_linear513','iir_transient']
    fig,axs=plt.subplots(2,1,figsize=(W,121/25.4),layout='constrained')
    for ax,n in zip(axs,[18,19]):
        x=np.arange(len(names));by={r['method']:r for r in rows if r['recording']==n}
        ax.bar(x-.19,[100*by[a]['sensevoice']['cer'] for a in names],width=.36,color='#237894',label='Loudness-matched listening copy')
        ax.bar(x+.19,[100*by[a]['sensevoice_fixed']['cer'] for a in names],width=.36,color='#B36A2E',label='Fixed-gain streaming output')
        ax.set_xticks(x,['Input','Offline','IIR','FIR\nMin257','FIR\nMin513','FIR\nLinear513','IIR +\nHF control'])
        ax.set(ylabel='SenseVoice CER (%)',ylim=(0,100 if n==19 else 40),title=f'{n:03d}: lower CER is better; gain policy also affects ASR')
    axs[0].legend(loc='upper left',ncol=1)
    save(fig,'04_actual_asr_comparison')

def portable_check():
    coeff=dict(np.load(HERE/'coefficients/filters.npz'));cfg=load_config();rng=np.random.default_rng(2026)
    qa=HERE/'qa';qa.mkdir(exist_ok=True);x=rng.normal(0,.1,10000).astype('<f4');x.tofile(qa/'input.f32');result=[]
    for name in ['iir','fir_min257','fir_min513','fir_linear513']:
        subprocess.run([str(HERE/'check_portable.exe'),name,str(qa/'input.f32'),str(qa/'output.f32')],check=True)
        a=np.fromfile(qa/'output.f32',dtype='<f4');b,_=stream(x,lambda:make_processor(name,coeff,cfg,np.float32))
        rel=float(np.linalg.norm(a-b)/np.linalg.norm(b));assert rel<1e-4
        result.append({'method':name,'cpp_vs_python_float32_relative_rms_error':rel,'compiler':'g++ -std=c++11 -O2 (host, not ESP32)'})
    dump(qa/'portable_cpp_check.json',result)

def catalogue(rows):
    txt=['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>因果 IIR / FIR 试听对比</title><style>body{font:16px system-ui;max-width:1250px;margin:30px auto;padding:0 20px;background:#fafafa;color:#222}table{border-collapse:collapse;width:100%;background:white}td,th{padding:12px;border:1px solid #ddd;text-align:left}audio{width:260px}img{width:100%;background:white}small{color:#555}.note{background:#e9f2f4;padding:16px}h2{margin-top:40px}</style><h1>因果 IIR / FIR 软件模拟</h1><div class="note">固件和原音未修改。所有新滤波器逐点因果、跨包保留状态；保留缺失区，不做静音删除或语音生成。每条音频含 64 ms 零输入冲洗尾部。蓝色表述对应实际因果路径；“响度匹配”副本只用于试听，其恒定增益由整段离线测量。原音/上版参考也补同样尾部，所以个别 ASR 结果可能与上次不同。019 的补零/丢失语音无法通过均衡恢复。</div><p><a href="REPORT.txt">完整说明与推荐</a> · <a href="config.json">中文配置参数</a> · <a href="scores.csv">全部指标</a> · <a href="coefficients/design.json">频响误差和稳定性</a> · <a href="validation.json">因果性检查</a></p>']
    for n in [18,19]:
        txt.append(f'<h2>{n:03d} 录音</h2><table><tr><th>方案</th><th>响度匹配试听</th><th>固定增益实时路径</th><th>CER：试听 / 固定增益 / Paraformer</th></tr>')
        for r in rows:
            if r['recording']!=n:continue
            method=r['method'];note='非因果参考' if method=='offline_reference' else '因果'
            txt.append(f'<tr><td>{html.escape(ZH[method])}<br><small>{note}；修补 {r["declick_changed_samples"]} 点；高频衰减覆盖 {r["transient_attenuated_samples"]} 点</small></td><td><audio controls preload="none" src="{r["matched_path"]}"></audio><br><small>LUFS≈{r["listening_normalization"]["output_lufs_estimate"]:.1f}</small></td><td><audio controls preload="none" src="{r["fixed_path"]}"></audio></td><td>{100*r["sensevoice"]["cer"]:.1f}% / {100*r["sensevoice_fixed"]["cer"]:.1f}% / {100*r["paraformer"]["cer"]:.1f}%<br><small>DNSMOS OVRL {r["mos_matched"]["dnsmos_ovrl"]:.3f}</small></td></tr>')
        txt.append('</table>')
    txt.append('<h2>历史第 3 段爆点试听</h2><p>三条共用同一增益；仅片段边缘加相同 5 ms 淡变。正常语音中的合法辅音也可能被检测器误伤，请同时比较 speech 片段。</p><table>')
    for name in ['start','end','speech']:
        txt.append('<tr><th>'+name+'</th>')
        for method in ['input','selective_declick','selective_hf_transient']:
            src=f'transient_demo_pair3/excerpts/{name}_{method}.wav';txt.append(f'<td>{method}<audio controls preload="none" src="{src}"></audio></td>')
        txt.append('</tr>')
    txt.append('</table><h2>频响、频谱与识别对比</h2>')
    for image in sorted(FIG.glob('*.png')):txt.append(f'<p><a href="figures/{image.stem}.pdf">PDF</a> · <a href="figures/{image.stem}.svg">SVG</a></p><img src="figures/{image.name}" alt="{image.stem}">')
    txt.append('</html>');(HERE/'index.html').write_text(''.join(txt),encoding='utf8')

def main():
    cfg=load_config();coeff=dict(np.load(HERE/'coefficients/filters.npz'));manifest=json.loads((HERE/'render_manifest.json').read_text(encoding='utf8'))
    response_figure(coeff,cfg);spectrum_figure(manifest);transient_figure();portable_check()
    path=HERE/'evaluation.jsonl'
    if path.exists():
        latest={}
        for line in path.read_text(encoding='utf8').splitlines():
            r=json.loads(line);latest[(r['recording'],r['method'])]=r
        rows=list(latest.values())
        if len(rows)==20:scores_figure(rows);catalogue(rows)
    print('Figures / portable checks completed',flush=True)

if __name__=='__main__':main()
