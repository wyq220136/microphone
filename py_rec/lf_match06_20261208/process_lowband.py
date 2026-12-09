"""Only lower capture 005's low band; capture 006 is an untouched target.

Run: python py_rec/lf_match06_20261208/process_lowband.py
Dependencies: numpy, scipy, matplotlib. No firmware or source WAV writes.
Offline symmetric FIR, delay-compensated by centered convolution. All target
responses are exactly 0 dB at >=1000 Hz; actual FIR passband error is measured.
"""
from pathlib import Path
import csv
import hashlib
import html
import json
import shutil

import numpy as np
from scipy import signal
from scipy.interpolate import PchipInterpolator
from scipy.io import wavfile
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager, ticker

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
FS = 16000
TAPS = 2049
NAMES = ['05_original.wav', '06_reference.wav', '05_LFminus18dB_HFkeep.wav',
         '05_LFminus24dB_HFkeep.wav', '05_LFminus30dB_HFkeep.wav', '05_LFmatch06_HFkeep.wav']
COLORS = ['#303b44', '#0072b2', '#d55e00', '#009e73', '#8b4bb2', '#c42c48']
STYLES = ['--', '-', '-.', '-', ':', '-']
LABELS = ['05 原音，嘴贴腔体', '06 原音，目标参考', '低频 −18 dB，高频保持',
          '低频 −24 dB，高频保持', '低频 −30 dB，高频保持', '按 06 宽频段差异补偿，高频保持']
font_manager.fontManager.addfont('C:/Windows/Fonts/msyh.ttc')
plt.rcParams.update({'font.family': 'Microsoft YaHei', 'axes.unicode_minus': False,
                     'font.size': 11, 'figure.dpi': 150})


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def adb(h):
    return 20*np.log10(np.maximum(abs(h), 1e-30))


def psd(x):
    return signal.welch(x, fs=FS, window='hann', nperseg=4096, noverlap=3072,
                        detrend='constant', scaling='density', average='mean')


def read_audio(path):
    fs, raw = wavfile.read(path)
    assert fs == FS and raw.dtype == np.int32 and raw.ndim == 1
    return raw, raw.astype(float)/2147483648.0


def write_audio(path, x):
    assert np.isfinite(x).all() and np.max(abs(x)) < 1
    integers = np.rint(x*2147483648.0)
    assert integers.min() >= -2147483648 and integers.max() <= 2147483647
    wavfile.write(path, FS, integers.astype('<i4'))
    fs, check = wavfile.read(path)
    assert fs == FS and len(check) == len(x)
    assert np.max(abs(check.astype(float)/2147483648-x)) <= .50001/2147483648


def integral(p, f, lo, hi):
    return float(p[(f >= lo) & (f < hi)].sum()*(f[1]-f[0]))


def axes_format(ax, low=False):
    ax.set_xscale('log')
    ax.set_xlim((40, 1000) if low else (20, 7900))
    ax.set_xticks([40, 60, 80, 100, 150, 200, 300, 500, 700, 1000] if low else [20, 50, 100, 200, 500, 1000, 2000, 4000, 7900])
    ax.xaxis.set_major_formatter(ticker.ScalarFormatter())
    ax.xaxis.set_minor_formatter(ticker.NullFormatter())
    ax.tick_params(axis='x', labelsize=9)
    ax.set_xlabel('频率 / Hz')
    ax.grid(alpha=.2)


