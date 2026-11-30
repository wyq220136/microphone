"""Descriptive level, band balance and gap-boundary discontinuity proxies."""
import csv
import sys
import soundfile as sf
from audio_core import *
from evaluate_candidates import records
from make_figures import source_cache,frames

def main():
    data=source_cache();out=[]
    for r in records():
        x,sr=sf.read(HERE/r['audio_path']);src=data[r['recording']]
        gaps=src['gaps'] if len(x)==len(src['x']) else []
        jumps=[]
        for a,b in gaps:
            if a>0:jumps.append(abs(x[a]-x[a-1]))
            if b<len(x):jumps.append(abs(x[b]-x[b-1]))
        f,p=frames(x)
        if len(x)==len(src['x']):mask=src['mask']
        else:
            from make_figures import mask_for
            mask=mask_for(x,gaps_of(x))
        p=p[mask].mean(axis=0)
        def band(a,b):return float(p[(f>=a)&(f<b)].sum())
        valid=np.ones(len(x),bool)
        for a,b in gaps:valid[a:b]=False
        rms=np.sqrt(np.mean(x[valid]**2))
        out.append({'candidate_id':r['candidate_id'],'recording':r['recording'],
            'timeline_preserved':len(x)==len(src['x']),'boundary_count':len(jumps),
            'boundary_jump_max_amplitude':max(jumps) if jumps else None,
            'boundary_jump_p95_amplitude':float(np.quantile(jumps,.95)) if jumps else None,
            'crest_valid_db':float(20*np.log10(max(abs(x))/max(rms,1e-12))),
            'band_70_200_over_500_2000_db':float(db(band(70,200)/band(500,2000))),
            'band_3000_5000_over_500_2000_db':float(db(band(3000,5000)/band(500,2000))),
            'band_5500_7500_over_500_2000_db':float(db(band(5500,7500)/band(500,2000))),
            'selected_frames':int(mask.sum())})
    with (HERE/'perceptual_diagnostics.csv').open('w',encoding='utf-8-sig',newline='') as file:
        w=csv.DictWriter(file,fieldnames=list(out[0]));w.writeheader();w.writerows(out)
    dump(HERE/'perceptual_diagnostics.json',out)
    print(f'Descriptive proxies saved for {len(out)} WAV files',flush=True)

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8');main()
