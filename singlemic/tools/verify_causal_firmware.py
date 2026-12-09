"""Host checks for actual firmware DSP; no device access or firmware upload.

Usage: python tools/verify_causal_firmware.py [--baseline DIR] [--work DIR]
Requires g++, numpy, scipy. ESP32 compilation is checked separately.
"""
from pathlib import Path
import argparse,tempfile,subprocess,json,shutil,sys
import numpy as np
from scipy import signal
from generate_causal_fir import settings,sections,design

ROOT=Path(__file__).resolve().parents[1]
HARNESS=r'''
#include "audio_processor.h"
#include <fstream>
#include <vector>
#include <string>
#include <cstdlib>
int main(int argc,char **argv) {
  if(argc!=5) return 1;
  std::ifstream in(argv[2],std::ios::binary);
  std::ofstream out(argv[3],std::ios::binary);
  std::string mode(argv[1]);size_t block=std::strtoul(argv[4],nullptr,10);
  if(!in || !out || !block) return 2;
  if(mode=="eq" || mode=="transient") {
    CausalAudioFilter f;f.reset();float x;
    while(in.read(reinterpret_cast<char*>(&x),4)) {
      float y=mode=="eq" ? f.equalize(x) : f.suppressTransient(x);
      out.write(reinterpret_cast<char*>(&y),4);
    }
    return 0;
  }
  std::vector<int32_t> input;int32_t value;
  while(in.read(reinterpret_cast<char*>(&value),4)) input.push_back(value);
  AudioProcessor f;f.reset();
  for(size_t a=0;a<input.size();a+=block) {
    size_t n=std::min(block,input.size()-a);
    std::vector<int32_t> output(n+2,123456789);
    f.convertToPcm24(input.data()+a,n,output.data()+1,n);
    if(output.front()!=123456789 || output.back()!=123456789) return 3;
    out.write(reinterpret_cast<char*>(output.data()+1),n*4);
  }
  // A zero-capacity/null call must not write anything or touch memory.
  int32_t guard=123456789;f.convertToPcm24(nullptr,1,&guard,1);
  f.convertToPcm24(input.data(),input.size(),&guard,0);
  if(guard!=123456789) return 4;
  return 0;
}
'''