def main():
    source5 = ROOT/'py_rec/spp_capture_005.wav'
    source6 = ROOT/'py_rec/spp_capture_006.wav'
    protected = [source5, source6]+[p for p in (ROOT/'singlemic').iterdir() if p.is_file()]
    initial_hashes = {str(p): sha(p) for p in protected}
    for folder in ['original_level', 'listening', 'figures/filter_response', 'figures/spectrum', 'coefficients']:
        (OUT/folder).mkdir(parents=True, exist_ok=True)
    raw5, x5 = read_audio(source5)
    raw6, x6 = read_audio(source6)
    f, p5 = psd(x5); _, p6 = psd(x6)

    # Estimate only broad power differences, not pitch/formant-specific inverses.
    match_band_defs = [(60, 220), (60, 220), (60, 220), (150, 300),
                       (220, 400), (400, 650), (650, 850), (750, 950)]
    match_f = np.array([20., 80., 150., 220., 320., 500., 700., 850., 1000., 8000.])
    differences = [float(10*np.log10(integral(p5, f, lo, hi)/integral(p6, f, lo, hi))) for lo, hi in match_band_defs]
    match_db = np.r_[-np.clip(differences, 0, 36), 0., 0.]
    match_interpolator = PchipInterpolator(np.log(match_f), match_db)
    design_f = np.linspace(0, FS/2, 32769)
    def target_response(name, frequencies):
        hz = np.asarray(frequencies)
        if 'LFmatch06' in name:
            gains = match_interpolator(np.log(np.clip(hz, 20, 8000)))
            return np.where(hz >= 1000, 0, np.minimum(gains, 0))
        if 'LFminus' in name:
            cut = int(name.split('LFminus')[1].split('dB')[0])
            u = np.clip(np.log(np.maximum(hz, 220)/220)/np.log(1000/220), 0, 1)
            return np.where(hz >= 1000, 0, -cut*(1+np.cos(np.pi*u))/2)
        return np.zeros_like(hz)

    outputs = {NAMES[0]: x5, NAMES[1]: x6}
    kernels = {}
    validation = {}
    response_f = np.geomspace(20, 7900, 8192)
    responses = {NAMES[0]: np.zeros_like(response_f), NAMES[1]: np.zeros_like(response_f)}
    for name in NAMES[2:]:
        desired = 10**(target_response(name, design_f)/20)
        kernel = signal.firwin2(TAPS, design_f, desired, nfreqs=65537, window=('kaiser', 8), fs=FS)
        assert np.max(abs(kernel-kernel[::-1])) < 1e-12
        # Centered output removes FIR's 1024 sample linear-phase delay. This is offline.
        y = signal.fftconvolve(x5, kernel, mode='same')
        assert y.shape == x5.shape and np.isfinite(y).all()
        kernels[name] = kernel
        outputs[name] = y
        _, h = signal.freqz(kernel, worN=response_f, fs=FS)
        response_db = adb(h)
        responses[name] = response_db
        high_error = float(np.max(abs(response_db[response_f >= 1000])))
        assert high_error < .01, (name, high_error)
        assert float(response_db.max()) < .01
        # Verify the actual convolution against a deterministic pure high-band tone.
        t = np.arange(FS*2)/FS
        tone = .01*np.sin(2*np.pi*3000*t)
        tone_after = signal.fftconvolve(tone, kernel, mode='same')
        interior = slice(TAPS, -TAPS)
        tone_error = float(np.linalg.norm(tone_after[interior]-tone[interior])/np.linalg.norm(tone[interior]))
        assert tone_error < 1e-4
        validation[name] = {'fir_taps': TAPS, 'compensated_linear_phase_delay_samples': (TAPS-1)//2,
                            'max_abs_gain_error_db_1000_7900': high_error,
                            '3000Hz_tone_relative_rms_change': tone_error,
                            'target_gain_db_80_150_220_320_500_700_850_1000_2000': target_response(name, np.array([80, 150, 220, 320, 500, 700, 850, 1000, 2000])).tolist()}
        np.savetxt(OUT/'coefficients'/f'{Path(name).stem}.csv', kernel, header='fir_coefficient', comments='')

    # Same gain across ALL original and processed files, including target 006.
    # It preserves the absolute 05/06 comparison and every original high-band level.
    shared_gain_db = -1-adb(max(float(np.max(abs(x))) for x in outputs.values())).item()
    shared_gain = 10**(shared_gain_db/20)
    spectrum = {}
    entries = []
    band_comparison = []
    bands = [(40, 80), (80, 150), (150, 300), (300, 500), (500, 800), (800, 1000), (1000, 2000), (2000, 4000), (4000, 7900)]
    for name, color, style, label in zip(NAMES, COLORS, STYLES, LABELS):
        x = outputs[name]
        if name == NAMES[0]:
            shutil.copy2(source5, OUT/'original_level'/name)
        elif name == NAMES[1]:
            shutil.copy2(source6, OUT/'original_level'/name)
        else:
            write_audio(OUT/'original_level'/name, x)
        write_audio(OUT/'listening'/name, x*shared_gain)
        # Analyze written PCM, so every curve describes its named file.
        _, actual = read_audio(OUT/'original_level'/name)
        fspec, power = psd(actual)
        spectrum[name] = (fspec, power)
        for lo, hi in bands:
            band_comparison.append({'audio_filename': name, 'band_hz': f'{lo}-{hi}',
                                    'power_dbfs': float(10*np.log10(max(integral(power, fspec, lo, hi), 1e-30))),
                                    'difference_from_06_reference_db': float(10*np.log10(max(integral(power, fspec, lo, hi), 1e-30)/integral(p6, f, lo, hi)))})
        stem = Path(name).stem
        image_path = f'figures/filter_response/{stem}.png'
        fig, axes = plt.subplots(1, 2, figsize=(15, 6))
        fig.subplots_adjust(left=.065, right=.98, top=.79, bottom=.15, wspace=.17)
        fig.suptitle(name, fontsize=19, color=color, weight='bold')
        fig.text(.5, .88, label+'；本图为追加处理的幅频响应，未再运行固件 EQ，未计统一试听增益。', ha='center', fontsize=11)
        for i, ax in enumerate(axes):
            ax.plot(response_f, responses[name], color=color, ls=style, lw=2.2, label=name)
            if name in kernels:
                ax.plot(response_f, target_response(name, response_f), color='#777777', ls='--', lw=.8, label='设计目标')
            axes_format(ax, low=i == 1)
            ax.set_ylim(-38, 2)
            ax.set_ylabel('增益 / dB')
            ax.set_title('全频段：1 kHz 以上保持 0 dB' if i == 0 else '低频细节')
            ax.legend(loc='lower right', fontsize=9)
        fig.savefig(OUT/image_path); plt.close(fig)
        with (OUT/'figures/filter_response'/f'{stem}.csv').open('w', encoding='utf-8-sig', newline='') as fd:
            writer = csv.writer(fd); writer.writerow(['frequency_hz', 'actual_fir_gain_db', 'target_gain_db'])
            writer.writerows(zip(response_f, responses[name], target_response(name, response_f)))
        entry = {'audio_filename': name, 'description': label, 'color': color, 'linestyle': style,
                 'response_image': image_path, 'legend': name, 'samples': len(x), 'duration_s': len(x)/FS,
                 'original_level_peak_dbfs': float(adb(np.max(abs(x)))),
                 'validation': validation.get(name, {'identity': True})}
        entries.append(entry)

    # One spectrum plot contains 05 original, untouched 06 target, and every trial.
    fig, axes = plt.subplots(1, 2, figsize=(20, 10))
    fig.subplots_adjust(left=.06, right=.985, top=.84, bottom=.27, wspace=.17)
    for name, color, style in zip(NAMES, COLORS, STYLES):
        frequency, power = spectrum[name]
        for ax in axes:
            ax.plot(frequency[1:], 10*np.log10(np.maximum(power[1:], 1e-30)), color=color, ls=style,
                    lw=2 if name in (NAMES[0], NAMES[1], NAMES[-1]) else 1.5, label=name)
    for i, ax in enumerate(axes):
        axes_format(ax, low=i == 1)
        ax.set_ylabel('功率谱密度 / dBFS/Hz')
        ax.set_ylim((-165, -48) if i == 0 else (-133, -48))
        ax.set_title('全频段：05 的高频曲线保持重合，06 为独立目标' if i == 0 else '低频细节：05 原音、四种低频补偿、06 原音共同对照', fontsize=12)
    fig.suptitle('只降低 05 的低频，以 06 原音为目标；高频保持\n图例使用完整 WAV 文件名，未单独归一化任何一条频谱', fontsize=20, weight='bold')
    fig.legend(*axes[0].get_legend_handles_labels(), loc='lower center', bbox_to_anchor=(.5, .055), ncol=2, fontsize=12)
    fig.text(.5, .015, '读取 original_level 实际音频；整段 Welch PSD，4096 点 Hann 窗、3072 点重叠。', ha='center')
    spectrum_image = 'figures/spectrum/all_methods_vs06_spectrum.png'
    fig.savefig(OUT/spectrum_image); plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(18, 8))
    fig.subplots_adjust(left=.065, right=.98, top=.85, bottom=.28, wspace=.17)
    for name, color, style in zip(NAMES, COLORS, STYLES):
        for ax in axes:
            ax.plot(response_f, responses[name], color=color, ls=style, label=name, lw=1.8)
    for i, ax in enumerate(axes):
        axes_format(ax, low=i == 1); ax.set_ylim(-38, 2); ax.set_ylabel('追加滤波增益 / dB')
    fig.suptitle('各音频对应的追加滤波器频率响应；05、06 原音均为 0 dB 对照', fontsize=17, weight='bold')
    fig.legend(*axes[0].get_legend_handles_labels(), loc='lower center', bbox_to_anchor=(.5, .035), ncol=2, fontsize=11)
    response_image = 'figures/filter_response/all_methods_frequency_response.png'
    fig.savefig(OUT/response_image); plt.close(fig)

    # Check measured high-band power, in addition to the FIR's theoretical response.
    for name in NAMES[2:]:
        for lo, hi in [(1000, 2000), (2000, 4000), (4000, 7900)]:
            measured_change = float(10*np.log10(integral(spectrum[name][1], f, lo, hi)/integral(p5, f, lo, hi)))
            assert abs(measured_change) < .02, (name, lo, hi, measured_change)
            validation[name][f'measured_power_change_db_{lo}_{hi}'] = measured_change
    with (OUT/'band_comparison.csv').open('w', encoding='utf-8-sig', newline='') as fd:
        writer = csv.DictWriter(fd, fieldnames=band_comparison[0].keys()); writer.writeheader(); writer.writerows(band_comparison)
    with (OUT/'figures/spectrum/all_methods_vs06_spectrum.csv').open('w', encoding='utf-8-sig', newline='') as fd:
        writer = csv.writer(fd); writer.writerow(['frequency_hz', *NAMES])
        writer.writerows(zip(f, *[10*np.log10(np.maximum(spectrum[n][1], 1e-30)) for n in NAMES]))
    assert initial_hashes == {str(p): sha(p) for p in protected}
    assert sha(OUT/'original_level'/NAMES[0]) == sha(source5)
    assert sha(OUT/'original_level'/NAMES[1]) == sha(source6)
    manifest = {'source_hashes_and_firmware': initial_hashes, 'source_and_firmware_unchanged': True,
                'design': {'method': 'Offline symmetric Kaiser-window FIR, centered convolution', 'taps': TAPS,
                           'delay_compensated_samples': (TAPS-1)//2, 'shared_listening_gain_db_all_six_files': shared_gain_db,
                           'fixed_shelf_flat_below_hz': 220, 'transition_end_hz': 1000, 'transition_shape': 'raised cosine in log frequency, interpolated in dB',
                           'reference_fit_anchor_hz': match_f.tolist(), 'reference_fit_anchor_gain_db': match_db.tolist(),
                           'reference_fit_bands_hz': match_band_defs, 'reference_fit_method': 'Nonpositive broad-band 05/06 whole-recording power differences; PCHIP in log frequency; no narrow spectral inversion'},
                'files': entries, 'spectrum_image': spectrum_image, 'response_comparison_image': response_image,
                'limitations': ['The utterances have different timing and fundamental frequencies; 06 is a target for broad tonal balance, not a sample-aligned ground truth.',
                                'Only 05 below 1 kHz is changed. Differences from 06 above 1 kHz are intentionally retained.',
                                'Offline delay-compensated FIR is not a real-time firmware implementation. Existing transients are not removed.']}
    (OUT/'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf8')
    cards = []
    for entry in entries:
        name = entry['audio_filename']
        params_note = '原音对照；没有滤波。' if name in NAMES[:2] else ('参考 06 的宽频段能量差，仅削减低频。' if 'match06' in name else '≤220 Hz 为标称削减量，220–1000 Hz 平滑恢复到 0 dB。')
        cards.append(f'<article style="border-top:5px solid {entry["color"]}"><h3 style="color:{entry["color"]}">{html.escape(name)}</h3>'
                     f'<p>{entry["description"]}。{params_note}</p><audio controls preload="none" src="listening/{name}"></audio>'
                     f'<p><a href="listening/{name}">试听 WAV</a> · <a href="original_level/{name}">原电平 WAV</a> · '
                     f'<a href="{entry["response_image"]}">同名频响图</a></p>'
                     f'<a href="{entry["response_image"]}"><img src="{entry["response_image"]}" alt="{name} 的频率响应"></a></article>')
    band_rows = ''
    for name in NAMES:
        values = [next(v for v in band_comparison if v['audio_filename'] == name and v['band_hz'] == band)['difference_from_06_reference_db'] for band in ['80-150', '150-300', '300-500', '500-800', '1000-2000']]
        band_rows += '<tr><td>'+name+'</td>'+''.join(f'<td>{value:+.1f}</td>' for value in values)+'</tr>'
    page = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>05 低频压低，06 原音参考</title><style>body{font:16px/1.7 "Microsoft YaHei",sans-serif;max-width:1500px;margin:32px auto;padding:0 22px;background:#f5f7f9;color:#203642}h1{font-size:30px}h2{margin-top:34px}h3{font:700 17px/1.5 Consolas,monospace;overflow-wrap:anywhere}.note{background:#e6eff5;padding:18px;border-radius:10px}.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}article{background:white;padding:18px;border:1px solid #d9e1e6;border-radius:10px}audio,img{display:block;width:100%;margin:14px 0}a{color:#23648b}table{border-collapse:collapse;width:100%;font-size:14px}td,th{padding:9px;border:1px solid #d9e1e6;text-align:left}td:first-child{font-family:Consolas,monospace}.scroll{overflow-x:auto}@media(max-width:900px){.grid{grid-template-columns:1fr}}</style>
<h1>只对 05 压低低频；06 保持原音作为目标</h1>
<p>2026-12-08 · 保留上一轮文件，本次单独输出。05 原音、06 原音及四种方案都可直接试听，音频名称与频响图名称、频谱图图例一致。</p>
<p class="note">本次直接在已录好的 05 上追加宽带低频削减，不再替换单个 PEQ，也不重新运行固件 EQ。三个固定档在 ≤220 Hz 分别压低 18 / 24 / 30 dB，220–1000 Hz 平滑恢复；第四档根据 06 的宽频段能量差设计。所有方案在 ≥1 kHz 的目标增益为 0 dB，实际 FIR 误差已校验；没有调整 05 高频，也没有处理 06。</p>
<p>建议先听 <b>06_reference.wav → 05_original.wav → 05_LFmatch06_HFkeep.wav → 05_LFminus30dB_HFkeep.wav</b>，再比较较轻两档。参考拟合只匹配宽频段的能量趋势，不追踪基频或逐频抵消；两次说话时长及基频不同，不能保证频谱逐点相同或音质完全恢复。</p>
''' + f'<p>六个文件共用固定试听增益 <b>{shared_gain_db:+.2f} dB</b>，没有逐版/逐段等响。original_level/ 保留原电平，listening/ 只施加这一共同增益。离线 2049 点 FIR 已补偿 64 ms 线性相位延迟，输出采样点数和时长保持不变。</p>' + '''
<h2>多方案与 06 原音的频谱对比</h2>
''' + f'<a href="{spectrum_image}"><img src="{spectrum_image}" alt="05 各种低频处理与 06 原音的频谱对比"></a>' + '''
<p>曲线来自 original_level 实际 WAV；全段 Welch 功率谱密度，不单独归一化，保留起止脉冲。05 各方案高频重合是设计要求；06 高频与 05 的原有差异保留。</p>
<h2>各方案滤波器频率响应</h2>
''' + f'<a href="{response_image}"><img src="{response_image}" alt="多方案频率响应"></a>' + '''
<h2>低频匹配程度：各频段相对 06 的能量差 / dB</h2>
<div class="scroll"><table><tr><th>音频文件名</th><th>80–150 Hz</th><th>150–300 Hz</th><th>300–500 Hz</th><th>500–800 Hz</th><th>1–2 kHz（保持）</th></tr>
''' + band_rows + '</table></div><h2>音频与同名频响图</h2><div class="grid">'+''.join(cards)+'''</div>
<p>全部输出为 16 kHz 单声道 32 位 PCM WAV。固件与输入录音的哈希已核对未变；输出通过无削波、时长、滤波幅频和高频能量保持检查。<a href="manifest.json">参数及校验</a> · <a href="band_comparison.csv">频段比较</a> · <a href="process_lowband.py">处理脚本</a>。</p></html>'''
    (OUT/'listen.html').write_text(page, encoding='utf8')
    print(json.dumps({'status': 'PASS', 'output_directory': str(OUT), 'shared_playback_gain_db': shared_gain_db,
                      'reference_fit_anchors_db': match_db.tolist(),
                      'max_highband_fir_error_db': max(v['max_abs_gain_error_db_1000_7900'] for v in validation.values()),
                      'lowband_difference_vs06': [v for v in band_comparison if v['band_hz'] in ['80-150', '150-300', '300-500'] and v['audio_filename'] in [NAMES[0], NAMES[-1]]]}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
