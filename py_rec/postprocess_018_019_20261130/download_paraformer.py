"""Official Chinese Paraformer-small model for cross-model robustness checks."""
import json
import os
from pathlib import Path
import shutil
import tarfile
import urllib.request
import hashlib

cache=Path(os.environ['LOCALAPPDATA'])/'microphone-audio-models'
name='sherpa-onnx-paraformer-zh-small-2024-03-09'
url=f'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{name}.tar.bz2'
archive=cache/(name+'.tar.bz2')
if not archive.exists():
    tmp=archive.with_suffix('.partial');urllib.request.urlretrieve(url,tmp);tmp.replace(archive)
files=[]
with tarfile.open(archive,'r:bz2') as tar:
    for member in tar:
        if not member.isfile():continue
        filename=Path(member.name).name
        if filename not in ['model.int8.onnx','tokens.txt'] and not filename.lower().startswith('license'):continue
        target=(cache/member.name).resolve()
        if not target.is_relative_to(cache.resolve()):raise RuntimeError('Unsafe archive member')
        target.parent.mkdir(parents=True,exist_ok=True)
        with tar.extractfile(member) as source,target.open('wb') as dest:shutil.copyfileobj(source,dest)
        files.append({'path':str(target),'bytes':target.stat().st_size,'sha256':hashlib.sha256(target.read_bytes()).hexdigest()})
result={'url':url,'archive_bytes':archive.stat().st_size,'files':files}
(cache/'paraformer_provenance.json').write_text(json.dumps(result,indent=2),encoding='utf8')
print(json.dumps(result),flush=True)