def main():
    p=argparse.ArgumentParser();p.add_argument('--baseline',type=Path);p.add_argument('--work',type=Path);args=p.parse_args()
    work=args.work or Path(tempfile.mkdtemp(prefix='singlemic-causal-host-'));work.mkdir(parents=True,exist_ok=True)
    compiler=shutil.which('g++') or r'C:\mingw64\bin\g++.exe'
    stub=work/'stubs';(stub/'driver').mkdir(parents=True,exist_ok=True);(stub/'freertos').mkdir(exist_ok=True)
    (stub/'driver/i2s.h').write_text('#pragma once\ntypedef int i2s_port_t;\nconstexpr int I2S_NUM_1=1;\n')
    (stub/'freertos/FreeRTOS.h').write_text('#pragma once\nusing UBaseType_t=unsigned; using BaseType_t=int;\n')
    checks=[];executables={}
    for mode in range(5):
        target=work/f'mode{mode}';target.mkdir(exist_ok=True)
        for name in ['cfg.h','audio_processor.h','audio_processor.cpp','causal_audio_filter.h','causal_audio_filter.cpp','causal_fir_coefficients.h','tonal_v4_filter.h','tonal_v4_coefficients.h']:shutil.copy2(ROOT/name,target/name)
        # This suite checks the pre-v4 EQ and its legacy bypass contract.
        # The default enabled v4 stage and full integration have a separate suite.
        cfg=(target/'cfg.h').read_text(encoding='utf8').replace('#define SINGLEMIC_ENABLE_TONAL_V4 1','#define SINGLEMIC_ENABLE_TONAL_V4 0')
        (target/'cfg.h').write_text(cfg,encoding='utf8')
        if mode==0:
            cfg=(target/'cfg.h').read_text(encoding='utf8').replace('constexpr bool ENABLE_MOVING_AVERAGE = false;','constexpr bool ENABLE_MOVING_AVERAGE = true;')
            (target/'cfg.h').write_text(cfg,encoding='utf8')
        (target/'host.cpp').write_text(HARNESS,encoding='utf8');exe=target/'host.exe'
        subprocess.run([compiler,'-std=c++11','-Os',f'-DSINGLEMIC_CAUSAL_EQ_MODE={mode}',f'-I{stub}',str(target/'audio_processor.cpp'),str(target/'causal_audio_filter.cpp'),str(target/'host.cpp'),'-o',str(exe)],check=True,capture_output=True)
        executables[mode]=exe
    def run(exe,operation,x,block=76):
        x.tofile(work/'input.bin');subprocess.run([str(exe),operation,str(work/'input.bin'),str(work/'output.bin'),str(block)],check=True)
        return np.fromfile(work/'output.bin',dtype=x.dtype)
    rng=np.random.default_rng(20261130)
    x=rng.normal(0,.01,20000).astype('<f4');x[5000]=.7
    coeff=design(settings());modes={1:sections(settings()),2:coeff['kMinimum257'],3:coeff['kMinimum513'],4:coeff['kLinear513']}
    for mode,coefficients in modes.items():
        a=run(executables[mode],'eq',x)
        b=signal.sosfilt(coefficients,x.astype(float)) if mode==1 else signal.lfilter(coefficients,[1],x.astype(float))
        relative=float(np.linalg.norm(a-b)/np.linalg.norm(b));assert relative<3e-4,(mode,relative)
        checks.append({'mode':mode,'check':'actual_firmware_eq_vs_scipy','relative_rms_error':relative})
    raw=(rng.integers(-8388608,8388608,size=10000,dtype=np.int64)*256).astype('<i4')
    for mode,exe in executables.items():
        a=run(exe,'full',raw);assert len(a)==len(raw) and min(a)>=-8388608 and max(a)<=8388607
        for block in [1,37,256,1024]:assert np.array_equal(a,run(exe,'full',raw,block)),(mode,block)
        assert np.array_equal(a,run(exe,'full',raw)),(mode,'reset')
        changed=raw.copy();changed[1337:]=0;b=run(exe,'full',changed)
        assert np.array_equal(a[:1337],b[:1337])
        checks.append({'mode':mode,'check':'full_capture_path','block_invariant':True,'prefix_causal':True,'reset_deterministic':True,'pcm24_range_and_capacity_guards':True,'samples':len(a)})
    if args.baseline:
        old=args.baseline.resolve();code=HARNESS.replace('  if(mode=="eq" || mode=="transient") {','  /*').replace('  std::vector<int32_t> input;','  */\n  std::vector<int32_t> input;')
        (old/'host.cpp').write_text(code,encoding='utf8');exe=old/'host.exe'
        subprocess.run([compiler,'-std=c++11','-Os',f'-I{stub}',str(old/'audio_processor.cpp'),str(old/'host.cpp'),'-o',str(exe)],capture_output=True,check=True)
        a=run(exe,'full',raw);b=run(executables[0],'full',raw)
        assert np.array_equal(a,b),'Bypass+legacy MA is not bit-exact'
        checks.append({'check':'mode0_plus_old_ma_vs_original_firmware','pcm_bit_exact':True})
    # Enable the optional transient unit in an isolated test copy, never edit cfg.h.
    td=work/'transient';shutil.copytree(work/'mode1',td,dirs_exist_ok=True)
    cfg=(td/'cfg.h').read_text(encoding='utf8').replace('constexpr bool ENABLE_TRANSIENT_SUPPRESSION = false;','constexpr bool ENABLE_TRANSIENT_SUPPRESSION = true;')
    (td/'cfg.h').write_text(cfg,encoding='utf8');exe=td/'host.exe'
    subprocess.run([compiler,'-std=c++11','-Os',f'-I{stub}',str(td/'audio_processor.cpp'),str(td/'causal_audio_filter.cpp'),str(td/'host.cpp'),'-o',str(exe)],check=True,capture_output=True)
    impulse=np.zeros(8000,dtype='<f4');impulse[4000]=.5;y=run(exe,'transient',impulse)
    assert np.isfinite(y).all() and abs(y[4000])<abs(impulse[4000]);checks.append({'check':'optional_transient_impulse','peak_before':.5,'peak_after':float(y[4000])})
    # At a level below the absolute trigger floor, the signal bypasses bit-exactly.
    sine=(.001*np.sin(2*np.pi*3500*np.arange(8000)/16000)).astype('<f4');y=run(exe,'transient',sine)
    assert np.array_equal(y,sine);checks.append({'check':'optional_transient_inactive_bypass','pcm_float_bit_exact':True})
    # Verify stale FIR settings cannot silently compile into a different target.
    stale=work/'mode2/cfg.h';before=stale.read_text(encoding='utf8');stale.write_text(before.replace('CAUSAL_SHELF_HZ = 4500.0f','CAUSAL_SHELF_HZ = 4600.0f'),encoding='utf8')
    rejected=subprocess.run([compiler,'-std=c++11','-Os','-DSINGLEMIC_CAUSAL_EQ_MODE=2',f'-I{stub}','-c',str(work/'mode2/causal_audio_filter.cpp'),'-o',str(work/'stale.o')],capture_output=True)
    assert rejected.returncode!=0 and b'FIR parameters changed' in rejected.stderr
    stale.write_text(before,encoding='utf8');checks.append({'check':'stale_fir_coefficients_compile_rejected','pass':True})
    report={'status':'PASS','checks':checks,'work_directory':str(work)}
    (work/'host_validation.json').write_text(json.dumps(report,indent=2),encoding='utf8');print(json.dumps(report,indent=2))

if __name__=='__main__':main()
