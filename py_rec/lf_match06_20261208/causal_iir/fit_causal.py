"""Fit small, stable causal IIRs to the approved -18 dB offline FIR.

Run: python py_rec/lf_match06_20261208/causal_iir/fit_causal.py
No firmware writes. Analog pole/zero pairs are stable by construction;
all reported checks use float32-quantized SOS coefficients.
"""
from pathlib import Path
import hashlib
import json
import sys

import numpy as np
from scipy import signal, optimize
from scipy.io import wavfile
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager, ticker

OUT = Path(__file__).resolve().parent
PARENT = OUT.parent
ROOT = PARENT.parents[1]
FS = 16000
font_manager.fontManager.addfont('C:/Windows/Fonts/msyh.ttc')
plt.rcParams.update({'font.family': 'Microsoft YaHei', 'axes.unicode_minus': False, 'font.size': 11})


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def target(f):
    u = np.clip(np.log(np.maximum(f, 220)/220)/np.log(1000/220), 0, 1)
    return np.where(f >= 1000, 0, -18*(1+np.cos(np.pi*u))/2)


def coefficients(params, count):
    rows = []
    ratio = 10**((-18/count)/40)
    for pole_hz, qp, qz in np.array(params).reshape(count, 3):
        wp = 2*FS*np.tan(np.pi*pole_hz/FS)
        wz = wp*ratio
        b, a = signal.bilinear([1, wz/qz, wz*wz], [1, wp/qp, wp*wp], fs=FS)
        rows.append(np.r_[b, a])
    return np.array(rows)


def response(sos, f):
    return 20*np.log10(np.maximum(abs(signal.sosfreqz(sos, worN=f, fs=FS)[1]), 1e-20))


