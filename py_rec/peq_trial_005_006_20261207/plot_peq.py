"""Add filename-matched filter responses and audio spectra to listen.html.

Run after process_peq.py. Reads WAVs without rewriting any audio or firmware.
"""
from pathlib import Path
import csv
import html
import json
import re
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager, ticker
import numpy as np
from scipy import signal
from scipy.io import wavfile

from process_peq import ROOT, OUT, OLD, VARIANTS, peq, inverse_sos, sha

NAMES = ['baseline', *VARIANTS]
COLORS = ['#202c35', '#0072b2', '#d55e00', '#009e73', '#8b4bb2']
STYLES = ['--', '-', '-.', '-', ':']
FONT = Path('C:/Windows/Fonts/msyh.ttc')
if FONT.exists():
    font_manager.fontManager.addfont(str(FONT))
    plt.rcParams['font.family'] = 'Microsoft YaHei'
plt.rcParams.update({'axes.unicode_minus': False, 'font.size': 11,
                     'axes.titlesize': 13, 'figure.dpi': 150})


def db(h):
    return 20*np.log10(np.maximum(abs(h), 1e-20))


def configure_x(ax, low=False):
    ax.set_xscale('log')
    ax.set_xlim((40, 700) if low else (20, 7900))
    ticks = [40, 60, 80, 100, 150, 180, 200, 250, 300, 500, 700] if low else [20, 50, 100, 200, 500, 1000, 2000, 4000, 7900]
    ax.set_xticks(ticks)
    ax.xaxis.set_major_formatter(ticker.ScalarFormatter())
    ax.xaxis.set_minor_formatter(ticker.NullFormatter())
    ax.tick_params(axis='x', labelsize=9)
    ax.set_xlabel('频率 / Hz')
    ax.grid(True, which='major', alpha=.22)


def full_chain():
    # Read actual current source only after verifying the saved firmware hashes.
    cfg = (ROOT/'singlemic/cfg.h').read_text(encoding='utf8')
    def setting(name):
        match = re.search(r'constexpr float\s+'+name+r'\s*=\s*([-+0-9.eE]+)f?\s*;', cfg)
        assert match, name
        return float(match.group(1))
    assert 'constexpr bool ENABLE_CAVITY_EQ = true;' in cfg
    assert 'constexpr bool ENABLE_CAVITY_PEQ = true;' in cfg
    assert 'constexpr bool ENABLE_MOVING_AVERAGE = false;' in cfg
    assert 'constexpr bool ENABLE_TRANSIENT_SUPPRESSION = false;' in cfg
    assert '#define SINGLEMIC_CAUSAL_EQ_MODE 1' in cfg
    source = (ROOT/'singlemic/audio_processor.cpp').read_text(encoding='utf8')
    block = source.split('static constexpr float sos[EQ_SECTION_COUNT][5] = {')[1].split('\n  };')[0]
    values = [float(v) for v in re.findall(r'([-+0-9.]+)f', block)]
    assert len(values) == 25
    cavity = np.array(values).reshape(5, 5)
    cavity = np.column_stack([cavity[:, :3], np.ones(5), cavity[:, 3:]])
    w = 2*np.pi*setting('CAVITY_PEQ_CENTER_HZ')/16000
    alpha = np.tan(np.pi*setting('CAVITY_PEQ_BANDWIDTH_HZ')/16000)
    a = 10**(setting('CAVITY_PEQ_GAIN_DB')/40)
    cavity_peq = np.array([1+alpha*a, -2*np.cos(w), 1-alpha*a,
                           1+alpha/a, -2*np.cos(w), 1-alpha/a])/(1+alpha/a)
    sys.path.insert(0, str(ROOT/'singlemic/tools'))
    from generate_causal_fir import sections, settings
    causal = sections(settings())
    assert np.allclose(causal[1], peq(16000, **OLD), rtol=1e-12, atol=1e-12)
    chain = np.vstack([cavity, cavity_peq, causal])
    assert len(chain) == 11
    pregain = setting('CAVITY_EQ_PRE_GAIN')*setting('CAUSAL_EQ_PRE_GAIN')
    return chain, pregain


