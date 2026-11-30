"""Sequential final stages after extras; resumable evaluations keep prior WAVs."""
import subprocess
import sys
from pathlib import Path
import json

here=Path(__file__).resolve().parent
def run(script,*args):
    label=script.replace('.py','')+'_'+('_'.join(args) or 'run')
    print('START '+label,flush=True)
    with (here/(label+'.log')).open('w',encoding='utf8') as log:
        result=subprocess.run([sys.executable,str(here/script),*args],cwd=here,stdout=log,stderr=subprocess.STDOUT)
    if result.returncode:raise RuntimeError(f'{label}: exit {result.returncode}; see {label}.log')
    print('DONE '+label,flush=True)

from evaluate_candidates import records,groups
by=groups(records())
expected=json.loads((here/'extras_recipes.json').read_text(encoding='utf8'))
if not all(r['id'] in by for r in expected):raise RuntimeError('Extras are incomplete; resume extras first')
for script,args in [
    ('evaluate_candidates.py',['combinations']),
    ('deliver_results.py',['select']),
    ('final_validate.py',['shortlist']),
    ('deliver_results.py',['all']),
    ('make_figures.py',['all','--force']),
    ('perceptual_diagnostics.py',[]),
    ('check_outputs.py',['--final'])]:run(script,*args)
print('All final computations completed. Visual QA and archive follow.',flush=True)
