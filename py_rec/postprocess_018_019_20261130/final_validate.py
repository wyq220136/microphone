"""Independent ASR cross-check and full DNSMOS evaluation of a finite shortlist."""
import argparse
import time
import sys
import warnings
warnings.filterwarnings('ignore',message='Blowfish has been deprecated')
import soundfile as sf
from audio_core import *
from evaluate_candidates import records,groups,utility

class Whisper:
    def __init__(self):
        import sherpa_onnx
        folder=CACHE/'sherpa-onnx-whisper-tiny'
        self.model=sherpa_onnx.OfflineRecognizer.from_whisper(
            encoder=str(folder/'tiny-encoder.int8.onnx'),decoder=str(folder/'tiny-decoder.int8.onnx'),
            tokens=str(folder/'tiny-tokens.txt'),language='zh',task='transcribe',num_threads=2,debug=False)

    def transcribe(self,x):
        # Every candidate uses the same non-overlapping 20 s policy.
        # No reference text, hotwords, or preceding decoded text supplied.
        parts=[]
        for a in range(0,len(x),FS*20):
            stream=self.model.create_stream()
            stream.accept_waveform(FS,x[a:a+FS*20].astype(np.float32))
            self.model.decode_stream(stream);parts.append(stream.result.text)
        return ''.join(parts)

class Paraformer:
    def __init__(self):
        import sherpa_onnx
        folder=CACHE/'sherpa-onnx-paraformer-zh-small-2024-03-09'
        self.model=sherpa_onnx.OfflineRecognizer.from_paraformer(
            paraformer=str(folder/'model.int8.onnx'),tokens=str(folder/'tokens.txt'),num_threads=2,debug=False)

    def transcribe(self,x):
        parts=[]
        # This small int8 model collapses to empty output on these full >30 s
        # utterances. A fixed 10 s policy works on its bundled test and our
        # initial diagnostic; it is held constant across all candidates.
        for a in range(0,len(x),FS*10):
            stream=self.model.create_stream();stream.accept_waveform(FS,x[a:a+FS*10].astype(np.float32))
            self.model.decode_stream(stream);parts.append(stream.result.text)
        return ''.join(parts)

def select_shortlist():
    by=groups(records());ids=['00_original_exact','01_loudness_control']
    normal=[p for p in by.values() if p[0]['recipe']['kind']!='compact']
    def add(pair):
        cid=pair[0]['candidate_id']
        if cid not in ids:ids.append(cid)
    add(min(normal,key=utility))
    eq=[p for p in normal if p[0]['recipe']['kind']=='eq'];add(min(eq,key=utility))
    for n in [18,19]:
        pairs=sorted(normal,key=lambda p:next(r for r in p if r['recording']==n)['cer'])
        add(min(pairs,key=lambda p:(next(r for r in p if r['recording']==n)['cer'],-next(r for r in p if r['recording']==n)['dnsmos_ovrl'])))
        add(max(normal,key=lambda p:next(r for r in p if r['recording']==n)['dnsmos_ovrl']))
    for kind in ['gtcrn','wiener','wpe','compact','fade','plc']:
        pairs=[p for p in by.values() if p[0]['recipe']['kind']==kind]
        if pairs:
            pair=min(pairs,key=utility);reference=min(eq,key=utility)
            if kind=='compact' or utility(pair)<=utility(reference) or np.mean([r['dnsmos_ovrl'] for r in pair])>np.mean([r['dnsmos_ovrl'] for r in reference])+.025:add(pair)
    from deliver_results import select
    selection=select()
    for roles in selection['by_recording'].values():
        for item in roles.values():
            if item['candidate_id'] not in ids:ids.append(item['candidate_id'])
    dump(HERE/'shortlist_ids.json',ids)
    return ids

def main(mode):
    by=groups(records())
    ids=['00_original_exact','01_loudness_control'] if mode=='baseline' else select_shortlist()
    paraformer=Paraformer();models=Models(p808=True)
    cache_path=HERE/'final_validation.jsonl'
    cached={}
    if cache_path.exists():
        for line in cache_path.read_text(encoding='utf8').splitlines():
            row=json.loads(line);cached[(row['candidate_id'],row['recording'])]=row
    for i,cid in enumerate(ids,1):
        for r in sorted(by[cid],key=lambda r:r['recording']):
            n=r['recording']
            previous=cached.get((cid,n))
            if previous and 'paraformer_cer' in previous:continue
            started=time.monotonic();x,sr=sf.read(HERE/r['audio_path']);assert sr==FS
            ref=(HERE/f'reference_{n:03d}.txt').read_text(encoding='utf8')
            text=paraformer.transcribe(x)
            repeats=[r['text'],models.transcribe(x),models.transcribe(x)]
            repeat_cer=[cer(ref,t)['cer'] for t in repeats]
            out={'candidate_id':cid,'recording':n,'paraformer_text':text,
                 'paraformer_cer':cer(ref,text)['cer'],'paraformer_cer_strict':cer(ref,text,False)['cer'],
                 'paraformer_chunk_seconds':10,
                 'sensevoice_repeat_texts':repeats,'sensevoice_repeat_cer':repeat_cer,
                 'sensevoice_repeat_cer_min':min(repeat_cer),'sensevoice_repeat_cer_max':max(repeat_cer),
                 **models.mos(x,stride=1,official_hops=True),'seconds':time.monotonic()-started}
            if previous:
                for key,value in previous.items():
                    if key.startswith('whisper_'):out[key]=value
            with cache_path.open('a',encoding='utf8') as file:file.write(json.dumps(out,ensure_ascii=False)+'\n')
            print(json.dumps({'shortlist':i,'total':len(ids),'id':cid,'n':n,'paraformer_cer':out['paraformer_cer'],'mos':out['dnsmos_ovrl'],'seconds':out['seconds']}),flush=True)

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8')
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['baseline','shortlist']);main(p.parse_args().mode)