def make_response(number, name, color, linestyle, chain, pregain, folder):
    filename = f'{number:02}_{name}.wav'
    old = peq(16000, **OLD)
    params = OLD if name == 'baseline' else VARIANTS[name]
    new = peq(16000, **params)
    frequencies = np.geomspace(20, 7900, 4096)
    _, old_h = signal.sosfreqz(old[None, :], worN=frequencies, fs=16000)
    _, new_h = signal.sosfreqz(new[None, :], worN=frequencies, fs=16000)
    delta = np.ones_like(new_h) if name == 'baseline' else signal.sosfreqz(np.vstack([inverse_sos(old), new]), worN=frequencies, fs=16000)[1]
    assert np.max(abs(old_h*delta-new_h)) < 1e-10
    new_chain = chain.copy()
    new_chain[7] = new
    _, total_h = signal.sosfreqz(new_chain, worN=frequencies, fs=16000)
    _, original_h = signal.sosfreqz(chain, worN=frequencies, fs=16000)
    z = np.exp(-2j*np.pi*frequencies/16000)
    dc = (1-z)/(1-(1-1/256)*z)
    total_db = db(total_h*dc*pregain)
    original_db = db(original_h*dc*pregain)
    fig, axes = plt.subplots(3, 1, figsize=(13, 11), layout='constrained')
    fig.suptitle(filename, fontsize=18, weight='bold', color=color)
    axes[0].plot(frequencies, db(new_h), color=color, ls=linestyle, lw=2.2, label=filename)
    if name != 'baseline':
        axes[0].plot(frequencies, db(old_h), color=COLORS[0], ls='--', lw=1.3, label=f'{number:02}_baseline.wav')
    axes[0].set_title(f"替换后 PEQ：{params['center_hz']:.0f} Hz / Q={params['q']:g} / {params['gain_db']:g} dB")
    axes[0].set_ylim(-10.5, 1)
    axes[0].set_ylabel('PEQ 增益 / dB')
    axes[1].plot(frequencies, db(delta), color=color, ls=linestyle, lw=2.2, label=filename)
    axes[1].set_title('本次离线补偿 H新 / H旧：相对原录音的改变量')
    axes[1].axhline(0, color='#999999', lw=.7)
    axes[1].set_ylim(-7, 3)
    axes[1].set_ylabel('相对原录音 / dB')
    axes[2].plot(frequencies, total_db, color=color, ls=linestyle, lw=2.2, label=filename)
    if name != 'baseline':
        axes[2].plot(frequencies, original_db, color=COLORS[0], ls='--', lw=1.2, label=f'{number:02}_baseline.wav')
    axes[2].set_title('完整 11 节 EQ＋去直流的线性模型：包含固定预衰减，不含试听增益')
    axes[2].set_ylim(-85, 0)
    axes[2].set_ylabel('总增益 / dB')
    for i, ax in enumerate(axes):
        configure_x(ax, low=i < 2)
        ax.legend(loc='lower right', fontsize=10)
    path = folder/f'{Path(filename).stem}.png'
    fig.savefig(path); plt.close(fig)
    with path.with_suffix('.csv').open('w', encoding='utf-8-sig', newline='') as fd:
        writer = csv.writer(fd)
        writer.writerow(['frequency_hz', 'selected_peq_db', 'offline_delta_db', 'complete_chain_including_pregain_db'])
        writer.writerows(zip(frequencies, db(new_h), db(delta), total_db))
    return {'audio_filename': filename, 'response_image': path.relative_to(OUT).as_posix(),
            'response_csv': path.with_suffix('.csv').relative_to(OUT).as_posix(),
            'legend': filename, 'color': color, 'linestyle': linestyle, 'peq': params}


def draw_spectrum_row(axes, number, spectra):
    for name, color, style in zip(NAMES, COLORS, STYLES):
        f, psd = spectra[number][name]
        for ax in axes:
            ax.plot(f[1:], 10*np.log10(np.maximum(psd[1:], 1e-30)), label=f'{number:02}_{name}.wav',
                    color=color, ls=style, lw=1.8 if name == 'baseline' else 1.5, alpha=.95)
    for i, ax in enumerate(axes):
        configure_x(ax, low=i == 1)
        ax.set_ylabel('功率谱密度 / dBFS/Hz')
        ax.set_title(f'{number:02}：'+('全频段' if i == 0 else '低频细节'))
    baseline_db = 10*np.log10(np.maximum(spectra[number]['baseline'][1], 1e-30))
    f = spectra[number]['baseline'][0]
    selected = (f >= 40) & (f <= 700)
    low_min = np.floor((np.min(baseline_db[selected])-8)/5)*5
    ymax = np.ceil((np.max(baseline_db[(f >= 20) & (f <= 7900)])+3)/5)*5
    axes[0].set_ylim(max(-165, np.floor((np.min(baseline_db[(f >= 20) & (f <= 7900)])-5)/5)*5), ymax)
    axes[1].set_ylim(low_min, ymax)


