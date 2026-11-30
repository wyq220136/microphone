"""Font/source preflight and a complete curve contact atlas for visual QA."""
import subprocess
import sys
import csv
from make_figures import *

qa=HERE/'qa';qa.mkdir(exist_ok=True)
skill=Path.home()/'.codex/skills/nature-skills/skills/nature-figure/scripts'
def audit(script,*args):
    result=subprocess.run([sys.executable,str(skill/script),*map(str,args)],capture_output=True,encoding='utf8')
    if result.returncode:raise RuntimeError(result.stdout+result.stderr)
    return json.loads(result.stdout)

source=audit('validate_figure.py',HERE/'make_figures.py','--json')
dump(qa/'figure_source_preflight.json',source)
assert source['summary']['counts'].get('FAIL',0)==0
pdfs=[]
for pdf in sorted(FIG.glob('*.pdf')):
    result=audit('audit_pdf_text.py',pdf,'--min-pt','5','--json')
    dump(qa/(pdf.stem+'_font_audit.json'),result)
    assert result['auditable'] and result['below_minimum_count']==0
    pdfs.append(result)

by=groups(records());pairs=list(by.items())
for start in range(0,len(pairs),24):
    subset=pairs[start:start+24]
    fig,axs=plt.subplots(6,4,figsize=(12,15),layout='constrained')
    for ax,(cid,pair) in zip(axs.flat,subset):
        with (SPEC/(cid+'.csv')).open(encoding='utf-8-sig') as file:rows=list(csv.DictReader(file))
        for n,color,ls in [(18,BLUE,'-'),(19,ORANGE,'--')]:
            use=[r for r in rows if int(r['recording'])==n]
            f=np.array([float(r['frequency_hz']) for r in use])/1000
            ax.plot(f,[float(r['output_shape_db']) for r in use],color=color,ls=ls,lw=.8)
        ax.set(xlim=(0,8),ylim=(-70,55),xticks=[0,4,8],yticks=[-50,0,50],title=cid)
        ax.grid(axis='y',alpha=.15,lw=.5)
    for ax in list(axs.flat)[len(subset):]:ax.axis('off')
    fig.suptitle(f'Complete output-curve audit {start+1}–{start+len(subset)} / {len(pairs)} | 018 solid blue, 019 dashed orange',fontsize=10)
    fig.savefig(qa/(f'contact_{start//24+1:02d}.png'),dpi=170)
    plt.close(fig)

dump(qa/'automated_figure_audit.json',{'status':'PASS','candidate_panels':2*len(pairs),'pdfs':len(pdfs),
    'minimum_pdf_font_pt':min(r['minimum_found_pt'] for r in pdfs),'curve_contact_pages':int(np.ceil(len(pairs)/24)),
    'warnings_reviewed':{'no_tiff':'This is an audio diagnostic delivery, PNG300 and editable vector summaries are intentional.',
    'raster_dpi':'300 dpi is sufficient for the requested diagnostic PNGs; summary PDF/SVG remain vector.',
    'width_detection':'Main figures explicitly use WIDTH=183/25.4 inches; validator does not resolve the variable.',
    'log_guard':'PSD db() clamps to 1e-30 and response log clamps to 1e-15; helpers imported from audio_core.',
    'display_limits':'Shape figures show -70 to +55 dB; whole-file PSD shows -140 to -25 dBFS/Hz. Values outside display remain in complete spectral CSVs.',
    'no_ci':'One observation per utterance/candidate; no independent held-out samples or fabricated uncertainty.'}})
print(json.dumps({'status':'PASS','pdfs':len(pdfs),'curve_pages':int(np.ceil(len(pairs)/24))}),flush=True)
