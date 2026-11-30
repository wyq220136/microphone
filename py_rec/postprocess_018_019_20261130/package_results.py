"""Validate local catalogue links and build a portable result archive."""
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote
import zipfile
from audio_core import *

class Links(HTMLParser):
    def __init__(self):super().__init__();self.links=[]
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        for key in ['href','src']:
            if key in attrs and not attrs[key].startswith(('https:','http:','#','data:')):self.links.append(attrs[key])

parser=Links();parser.feed((HERE/'index.html').read_text(encoding='utf8'))
missing=[p for p in parser.links if not (HERE/unquote(p)).is_file()]
if missing:raise RuntimeError('Broken catalogue links: '+str(missing))
check=json.loads((HERE/'validation_checks.json').read_text(encoding='utf8'))
assert check['status']=='PASS'
rows=[json.loads(s) for s in (HERE/'evaluations.jsonl').read_text(encoding='utf8').splitlines()]
manifest=[]
for path in HERE.rglob('*'):
    if not path.is_file() or '__pycache__' in path.parts or path.suffix in ['.pyc','.log']:continue
    if path.name in ['delivery_manifest.json','archive_info.json']:continue
    manifest.append({'path':path.relative_to(HERE).as_posix(),'bytes':path.stat().st_size,'sha256':sha(path)})
dump(HERE/'delivery_manifest.json',{'files':manifest,'evaluated_wav_files':len(rows),'candidate_pairs':len(rows)//2,'catalogue_links_checked':len(parser.links),'total_bytes':sum(r['bytes'] for r in manifest)})
archive=HERE.parent/'postprocess_018_019_results_20261130.zip'
with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=4) as bundle:
    for row in manifest:bundle.write(HERE/row['path'],arcname=HERE.name+'/'+row['path'])
    bundle.write(HERE/'delivery_manifest.json',arcname=HERE.name+'/delivery_manifest.json')
dump(HERE/'archive_info.json',{'filename':archive.name,'bytes':archive.stat().st_size,'sha256':sha(archive),'audio_uploaded':False})
print(json.dumps({'archive':str(archive),'bytes':archive.stat().st_size,'candidates':len(rows)//2,'wav_files':len(rows),'links_checked':len(parser.links)}),flush=True)