def main():
    manifest = json.loads((OUT/'manifest.json').read_text(encoding='utf8'))
    for path, digest in manifest['source_and_firmware_hashes_before'].items():
        assert sha(Path(path)) == digest, f'Original source/configuration changed: {path}'
    wavs = sorted(OUT.glob('*/*.wav'))
    before = {str(p): sha(p) for p in wavs}
    response_dir = OUT/'figures/filter_response'; response_dir.mkdir(parents=True, exist_ok=True)
    spectra_dir = OUT/'figures/spectrum'; spectra_dir.mkdir(parents=True, exist_ok=True)
    chain, pregain = full_chain()
    mappings = []
    spectra = {}
    for number in (5, 6):
        spectra[number] = {}
        for name, color, style in zip(NAMES, COLORS, STYLES):
            mapping = make_response(number, name, color, style, chain, pregain, response_dir)
            mappings.append(mapping)
            fs, raw = wavfile.read(OUT/'original_level'/mapping['audio_filename'])
            x = raw.astype(float)/2147483648.0
            f, psd = signal.welch(x, fs=fs, window='hann', nperseg=2048, noverlap=1536,
                                  detrend='constant', scaling='density', average='mean')
            assert np.isfinite(psd).all() and np.all(psd >= 0)
            spectra[number][name] = (f, psd)
        fig, axes = plt.subplots(1, 2, figsize=(17, 8))
        fig.subplots_adjust(left=.065, right=.98, top=.87, bottom=.26, wspace=.19)
        draw_spectrum_row(axes, number, spectra)
        fig.suptitle(f'{number:02}：各处理方式与原音的频谱对比', fontsize=19, weight='bold')
        handles, labels = axes[0].get_legend_handles_labels()
        fig.legend(handles, labels, loc='lower center', bbox_to_anchor=(.5, .055), ncol=2, fontsize=11)
        fig.text(.5, .015, 'original_level 原电平 WAV；整段 Welch 平均；各方案使用相同参数，不单独归一化。', ha='center', fontsize=11)
        fig.savefig(spectra_dir/f'{number:02}_all_methods_spectrum.png'); plt.close(fig)
        with (spectra_dir/f'{number:02}_all_methods_spectrum.csv').open('w', encoding='utf-8-sig', newline='') as fd:
            writer = csv.writer(fd)
            writer.writerow(['frequency_hz', *[f'{number:02}_{n}.wav' for n in NAMES]])
            writer.writerows(zip(f, *[10*np.log10(np.maximum(spectra[number][n][1], 1e-30)) for n in NAMES]))

    fig, axes = plt.subplots(2, 2, figsize=(21, 15))
    fig.subplots_adjust(left=.055, right=.98, top=.88, bottom=.13, wspace=.16, hspace=.54)
    for row, number in enumerate((5, 6)):
        draw_spectrum_row(axes[row], number, spectra)
        handles, labels = axes[row, 0].get_legend_handles_labels()
        fig.legend(handles, labels, loc='center', bbox_to_anchor=(.5, .505 if row == 0 else .065), ncol=2, fontsize=12)
    fig.suptitle('05 / 06：所有处理方式与原音的频谱对比\n图例文字与 WAV 文件名完全一致；同一方案全页面使用相同颜色和线型', fontsize=20, weight='bold')
    fig.savefig(spectra_dir/'all_methods_spectrum.png'); plt.close(fig)

    sections = []
    for number in (5, 6):
        source_info = next(s for s in manifest['sources'] if Path(s['source']).stem.endswith(f'{number:03}'))
        cards = []
        for mapping in mappings:
            filename = mapping['audio_filename']
            if not filename.startswith(f'{number:02}_'):
                continue
            p = mapping['peq']
            cards.append(f'<article style="border-top:5px solid {mapping["color"]}"><h3 style="color:{mapping["color"]}">{html.escape(filename)}</h3>'
                         f'<p>{p["center_hz"]:g} Hz · Q={p["q"]:g} · {p["gain_db"]:g} dB'+(' · 原录音对照' if 'baseline' in filename else '')+'</p>'
                         f'<audio controls preload="none" src="listening/{filename}"></audio><p>'
                         f'<a href="listening/{filename}">试听 WAV</a> · <a href="original_level/{filename}">原电平 WAV</a> · '
                         f'<a href="{mapping["response_image"]}">打开同名频响图</a></p>'
                         f'<a href="{mapping["response_image"]}"><img src="{mapping["response_image"]}" alt="{html.escape(filename)} 的频率特性图"></a></article>')
        spectrum_path = f'figures/spectrum/{number:02}_all_methods_spectrum.png'
        sections.append(f'<section><h2>{number:02}：'+('嘴贴腔体' if number == 5 else '未贴嘴参考')+'</h2>'
                        f'<p>试听统一增益 {source_info["shared_playback_gain_db"]:+.2f} dB，各方案不单独归一化。</p>'
                        f'<a href="{spectrum_path}"><img class="comparison" src="{spectrum_path}" alt="{number:02} 全部音频的频谱对比"></a>'
                        '<div class="grid">'+''.join(cards)+'</div></section>')
    page = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>05 / 06：音频、同名频响图与频谱对照</title>
