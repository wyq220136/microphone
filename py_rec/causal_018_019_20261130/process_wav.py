"""Example: python process_wav.py input.wav output.wav --filter iir."""
import argparse,json
import numpy as np
import soundfile as sf
from causal_dsp import *

def main():
    p=argparse.ArgumentParser(description='16 kHz mono stateful causal processing; no loudness analysis')
    p.add_argument('input');p.add_argument('output');p.add_argument('--filter',choices=['iir','fir_min257','fir_min513','fir_linear513'],default='iir')
    p.add_argument('--transient',choices=['none','declick','hf'],default='none');p.add_argument('--block-size',type=int,default=76)
    args=p.parse_args();cfg=load_config();coeff=dict(np.load(HERE/'coefficients/filters.npz'))
    filt=make_processor(args.filter,coeff,cfg)
    transient=Declick(cfg['declick']) if args.transient=='declick' else TransientSuppressor(cfg['transient']) if args.transient=='hf' else None
    with sf.SoundFile(args.input) as source,sf.SoundFile(args.output,'w',samplerate=FS,channels=1,subtype='PCM_24') as dest:
        assert source.samplerate==FS and source.channels==1
        peak=0.
        for block in source.blocks(blocksize=args.block_size,dtype='float64'):
            if transient is not None:block=transient.process(block)
            y=filt.process(block);peak=max(peak,float(max(abs(y))));assert peak<1.;dest.write(y)
        # Flush using explicit zeros after the source ends; never advance audio.
        for start in range(0,1024,args.block_size):
            block=np.zeros(min(args.block_size,1024-start))
            if transient is not None:block=transient.process(block)
            y=filt.process(block);assert max(abs(y))<1.;dest.write(y)
    print(json.dumps({'filter':args.filter,'causal':True,'fixed_gain_db':cfg['runtime_pre_gain_db'],'peak':peak,'tail_flush_samples':1024}))

if __name__=='__main__':main()