def main():
    source = ROOT/'py_rec/spp_capture_005.wav'
    reference = PARENT/'listening/05_LFminus18dB_HFkeep.wav'
    protected = [source, reference]+[p for p in (ROOT/'singlemic').iterdir() if p.is_file()]
    hashes = {str(p): sha(p) for p in protected}
    original_manifest = json.loads((PARENT/'manifest.json').read_text(encoding='utf8'))
    reference_taps = np.loadtxt(PARENT/'coefficients/05_LFminus18dB_HFkeep.csv', skiprows=1)
    gain_db = original_manifest['design']['shared_listening_gain_db_all_six_files']
    playback_gain = 10**(gain_db/20)
    fs, raw = wavfile.read(source)
    assert fs == FS and raw.dtype == np.int32
    x = raw.astype(float)/2147483648.0
    f = np.geomspace(20, 7900, 900)
    wanted = target(f)
    weights = np.where(f < 220, 2.0, np.where(f >= 1000, 6.0, 1.0))
    report = {'sample_rate': FS, 'target': '05_LFminus18dB_HFkeep.wav', 'fits': [],
              'shared_listening_gain_db': gain_db, 'firmware_changed': False}
    fitted = []
    for count in (2, 3):
        # Prototype starts at a Butterworth high-order shelving ratio.
        _, prototype_poles, _ = signal.butter(2*count, 1, analog=True, output='zpk')
        qvals = [1/(-2*p.real) for p in prototype_poles if p.imag > 0]
        ratio = 10**((-18/count)/40)
        initial = np.array([[470/np.sqrt(ratio), q, q] for q in qvals]).ravel()
        lower = np.tile([200, .3, .3], count)
        upper = np.tile([1800, 4, 4], count)
        def residual(v):
            current = response(coefficients(v, count), f)
            # Strongly penalize any boost; the target is cut-only.
            return np.r_[(current-wanted)*weights, 15*np.maximum(current, 0)]
        fit = optimize.least_squares(residual, initial, bounds=(lower, upper),
                                     max_nfev=1500, ftol=1e-10, xtol=1e-10, gtol=1e-10)
        sos = coefficients(fit.x, count).astype(np.float32)
        poles = np.concatenate([np.roots(s[3:].astype(float)) for s in sos])
        assert max(abs(poles)) < 1
        dense_f = np.geomspace(20, 7900, 8192)
        hd = response(sos, dense_f)
        actual_fir_db = 20*np.log10(np.maximum(abs(signal.freqz(reference_taps, worN=dense_f, fs=FS)[1]), 1e-20))
        error = hd-target(dense_f)
        hf = dense_f >= 1000
        # Process with the same float32 state precision as the current firmware.
        y = signal.sosfilt(sos, x.astype(np.float32))
        assert np.isfinite(y).all() and y.shape == x.shape
        # Check that packet/chunk boundaries do not change the causal result.
        state = np.zeros((count, 2), dtype=np.float32)
        chunks = []
        for i in range(0, len(x), 76):
            block, state = signal.sosfilt(sos, x[i:i+76].astype(np.float32), zi=state)
            chunks.append(block)
        assert np.array_equal(y, np.concatenate(chunks))
        prefix = x.copy(); prefix[len(prefix)//2:] = 0
        yprefix = signal.sosfilt(sos, prefix.astype(np.float32))
        assert np.array_equal(y[:len(y)//2], yprefix[:len(y)//2])
        name = f'05_LFminus18dB_causal_IIR{2*count}.wav'
        played = y.astype(float)*playback_gain
        assert np.max(abs(played)) < 1
        wavfile.write(OUT/name, FS, np.rint(played*2147483648).astype('<i4'))
        np.savetxt(OUT/f'IIR{2*count}_sos.csv', sos, delimiter=',', header='b0,b1,b2,a0,a1,a2', comments='')
        header = ['// Offline candidate only; not installed in firmware.',
                  '// Order per row: b0, b1, b2, a1, a2; a0=1.',
                  f'static constexpr float kLowShelfIIR{2*count}[{count}][5] = {{']
        for row in sos:
            header.append('  {'+', '.join(f'{float(v):.10e}f' for v in row[[0,1,2,4,5]])+'},')
        header.extend(['};', ''])
        (OUT/f'IIR{2*count}_coefficients.h').write_text('\n'.join(header), encoding='utf8')
        h = signal.sosfreqz(sos, worN=dense_f, fs=FS)[1]
        delay_ms = -np.gradient(np.unwrap(np.angle(h)), 2*np.pi*dense_f/FS)/FS*1000
        summary = {'audio_filename': name, 'order': 2*count, 'biquads': count,
                   'max_pole_radius': float(max(abs(poles))),
                   'max_response_error_db_20_7900': float(np.max(abs(error))),
                   'max_response_error_vs_actual_fir_db': float(np.max(abs(hd-actual_fir_db))),
                   'rms_response_error_db_log_frequency': float(np.sqrt(np.mean(error**2))),
                   'max_abs_highband_gain_db_1000_7900': float(np.max(abs(hd[hf]))),
                   'group_delay_ms_min_max_80_1000': [float(np.min(delay_ms[(dense_f >= 80)&(dense_f <= 1000)])), float(np.max(delay_ms[(dense_f >= 80)&(dense_f <= 1000)]))],
                   'packet_boundary_invariant': True, 'causal_prefix_check': True,
                   'extra_state_bytes_float32': count*2*4, 'multiply_ops_per_second': count*5*FS,
                   'sos_float32': sos.tolist()}
        report['fits'].append(summary)
        fitted.append((name, sos, summary))
    fig, axes = plt.subplots(2, 1, figsize=(13, 10), layout='constrained')
    axes[0].semilogx(dense_f, target(dense_f), 'k--', lw=2, label='05_LFminus18dB_HFkeep.wav（目标）')
    for name, sos, summary in fitted:
        r = response(sos, dense_f)
        axes[0].semilogx(dense_f, r, lw=1.5, label=name)
        axes[1].semilogx(dense_f, r-target(dense_f), label=name)
    for ax in axes:
        ax.set_xlim(20, 7900); ax.set_xticks([20,50,100,220,500,1000,2000,4000,7900])
        ax.xaxis.set_major_formatter(ticker.ScalarFormatter())
        ax.set_xlabel('频率 / Hz'); ax.grid(alpha=.2); ax.legend(fontsize=10)
    axes[0].set(title='原 −18 dB 试听方案与因果 IIR 拟合', ylabel='追加滤波增益 / dB')
    axes[1].set(title='因果 IIR 相对目标的幅频误差', ylabel='误差 / dB')
    fig.savefig(OUT/'causal_iir_response_comparison.png', dpi=150); plt.close(fig)
    assert hashes == {str(p): sha(p) for p in protected}
    report['protected_files_unchanged'] = True
    (OUT/'fit_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