<style>body{font:16px/1.7 "Microsoft YaHei",sans-serif;max-width:1480px;margin:32px auto;padding:0 24px;background:#f5f7f9;color:#203642}h1{font-size:30px}h2{margin-top:38px}h3{font:700 17px/1.5 Consolas,monospace;overflow-wrap:anywhere;margin:0}.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}article{background:white;padding:18px;border:1px solid #d9e1e6;border-radius:10px}audio,img{display:block;width:100%;margin:14px 0}img{height:auto}a{color:#23648b}.note{padding:18px;background:#e6eff5;border-radius:8px}.comparison{border:1px solid #d9e1e6;border-radius:10px}code{font-family:Consolas,monospace;overflow-wrap:anywhere}@media(max-width:900px){.grid{grid-template-columns:1fr}body{padding:0 12px}}</style>
<h1>05 / 06：音频与频率特性一一对应</h1>
<p>音频文件名、播放器标题、频响图文件名及图标题、频谱图图例完全对应。所有图中同一方案使用相同颜色和线型。05 为嘴贴腔体录音，06 为未贴嘴参考。</p>
<p class="note">每张同名频响图分三部分：① 替换后的 PEQ；② 实际施加于现有录音的补偿 H新/H旧；③ 完整 11 节 EQ 与去直流的线性频响，含固定预衰减、不含试听增益。<code>baseline</code> 代表原录音：它已有旧 PEQ，所以补偿曲线为 0 dB，完整链并非平直。</p>
<p>频谱图读取 <code>original_level/</code> 中实际 WAV 文件，使用整段 Welch 平均（16 kHz、2048 点 Hann 窗、1536 点重叠、每段去均值），没有单独归一化或剔除起止脉冲。试听版只增加同源统一播放增益，不影响同源各方案之间的相对谱差。</p>
<p><a href="figures/spectrum/all_methods_spectrum.png">打开 05＋06 全部方案的大对比图</a> · <a href="figure_manifest.json">音频与图片对应表</a></p>
''' + ''.join(sections) + '''<p>原有试听音频、输入录音和固件均未修改。<a href="process_peq.py">音频处理脚本</a> · <a href="plot_peq.py">绘图脚本</a> · <a href="manifest.json">处理参数</a>。频响曲线采用线性浮点模型；现有量化或上游失真不包含在该模型中。</p></html>'''
    (OUT/'listen.html').write_text(page, encoding='utf8')
    assert before == {str(p): sha(p) for p in wavs}, 'Audio changed during plotting'
    for path, digest in manifest['source_and_firmware_hashes_before'].items():
        assert sha(Path(path)) == digest
    figure_manifest = {'mapping': mappings, 'spectrum_input': 'original_level/*.wav',
                       'spectrum_method': {'method': 'Welch', 'fs': 16000, 'nperseg': 2048, 'noverlap': 1536, 'window': 'hann', 'detrend': 'constant', 'scaling': 'density', 'average': 'mean', 'whole_recording': True, 'individual_normalization': False},
                       'spectrum_images': ['figures/spectrum/05_all_methods_spectrum.png', 'figures/spectrum/06_all_methods_spectrum.png', 'figures/spectrum/all_methods_spectrum.png'],
                       'audio_and_firmware_unchanged': True}
    (OUT/'figure_manifest.json').write_text(json.dumps(figure_manifest, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps({'status': 'PASS', 'individual_response_plots': len(mappings), 'spectrum_comparison_plots': 3,
                      'audio_and_firmware_unchanged': True, 'page': str(OUT/'listen.html')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
