"""Verify compiled firmware v4 against the archived host simulation.

Run: python tools/verify_tonal_v4.py [--recordings D:/HomeGuard/real_1207]
Requires g++, numpy, scipy. Builds actual AudioProcessor and TonalV4Filter.
Checks coefficients, numerical parity, state/reset, causality and integration.
"""
from pathlib import Path
import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile

import numpy as np
from scipy import signal
from scipy.io import wavfile
from generate_tonal_v4 import render, HEADER, REFERENCE

ROOT = Path(__file__).resolve().parents[1]
HARNESS = r'''
#include "audio_processor.h"
#include <algorithm>
#include <cstdlib>
#include <fstream>
#include <string>
#include <vector>
int main(int argc, char **argv) {
  if (argc != 5) return 1;
  const std::string op(argv[1]);
  std::ifstream in(argv[2], std::ios::binary);
  std::ofstream out(argv[3], std::ios::binary);
  size_t block = std::strtoul(argv[4], nullptr, 10);
  if (!in || !out || !block) return 2;
  if (op == "coefficients") {
    const float gain = TonalV4::kPreGain;
    out.write(reinterpret_cast<const char *>(&gain), sizeof(gain));
    out.write(reinterpret_cast<const char *>(TonalV4::kSos), sizeof(TonalV4::kSos));
  } else if (op == "filter") {
    std::vector<float> x; float value;
    while (in.read(reinterpret_cast<char *>(&value), 4)) x.push_back(value);
    TonalV4Filter f; f.reset();
    std::vector<float> y;
    for (float v : x) y.push_back(f.process(v));
    // Reset the same used instance, then replay it with identical results.
    f.reset();
    for (size_t i=0; i<x.size(); ++i) if (f.process(x[i]) != y[i]) return 3;
    out.write(reinterpret_cast<const char *>(y.data()), y.size()*4);
  } else {
    std::vector<int32_t> x; int32_t value;
    while (in.read(reinterpret_cast<char *>(&value), 4)) x.push_back(value);
    AudioProcessor f; f.reset();
    std::vector<int32_t> y;
    for (size_t i=0; i<x.size(); i+=block) {
      size_t n=std::min(block, x.size()-i);
      std::vector<int32_t> b(n+2, 123456789);
      f.convertToPcm24(x.data()+i,n,b.data()+1,n);
      if (b.front()!=123456789 || b.back()!=123456789) return 4;
      y.insert(y.end(),b.begin()+1,b.end()-1);
    }
    // A call with capacity=0 must not even advance the DSP states.
    int32_t guard=123456789;
    f.reset(); f.convertToPcm24(nullptr,1,&guard,1);
    f.convertToPcm24(x.data(),x.size(),&guard,0);
    if (guard!=123456789) return 5;
    std::vector<int32_t> replay(x.size());
    f.convertToPcm24(x.data(),x.size(),replay.data(),replay.size());
    if (y!=replay) return 6;
    out.write(reinterpret_cast<const char *>(y.data()),y.size()*4);
  }
  return out.good() ? 0 : 7;
}
'''


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--recordings',type=Path)
    parser.add_argument('--work',type=Path)
    args=parser.parse_args()
    assert HEADER.read_bytes()==render().encode('utf8'), 'Stale generated header'
    ref=json.loads(REFERENCE.read_text(encoding='utf8'))
    sos=np.array(ref['sos_float32'],dtype=np.float32)
    work=args.work or Path(tempfile.mkdtemp(prefix='singlemic-tonal-v4-'))
    work.mkdir(parents=True,exist_ok=True)
    stubs=work/'stubs'
    (stubs/'driver').mkdir(parents=True,exist_ok=True)
    (stubs/'freertos').mkdir(exist_ok=True)
    (stubs/'driver/i2s.h').write_text('#pragma once\ntypedef int i2s_port_t; constexpr int I2S_NUM_1=1;\n')
    (stubs/'freertos/FreeRTOS.h').write_text('#pragma once\nusing UBaseType_t=unsigned; using BaseType_t=int;\n')
    (work/'host.cpp').write_text(HARNESS,encoding='utf8')
    compiler=shutil.which('g++') or r'C:\mingw64\bin\g++.exe'
    executables={}
    for enabled in [0,1]:
        exe=work/f'v4_{enabled}.exe'
        # Test the actual default for enabled=1, rather than masking a stale cfg.
        override=[] if enabled else ['-DSINGLEMIC_ENABLE_TONAL_V4=0']
        command=[compiler,'-std=c++11','-Os',*override,f'-I{stubs}',f'-I{ROOT}',
                 str(ROOT/'audio_processor.cpp'),str(ROOT/'causal_audio_filter.cpp'),str(work/'host.cpp'),'-o',str(exe)]
        built=subprocess.run(command,capture_output=True,text=True)
        assert built.returncode==0,built.stderr
        executables[enabled]=exe

    def run(enabled,operation,x,block=76):
        x.tofile(work/'input.bin')
        subprocess.run([str(executables[enabled]),operation,str(work/'input.bin'),str(work/'output.bin'),str(block)],check=True)
        return np.fromfile(work/'output.bin',dtype=x.dtype)

    coefficients=run(1,'coefficients',np.zeros(1,dtype='<f4'))
    assert np.array_equal(coefficients[1:].reshape(6,5),sos[:,[0,1,2,4,5]])
    assert coefficients[0]==np.float32(10**(ref['fixed_headroom_db']/20))
    poles=np.concatenate([np.roots(row[3:].astype(float)) for row in sos])
    assert np.max(abs(poles))<1
    checks=[{'check':'compiled_coefficients_match_host_float32','pass':True},
            {'check':'stable_sos','max_pole_radius':float(np.max(abs(poles)))}]
    rng=np.random.default_rng(20261208)
    x=rng.normal(0,.025,80000).astype('<f4');x[4000]=.7
    actual=run(1,'filter',x)
    expected=signal.sosfilt(sos,(x*coefficients[0]).astype(np.float32))
    relative=float(np.linalg.norm(actual-expected)/np.linalg.norm(expected))
    assert relative<3e-4,relative
    assert np.array_equal(run(0,'filter',x),x), 'Disabled stage must be bit-exact bypass'
    altered=x.copy();altered[17001:]=0
    assert np.array_equal(actual[:17001],run(1,'filter',altered)[:17001])
    impulse=np.zeros(160000,dtype='<f4');impulse[0]=.5
    decay=run(1,'filter',impulse)
    assert np.isfinite(decay).all() and np.max(abs(decay[-16000:]))<1e-20
    checks.append({'check':'v4_filter_vs_scipy_float32','relative_rms_error':relative,
                   'disabled_bit_exact':True,'same_instance_reset_deterministic':True,
                   'prefix_causal':True,'impulse_decays':True})

    raw=(rng.integers(-8388608,8388608,size=50000,dtype=np.int64)*256).astype('<i4')
    new=run(1,'full',raw)
    assert len(new)==len(raw) and new.min()>=-8388608 and new.max()<=8388607
    for block in [1,37,256,1024]:
        assert np.array_equal(new,run(1,'full',raw,block)),block
    altered_raw=raw.copy();altered_raw[11111:]=0
    assert np.array_equal(new[:11111],run(1,'full',altered_raw)[:11111])
    baseline=run(0,'full',raw)
    # The reference file has one PCM24 quantization before host processing;
    # firmware keeps that point in float until the final PCM24 conversion.
    approx=signal.sosfilt(sos,(baseline.astype(float)*float(coefficients[0])).astype(np.float32))
    approx=np.clip(approx,-8388608,8388607).astype(np.int32)
    error=new.astype(float)-approx.astype(float)
    integration_relative=float(np.linalg.norm(error)/np.linalg.norm(new.astype(float)))
    assert integration_relative<5e-4,integration_relative
    assert np.max(abs(error))<256,np.max(abs(error))
    checks.append({'check':'default_capture_path_with_v4_after_original_eq','relative_rms_error_vs_quantized_baseline':integration_relative,
                   'max_error_pcm24_lsb':float(np.max(abs(error))),
                   'block_invariant':True,'prefix_causal':True,'same_instance_reset':True,
                   'null_and_capacity_guards':True,'pcm24_range':True})

    recordings=[]
    if args.recordings:
        folder=args.recordings/'processed_tonal_v4_20261208'
        for entry in ref['reference_files']:
            source=args.recordings/'raw'/entry['source_filename'];reference=folder/entry['output_filename']
            hashes={p:sha(p) for p in [source,reference]}
            assert hashes[source]==entry['source_sha256'] and hashes[reference]==entry['output_sha256']
            fs,pcm=wavfile.read(source);fs_ref,ref_pcm=wavfile.read(reference)
            assert fs==fs_ref==16000 and pcm.dtype==ref_pcm.dtype==np.int32
            x=(pcm.astype(float)/2147483648.).astype('<f4')
            y=run(1,'filter',x)
            target=(ref_pcm.astype(float)/2147483648.).astype(np.float32)
            relative=float(np.linalg.norm(y-target)/np.linalg.norm(target))
            max_error=float(np.max(abs(y-target)))
            assert relative<3e-4 and max_error<2e-4,(entry['source_filename'],relative,max_error)
            assert np.max(abs(y))<1
            assert all(sha(p)==h for p,h in hashes.items())
            recordings.append({'audio':entry['output_filename'],'relative_rms_error':relative,'max_absolute_error_fs':max_error})
    report={'status':'PASS','checks':checks,'reference_recordings':recordings,
            'work_directory':str(work),'filter_state_bytes':6*2*4,
            'added_multiplications_per_second':16000*(6*5+1)}
    (work/'tonal_v4_validation.json').write_text(json.dumps(report,indent=2),encoding='utf8')
    print(json.dumps(report,indent=2))


if __name__=='__main__':
    main()
