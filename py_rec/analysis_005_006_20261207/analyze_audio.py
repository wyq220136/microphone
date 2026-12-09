"""Reproducible diagnostics for the two already-filtered microphone captures.

No firmware or source WAV is changed. Activity is an energy heuristic, not VAD.
Spectral ratios are descriptive, not an identified acoustic transfer function.
"""
from pathlib import Path
import csv
import hashlib
import json
import re
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np
from scipy import signal
from scipy.io import wavfile
from scipy.ndimage import median_filter

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
sys.path.insert(0, str(ROOT / 'singlemic/tools'))
from generate_causal_fir import settings, sections, peak, shelf

FS = 16000
NFFT = 1024
HOP = 160
BANDS = [(20, 80), (80, 150), (150, 300), (300, 700),
         (700, 1500), (1500, 3000), (3000, 4500), (4500, 6000), (6000, 7900)]
font_manager.fontManager.addfont('C:/Windows/Fonts/msyh.ttc')
plt.rcParams.update({'font.family': 'Microsoft YaHei', 'axes.unicode_minus': False,
                     'figure.dpi': 150, 'font.size': 10})


def db(x):
    return 10 * np.log10(np.maximum(x, 1e-30))


def runs(mask):
    change = np.diff(np.r_[False, mask, False].astype(int))
    return list(zip(np.flatnonzero(change == 1), np.flatnonzero(change == -1)))


def bandpower(p, f, lo, hi):
    return np.sum(p[..., (f >= lo) & (f < hi)], axis=-1) * (f[1]-f[0])


def analyze(number):
    path = ROOT / f'py_rec/spp_capture_{number:03}.wav'
    fs, raw = wavfile.read(path)
    assert fs == FS and raw.ndim == 1 and raw.dtype == np.int32
    x = raw.astype(float) / 2147483648.0
    frames = np.lib.stride_tricks.sliding_window_view(x, NFFT)[::HOP]
    window = signal.windows.hann(NFFT, sym=False)
    spec = np.fft.rfft((frames - frames.mean(axis=1, keepdims=True))*window, axis=1)
    p = np.abs(spec)**2 / (FS*np.sum(window**2))
    p[:, 1:-1] *= 2
    f = np.fft.rfftfreq(NFFT, 1/FS)
    t = (np.arange(len(frames))*HOP + NFFT/2)/FS
    core = (t > .3) & (t < len(x)/FS-.3)
    mid_db = db(bandpower(p, f, 300, 3400))
    noise20 = float(np.percentile(mid_db[core], 20))
    threshold = max(noise20+10, float(np.percentile(mid_db[core], 95))-30)
    active = core & (mid_db > threshold)
    quiet = core & (mid_db <= noise20)
    assert active.sum() > 20
    mean_psd = p[active].mean(axis=0)
    reference_power = bandpower(mean_psd, f, 500, 1500)
    ratios = {}
    for lo, hi in BANDS:
        name = f'{lo}-{hi}'
        e = bandpower(p, f, lo, hi)
        ratios[name] = {
            'active_energy_percent_20_7900': float(100*bandpower(mean_psd, f, lo, hi)/bandpower(mean_psd, f, 20, 7900)),
            'active_power_dbfs': float(db(e[active].mean())),
            'relative_to_500_1500_db': float(db(e[active].mean()/reference_power)),
            'frame_p50_dbfs': float(np.percentile(db(e[active]), 50)),
            'frame_p95_dbfs': float(np.percentile(db(e[active]), 95)),
        }
    # Robust spectral shape: normalize each active frame by its mid-band energy.
    ref_frames = bandpower(p, f, 500, 1500)
    normalized_frame_db = db(p[active]/np.maximum(ref_frames[active, None], 1e-30))
    median_shape = np.median(normalized_frame_db, axis=0)
    # Peak candidates include 1 ms RMS and single-sample discontinuities.
    sample_energy = np.convolve(x*x, np.ones(16)/16, mode='same')
    peaks, _ = signal.find_peaks(sample_energy, distance=int(.15*FS))
    peaks = peaks[np.argsort(sample_energy[peaks])[-12:]][::-1]
    events = []
    for idx in peaks:
        a, b = max(0, idx-512), min(len(x), idx+512)
        ef, ep = signal.periodogram(x[a:b], fs=FS, nfft=2048)
        events.append({'time_s': float(idx/FS), 'from_end_ms': float((len(x)-idx)/16),
                       'rms_1ms_dbfs': float(db(sample_energy[idx])),
                       'peak_dbfs_64ms': float(db(np.max(x[a:b]**2))),
                       'energy_below_300_percent': float(100*bandpower(ep, ef, 20, 300)/max(bandpower(ep, ef, 20, 7900), 1e-30))})
    zero_runs = [{'start_s': float(a/FS), 'duration_ms': float((b-a)/16), 'samples': int(b-a)}
                 for a, b in runs(raw == 0) if b-a >= 76]
    raw_rms = np.sqrt(np.mean(x*x))
    active_rms = np.sqrt(np.mean(frames[active]**2))
    jump = np.diff(x)
    big = np.argsort(abs(jump))[-8:][::-1]
    metrics = {
        'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
        'sample_rate': fs, 'samples': len(x), 'duration_s': len(x)/FS,
        'pcm_container_bits': 32, 'pcm_low_byte_zero': bool(np.all(raw % 256 == 0)),
        'rms_dbfs': float(20*np.log10(raw_rms)), 'peak_dbfs': float(db(np.max(x*x))),
        'peak_time_s': float(np.argmax(abs(x))/FS),
        'active_frame_rms_dbfs': float(20*np.log10(active_rms)),
        'active_crest_db': float(db(np.max(frames[active]**2)/active_rms**2)),
        'activity_threshold_midband_dbfs': threshold, 'quiet20_midband_dbfs': noise20,
        'active_seconds_overlapping_frames': float(active.sum()*HOP/FS),
        'active_fraction': float(active.sum()/core.sum()),
        'exact_fullscale_rail_samples': int(np.count_nonzero((raw == -2147483648) | (raw == 2147483392))),
        'zero_runs_at_least_76_samples': zero_runs, 'bands': ratios,
        'largest_1ms_energy_events': events,
        'largest_adjacent_steps': [{'time_s': float((i+1)/FS), 'step_dbfs': float(db(jump[i]**2)),
                                   'sample_before': float(x[i]), 'sample_after': float(x[i+1])} for i in big],
    }
    frame_rows = [{'time_s': float(ti), 'active': int(ac), 'midband_dbfs': float(md),
                   **{f'{lo}_{hi}_dbfs': float(db(bandpower(pi, f, lo, hi))) for lo, hi in BANDS}}
                  for ti, ac, md, pi in zip(t, active, mid_db, p)]
    with (OUT / f'frames_{number:02}.csv').open('w', encoding='utf-8-sig', newline='') as fd:
        writer = csv.DictWriter(fd, fieldnames=frame_rows[0].keys())
        writer.writeheader(); writer.writerows(frame_rows)
    return {'x': x, 'f': f, 't': t, 'p': p, 'active': active, 'quiet': quiet,
            'mean': mean_psd, 'median_shape': median_shape, 'metrics': metrics}


