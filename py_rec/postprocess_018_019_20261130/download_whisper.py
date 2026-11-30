"""Download the official multilingual tiny model, retaining int8 members only."""
import json
import os
from pathlib import Path
import shutil
import tarfile
import urllib.request
import hashlib

cache=Path(os.environ['LOCALAPPDATA'])/'microphone-audio-models'
url='https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-tiny.tar.bz2'
archive=cache/'sherpa-onnx-whisper-tiny.tar.bz2'
if not archive.exists():
    tmp=archive.with_suffix('.partial')
    urllib.request.urlretrieve(url,tmp)
    tmp.replace(archive)
files=[]
with tarfile.open(archive,'r:bz2') as tar:
    for member in tar:
        if not member.isfile():continue
        name=Path(member.name).name
        if not (name.endswith('.int8.onnx') or name.endswith('tokens.txt') or name.lower().startswith('license')):continue
        target=(cache/member.name).resolve()
        if not target.is_relative_to(cache.resolve()):raise RuntimeError('Unsafe archive member')
        target.parent.mkdir(parents=True,exist_ok=True)
        with tar.extractfile(member) as source,target.open('wb') as dest:shutil.copyfileobj(source,dest)
        files.append({'path':str(target),'bytes':target.stat().st_size,'sha256':hashlib.sha256(target.read_bytes()).hexdigest()})
result={'url':url,'archive_bytes':archive.stat().st_size,'files':files}
(cache/'whisper_provenance.json').write_text(json.dumps(result,indent=2),encoding='utf8')
print(json.dumps(result),flush=True)
