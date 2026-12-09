"""Offline PEQ replacement trials for already-processed 005/006 captures.

Run: python py_rec/peq_trial_005_006_20261207/process_peq.py
Requires numpy/scipy; never edits firmware or source recordings.
The source already contains the old 180 Hz, Q=2, -6 dB PEQ. Apply
H_new/H_old, not another full PEQ or the full firmware chain. This models
the linear change apart from existing PCM quantization and initial state.
"""
from pathlib import Path
import hashlib
import html
import json
import shutil

import numpy as np
from scipy import signal
from scipy.io import wavfile

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
OLD = {'center_hz': 180.0, 'q': 2.0, 'gain_db': -6.0}
VARIANTS = {
    '180Hz_Q1_minus6dB': {'center_hz': 180.0, 'q': 1.0, 'gain_db': -6.0},
    '180Hz_Q1_minus9dB': {'center_hz': 180.0, 'q': 1.0, 'gain_db': -9.0},
    '200Hz_Q1_minus6dB': {'center_hz': 200.0, 'q': 1.0, 'gain_db': -6.0},
    '200Hz_Q1_minus9dB': {'center_hz': 200.0, 'q': 1.0, 'gain_db': -9.0},
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def peq(fs, center_hz, q, gain_db):
    a = 10**(gain_db/40)
    w = 2*np.pi*center_hz/fs
    alpha = np.sin(w)/(2*q)
    v = np.array([1+alpha*a, -2*np.cos(w), 1-alpha*a,
                  1+alpha/a, -2*np.cos(w), 1-alpha/a])
    return v/v[3]


def inverse_sos(s):
    inverse = np.r_[s[3:], s[:3]]
    return inverse/inverse[3]


def db_amplitude(x):
    return float(20*np.log10(max(float(x), 1e-30)))


def write_pcm32(path, samples, fs):
    assert np.isfinite(samples).all()
    assert np.max(abs(samples)) < 1, 'Refuse clipping rather than silently limit'
    values = np.rint(samples*2147483648.0)
    assert values.min() >= -2147483648 and values.max() <= 2147483647
    wavfile.write(path, fs, values.astype('<i4'))


def validate_delta(old, new, delta, fs):
    for s in delta:
        assert np.max(abs(np.roots(s[3:]))) < 1
    freq = np.linspace(0, fs/2, 8193)
    _, ho = signal.sosfreqz(old[None, :], worN=freq, fs=fs)
    _, hn = signal.sosfreqz(new[None, :], worN=freq, fs=fs)
    _, hd = signal.sosfreqz(delta, worN=freq, fs=fs)
    error = float(np.max(abs(ho*hd-hn)))
    assert error < 1e-10, error
    # A synthetic signal passed through old + delta must equal new directly.
    rng = np.random.default_rng(20261207)
    test = rng.normal(0, .01, fs*2)
    test[1000] += .3
    a = signal.sosfilt(delta, signal.sosfilt(old[None, :], test))
    b = signal.sosfilt(new[None, :], test)
    relative_error = float(np.linalg.norm(a-b)/np.linalg.norm(b))
    assert relative_error < 1e-10, relative_error
    return {'max_complex_response_error': error, 'synthetic_relative_rms_error': relative_error}


def main():
    sources = [ROOT/f'py_rec/spp_capture_{n:03}.wav' for n in (5, 6)]
    protected = sources + [p for p in (ROOT/'singlemic').iterdir() if p.is_file()]
    before = {str(p): sha(p) for p in protected}
    for folder in ('original_level', 'listening'):
        (OUT/folder).mkdir(parents=True, exist_ok=True)
    manifest = {'old_peq': OLD, 'replacement_variants': VARIANTS,
                'method': 'Causal SOS cascade H_new/H_old on already-filtered source recordings.',
                'source_and_firmware_hashes_before': before, 'sources': [], 'validation': {}}
    sections = []
    response_rows = []
    for source in sources:
        number = int(source.stem[-3:])
        fs, raw = wavfile.read(source)
        assert fs == 16000 and raw.dtype == np.int32 and raw.ndim == 1
        x = raw.astype(np.float64)/2147483648.0
        old = peq(fs, **OLD)
        versions = {'baseline': x}
        for name, params in VARIANTS.items():
            new = peq(fs, **params)
            delta = np.vstack([inverse_sos(old), new])
            if name not in manifest['validation']:
                manifest['validation'][name] = validate_delta(old, new, delta, fs)
                manifest['validation'][name]['delta_sos'] = delta.tolist()
                freq = np.array([80., 100., 150., 180., 200., 250., 300., 500., 1000., 4000.])
                _, h = signal.sosfreqz(delta, worN=freq, fs=fs)
                response_rows.append({'variant': name, 'frequencies_hz': freq.tolist(),
                                      'change_from_source_db': (20*np.log10(abs(h))).tolist()})
            y = signal.sosfilt(delta, x)
            assert len(y) == len(x) and np.isfinite(y).all()
            versions[name] = y
        # One constant for every version of one source, including its baseline.
        # No per-variant RMS/LUFS matching, compression, fades or transient edits.
        max_peak = max(float(np.max(abs(v))) for v in versions.values())
        playback_db = -1.0-db_amplitude(max_peak)
        gain = 10**(playback_db/20)
        source_info = {'source': str(source), 'sha256': before[str(source)],
                       'sample_rate': fs, 'samples': len(x),
                       'duration_s': len(x)/fs, 'shared_playback_gain_db': playback_db,
                       'versions': []}
        players = []
        for name, y in versions.items():
            filename = f'{number:02}_{name}.wav'
            original_path = OUT/'original_level'/filename
            if name == 'baseline':
                shutil.copy2(source, original_path)
                assert sha(original_path) == before[str(source)]
                label = '原录音对照：180 Hz / Q2 / −6 dB'
            else:
                write_pcm32(original_path, y, fs)
                p = VARIANTS[name]
                label = f"{p['center_hz']:.0f} Hz / Q1 / {p['gain_db']:.0f} dB"
            write_pcm32(OUT/'listening'/filename, y*gain, fs)
            # Validate written WAVs and PCM quantization error.
            for path in (original_path, OUT/'listening'/filename):
                out_fs, output = wavfile.read(path)
                assert out_fs == fs and output.shape == raw.shape and output.dtype == np.int32
                assert not np.any((output == -2147483648) | (output == 2147483647))
            if name != 'baseline':
                _, check = wavfile.read(original_path)
                assert np.max(abs(check.astype(float)/2147483648-y)) <= 0.50001/2147483648
            source_info['versions'].append({'name': name, 'peak_original_level_dbfs': db_amplitude(np.max(abs(y))),
                                           'peak_listening_dbfs': db_amplitude(np.max(abs(y*gain)))})
            players.append(f'<article><b>{html.escape(label)}</b><audio controls preload="none" src="listening/{filename}"></audio>'
                           f'<a href="listening/{filename}">试听 WAV</a> · <a href="original_level/{filename}">原电平 WAV</a></article>')
        manifest['sources'].append(source_info)
        sections.append(f'<h2>{number:02}：'+('嘴贴腔体' if number == 5 else '未贴嘴参考')+
                        f'</h2><p>各版本共同播放增益 {playback_db:+.2f} dB；时长 {len(x)/fs:.2f} s。</p>'+
                        '<div class="grid">'+''.join(players)+'</div>')
    after = {str(p): sha(p) for p in protected}
    assert before == after, 'Source audio or firmware changed during processing'
    manifest['protected_files_unchanged'] = True
    manifest['response_changes'] = response_rows
    (OUT/'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf8')
    page = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>05 / 06 PEQ 试听对照</title><style>body{font:16px/1.7 "Microsoft YaHei",sans-serif;max-width:1100px;margin:36px auto;padding:0 24px;background:#f5f7f9;color:#203642}h1{font-size:28px}h2{margin-top:34px}.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}article{background:white;padding:18px;border:1px solid #d9e1e6;border-radius:10px}audio{display:block;width:100%;margin:14px 0}a{color:#23648b}.note{padding:18px;background:#e6eff5;border-radius:8px}@media(max-width:700px){.grid{grid-template-columns:1fr}}</style>
<h1>05 / 06：扩大低频 PEQ 覆盖范围</h1>
<p>仅上位机离线处理，未改固件、未覆盖原录音。保留中心 180 Hz 或移到 200 Hz，Q 从 2 降为 1，分别比较 −6 / −9 dB。</p>
<p class="note">录音中已有旧 PEQ（180 Hz / Q2 / −6 dB）。脚本施加 H新 / H旧 补偿，模拟替换旧级，避免重复串联。其他滤波、高频、起止脉冲均保持原录音的处理结果。旧链的量化和可能的上游失真不能被这种补偿完全撤销。</p>
<p>建议先听 05 原录音 → 180 Hz / Q1 / −6 dB → 180 Hz / Q1 / −9 dB，再比较 200 Hz 两版。06 用于判断同样补偿是否损失正常语音的厚度。每段各版本使用相同固定播放增益，没有逐版归一化；低频减少后整体变轻是正常现象。<b>−6 / −9 dB 是替换后该 PEQ 的中心增益，不是相对原录音再削减这么多。</b></p>
''' + ''.join(sections) + '''<p>original_level/ 保留处理后的原始电平；listening/ 使用同源统一播放增益。所有音频保留 16 kHz、单声道、32 位 PCM 容器和原采样点数。<a href="manifest.json">参数与校验</a> · <a href="process_peq.py">处理脚本</a>。</p></html>'''
    (OUT/'listen.html').write_text(page, encoding='utf8')
    print(json.dumps({'status': 'PASS', 'protected_files_unchanged': True,
                      'sources': manifest['sources'], 'output_directory': str(OUT)}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