def current_chain():
    text = (ROOT/'singlemic/audio_processor.cpp').read_text(encoding='utf8')
    block = text.split('static constexpr float sos[EQ_SECTION_COUNT][5] = {')[1].split('\n  };')[0]
    coefficients = [float(v) for v in re.findall(r'([-+0-9.]+)f', block)]
    assert len(coefficients) == 25
    cavity = np.array(coefficients).reshape(5, 5)
    cavity = np.column_stack([cavity[:, :3], np.ones(5), cavity[:, 3:]])
    # Same nonstandard Hz-half-gain-bandwidth PEQ used by actual firmware.
    fc, bw, gain = 500, 300, -10
    w = 2*np.pi*fc/FS; alpha = np.tan(np.pi*bw/FS); a = 10**(gain/40)
    peq = np.array([1+alpha*a, -2*np.cos(w), 1-alpha*a,
                    1+alpha/a, -2*np.cos(w), 1-alpha/a])/(1+alpha/a)
    chain = np.vstack([cavity, peq, sections(settings())])
    return chain


def main():
    data = {n: analyze(n) for n in (5, 6)}
    f = data[5]['f']
    colors = {5: '#b64e3d', 6: '#246b8e'}
    fig, axes = plt.subplots(3, 2, figsize=(14, 12), constrained_layout=True)
    for col, n in enumerate((5, 6)):
        d = data[n]; x = d['x']
        axes[0, col].plot(np.arange(len(x))[::8]/FS, x[::8], color=colors[n], lw=.5)
        axes[0, col].set(title=f'{n:02}：'+('嘴贴腔体' if n == 5 else '未贴嘴，干净参考'), xlabel='时间 / s', ylabel='幅度 / 满幅')
        # Both spectrograms use the same absolute dB scale.
        im = axes[1, col].pcolormesh(d['t'], f, db(d['p'].T), shading='auto', cmap='magma', vmin=-130, vmax=-55, rasterized=True)
        axes[1, col].set(xlabel='时间 / s', ylabel='频率 / Hz', ylim=(0, 8000))
    fig.colorbar(im, ax=axes[1, :], label='功率谱密度 / dBFS/Hz')
    for n, d in data.items():
        axes[2, 0].semilogx(f[1:], db(d['mean'][1:]), color=colors[n], label=f'{n:02} 活跃帧平均')
        ref = bandpower(d['mean'], f, 500, 1500)
        axes[2, 1].semilogx(f[1:], db(d['mean'][1:]/ref), color=colors[n], label=f'{n:02}，500–1500 Hz 对齐')
    for ax in axes[2]:
        ax.set(xlim=(50, 7900), xlabel='频率 / Hz', ylabel='功率谱密度 / dB'); ax.grid(alpha=.2); ax.legend()
    axes[2, 0].set_title('实际电平：不能把录音距离带来的音量差当频响差')
    axes[2, 1].set_title('相对频谱：语句相同，未做逐音素对齐')
    fig.savefig(OUT/'overview.png'); plt.close(fig)

    chain = current_chain()
    frequencies = np.geomspace(20, 7900, 2048)
    _, h = signal.sosfreqz(chain, worN=frequencies, fs=FS)
    # Structural proposal is a fresh-raw-input alternative, NOT applied to these WAVs.
    proposal = np.vstack([signal.butter(2, 80, btype='highpass', fs=FS, output='sos'),
                          peak(180, 1.5, -3), peak(500, 1.2, -3),
                          peak(2000, .8, 1.5), shelf(3500, 3),
                          signal.butter(2, 6500, fs=FS, output='sos')])
    _, hp = signal.sosfreqz(proposal, worN=frequencies, fs=FS)
    # DC blocker response from the actual fixed-point recurrence, float approximation.
    z = np.exp(-2j*np.pi*frequencies/FS)
    dc = (1-z)/(1-(1-1/256)*z)
    gains = db(abs(h*dc)**2)
    alternative = db(abs(hp*dc)**2)
    fig, axes = plt.subplots(2, 1, figsize=(12, 9), constrained_layout=True)
    axes[0].semilogx(frequencies, gains, color='#b64e3d', label='当前 11 节 EQ（不含固定 −21 dB）')
    axes[0].semilogx(frequencies, alternative, color='#246b8e', label='结构简化候选：6 节（不含预衰减）')
    axes[0].set(xlim=(30, 7900), ylim=(-45, 18), xlabel='频率 / Hz', ylabel='增益 / dB', title='完整级联频响：包括原腔体 EQ，非只看新增搁架')
    axes[0].legend(); axes[0].grid(alpha=.2)
    for n, d in data.items():
        axes[1].semilogx(f[1:], median_filter(d['median_shape'][1:], size=9), color=colors[n], label=f'{n:02} 每帧中频对齐后取中位数')
    axes[1].set(xlim=(50, 7900), xlabel='频率 / Hz', ylabel='相对谱密度 / dB', title='稳健检查：减少少数大幅度事件主导整段平均的影响')
    axes[1].legend(); axes[1].grid(alpha=.2)
    fig.savefig(OUT/'filter_response.png'); plt.close(fig)
    table = []
    for hz in [50, 80, 100, 150, 180, 300, 500, 700, 1000, 1500, 2000, 3000, 4500, 6000, 7000]:
        table.append({'frequency_hz': hz, 'current_eq_db_excluding_pregain': float(np.interp(hz, frequencies, gains)),
                      'proposed_eq_db_excluding_pregain': float(np.interp(hz, frequencies, alternative))})
    comparison = {}
    for key in data[5]['metrics']['bands']:
        comparison[key] = data[5]['metrics']['bands'][key]['relative_to_500_1500_db']-data[6]['metrics']['bands'][key]['relative_to_500_1500_db']
    report = {'files': {str(n): d['metrics'] for n, d in data.items()},
              'band_difference_05_minus_06_after_midband_alignment_db': comparison,
              'current_chain_sections': len(chain), 'filter_response': table,
              'methods': {'frame_samples': NFFT, 'hop_samples': HOP, 'window': 'periodic Hann',
                          'activity': '300–3400 Hz energy > max(core q20 + 10 dB, core q95 - 30 dB); exclude first/last 0.3 s',
                          'comparison_reference_hz': [500, 1500],
                          'limitations': ['Already-filtered recordings, no pre-EQ ground truth.',
                                         'Same content but not time/phoneme aligned. No transfer-function identification.',
                                         'Energy activity is not validated VAD; quiet frames do not constitute calibrated noise/SNR.',
                                         'Candidate filter parameters are trial settings, not perceptually validated improvements.']}}
    (OUT/'metrics.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    with (OUT/'spectra.csv').open('w', encoding='utf-8-sig', newline='') as fd:
        writer=csv.writer(fd); writer.writerow(['hz', '05_active_psd', '06_active_psd', '05_normalized_median_db', '06_normalized_median_db'])
        writer.writerows(zip(f, data[5]['mean'], data[6]['mean'], data[5]['median_shape'], data[6]['median_shape']))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
