"""Numerical DSP checks and complete output/source audit; no firmware writes."""
import json
import sys
import soundfile as sf
from audio_core import *
from evaluate_candidates import records,groups

def checks(final=False):
    report={'checks':[],'failures':[]}
    def check(name,condition,detail=None):
        item={'name':name,'pass':bool(condition),'detail':detail}
        report['checks'].append(item)
        if not condition:report['failures'].append(item)
    originals=json.loads((HERE/'protected_sources.json').read_text(encoding='utf8'))
    for path,digest in originals.items():check('source unchanged: '+path,sha(ROOT/path)==digest)
    for n,length in [(18,66),(19,77)]:
        ref=(HERE/f'reference_{n:03d}.txt').read_text(encoding='utf8')
        check(f'UTF8 reference {n:03d}',len(normalize_text(ref))==length)
        check(f'CER identity {n:03d}',cer(ref,ref)['cer']==0)
    # Known response tests catch dB/amplitude convention and Q mistakes.
    for amount in [-6,6]:
        _,h=signal.sosfreqz(peq(350,1.75,amount)[None],worN=[350],fs=FS)
        check('PEQ center gain '+str(amount),abs(20*np.log10(abs(h[0]))-amount)<1e-8)
    check('MA3 theoretical null',abs(np.sinc(3*(FS/3)/FS)/np.sinc((FS/3)/FS))<1e-10)
    x,pcm=read(18);gaps=gaps_of(pcm)
    check('Identity EQ exact',np.array_equal(fft_eq(x,gaps,{}),x))
    x19,_=read(19)
    check('Compressor finite across exact-zero gaps',np.isfinite(compress(x19)).all())
    config={'shelf':{'fc':3000,'gain':6},'inverse_cap':6}
    tone=.1*np.sin(2*np.pi*2000*np.arange(FS)/FS)
    rendered=fft_eq(tone,[],config)
    measured=20*np.log10(np.std(rendered[2048:-2048])/np.std(tone[2048:-2048]))
    predicted=20*np.log10(response(config,np.array([2000]))[0])
    check('FFT response on test tone',abs(measured-predicted)<.03,{'measured_db':measured,'predicted_db':predicted})
    rows=records();keys=[(r['candidate_id'],r['recording']) for r in rows]
    check('Unique evaluated keys',len(keys)==len(set(keys)))
    check('Complete recording pairs',len(rows)==2*len(groups(rows)),{'rows':len(rows),'pairs':len(groups(rows))})
    protected_gaps={n:gaps_of(read(n)[1]) for n in [18,19]}
    for r in rows:
        path=HERE/r['audio_path'];y,sr=sf.read(path);info=sf.info(path)
        check('Audio '+r['audio_path'],sr==FS and y.ndim==1 and len(y)==r['samples'] and np.isfinite(y).all() and max(abs(y))<1)
        check('Hash '+r['audio_path'],sha(path)==r['sha256'])
        if r['recipe']['kind'] not in ['plc','compact']:
            check('Gaps retained '+r['audio_path'],all(np.count_nonzero(y[a:b])==0 for a,b in protected_gaps[r['recording']]))
        if r['recipe']['kind']!='source':
            check('PCM24 '+r['audio_path'],info.subtype=='PCM_24')
            check('Loudness '+r['audio_path'],r['normalization']['output_true_peak_estimate']<=-1.49 and abs(r['normalization']['output_lufs_estimate']+23)<.1)
        if final:
            check('Spectrum '+r['candidate_id'],(HERE/'figures'/('candidate_'+r['candidate_id']+'.png')).exists() and (HERE/'spectra'/(r['candidate_id']+'.csv')).exists())
    if final:
        check('All audio files scored',len(list((HERE/'audio').glob('*/*.wav')))==len(rows))
        selection=json.loads((HERE/'final_selection.json').read_text(encoding='utf8'))
        for n,roles in selection['by_recording'].items():
            for role,item in roles.items():
                check(f'Selected full validation {n}/{role}',item.get('full_validation') is not None and 'paraformer_cer' in item['full_validation'])
        for copy in selection['recommended_copies']:check('Recommended copy '+copy['path'],sha(HERE/copy['path'])==copy['sha256'])
    report['status']='PASS' if not report['failures'] else 'FAIL'
    report['n_checks']=len(report['checks']);dump(HERE/'validation_checks.json',report)
    print(json.dumps({'status':report['status'],'checks':report['n_checks'],'failures':report['failures']},ensure_ascii=False),flush=True)
    return report

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8')
    report=checks('--final' in sys.argv)
    raise SystemExit(bool(report['failures']))
