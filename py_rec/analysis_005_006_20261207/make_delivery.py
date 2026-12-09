"""Build an inspectable local report and fixed-gain offline EQ trials."""
from pathlib import Path
import html
import json

import numpy as np
from scipy import signal
from scipy.io import wavfile
import matplotlib.pyplot as plt

from analyze_audio import ROOT, OUT, FS, analyze, db, bandpower


def lowshelf(fc, gain, slope=.7):
    a = 10**(gain/40); w = 2*np.pi*fc/FS; c = np.cos(w)
    alpha = np.sin(w)/2*np.sqrt((a+1/a)*(1/slope-1)+2)
    beta = 2*np.sqrt(a)*alpha
    v = np.array([a*((a+1)-(a-1)*c+beta), 2*a*((a-1)-(a+1)*c),
                  a*((a+1)-(a-1)*c-beta), (a+1)+(a-1)*c+beta,
                  -2*((a-1)+(a+1)*c), (a+1)+(a-1)*c-beta])
    return v/v[3]


def highshelf(fc, gain, slope=.7):
    a = 10**(gain/40); w = 2*np.pi*fc/FS; c = np.cos(w)
    alpha = np.sin(w)/2*np.sqrt((a+1/a)*(1/slope-1)+2)
    beta = 2*np.sqrt(a)*alpha
    v = np.array([a*((a+1)+(a-1)*c+beta), -2*a*((a-1)+(a+1)*c),
                  a*((a+1)+(a-1)*c-beta), (a+1)-(a-1)*c+beta,
                  2*((a-1)-(a+1)*c), (a+1)-(a-1)*c-beta])
    return v/v[3]


def write_wav(path, x):
    assert np.isfinite(x).all() and np.max(abs(x)) < .99
    wavfile.write(path, FS, np.rint(x*2147483647).astype(np.int32))


def main():
    r = json.loads((OUT/'metrics.json').read_text(encoding='utf8'))
    data = {n: analyze(n) for n in (5, 6)}
    trials = {
        'original': (None, '现有录音'),
        'hf_only': (np.array([highshelf(4000, -4)]), '只降低高频：4 kHz 高架 −4 dB'),
        'near_mild': (np.vstack([lowshelf(300, -18), highshelf(4000, -3)]), '贴嘴候选 A：300 Hz 低架 −18 dB；4 kHz 高架 −3 dB'),
        'near_strong': (np.vstack([lowshelf(350, -24), highshelf(4000, -6)]), '贴嘴候选 B：350 Hz 低架 −24 dB；4 kHz 高架 −6 dB'),
    }
    folder = OUT/'audio'; folder.mkdir(exist_ok=True)
    manifest = []
    cards = []
    for n, d in data.items():
        x = d['x']
        # Same constant for every trial of a source; never normalize each trial.
        # Match 500–1500 Hz active RMS of the ORIGINALS to -25 dBFS.
        mid = signal.sosfilt(signal.butter(2, [500, 1500], btype='bandpass', fs=FS, output='sos'), x)
        frames = np.lib.stride_tricks.sliding_window_view(mid, 1024)[::160]
        original_mid = np.sqrt(np.mean(frames[d['active']]**2))
        gain_db = min(-25-20*np.log10(original_mid), 20*np.log10(.85/np.max(abs(x))))
        gain = 10**(gain_db/20)
        players = []
        for name, (sos, label) in trials.items():
            y = x if sos is None else signal.sosfilt(sos, x)
            if sos is not None:
                assert all(np.max(abs(np.roots(s[3:]))) < 1 for s in sos)
            assert len(y) == len(x)
            path = folder/f'{n:02}_{name}.wav'
            write_wav(path, y*gain)
            yf = np.lib.stride_tricks.sliding_window_view(y, 1024)[::160][d['active']]
            window = signal.windows.hann(1024, sym=False)
            psd = np.mean(abs(np.fft.rfft((yf-yf.mean(axis=1, keepdims=True))*window, axis=1))**2, axis=0)
            freq = np.fft.rfftfreq(1024, 1/FS)
            midpower = bandpower(psd, freq, 500, 1500)
            manifest.append({'source': n, 'trial': name, 'label': label, 'same_source_playback_gain_db': gain_db,
                             'peak_after_playback_gain_dbfs': float(db(np.max((y*gain)**2))),
                             'lf_80_300_relative_to_500_1500_db': float(db(bandpower(psd, freq, 80, 300)/midpower)),
                             'hf_4500_7900_relative_to_500_1500_db': float(db(bandpower(psd, freq, 4500, 7900)/midpower)),
                             'sos': None if sos is None else sos.tolist()})
            players.append(f'<article><b>{label}</b><audio controls preload="none" src="audio/{path.name}"></audio></article>')
        cards.append(f'<h3>{n:02}：'+('嘴贴腔体' if n == 5 else '未贴嘴参考')+f'；所有版本共同播放增益 {gain_db:+.1f} dB</h3><div class="players">'+''.join(players)+'</div>')

    # Full-rate end-event plot, since decimated overview can miss one-sample peaks.
    fig, axes = plt.subplots(2, 2, figsize=(12, 7), constrained_layout=True)
    for row, n in enumerate((5, 6)):
        x = data[n]['x']; time = np.arange(len(x))/FS
        a = max(0, len(x)-int(.18*FS)); idx = a+np.argmax(abs(x[a:]))
        axes[row, 0].plot((time[a:]-len(x)/FS)*1000, x[a:], lw=.7)
        axes[row, 0].set(title=f'{n:02} 末尾 180 ms', xlabel='距文件末尾 / ms', ylabel='幅度 / 满幅')
        a, b = max(0, idx-32), min(len(x), idx+96)
        axes[row, 1].plot((time[a:b]-idx/FS)*1000, x[a:b], '.-', ms=2, lw=.7)
        axes[row, 1].set(title=f'{n:02} 末尾峰值附近，原时间 {idx/FS:.5f} s', xlabel='相对峰值 / ms', ylabel='幅度 / 满幅')
        for ax in axes[row]: ax.grid(alpha=.2)
    fig.savefig(OUT/'end_events.png'); plt.close(fig)

    band_rows=''.join(f'<tr><td>{k} Hz</td><td>{v:+.1f} dB</td></tr>' for k,v in r['band_difference_05_minus_06_after_midband_alignment_db'].items())
    report = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>05 / 06 音频诊断与滤波调整建议</title>
<style>body{font:16px/1.7 "Microsoft YaHei",sans-serif;max-width:1120px;margin:40px auto;padding:0 24px;color:#23323c;background:#f7f8fa}h1{font-size:30px}h2{margin-top:40px;color:#246b8e}h3{font-size:18px}img{width:100%;background:white;border-radius:10px}table{border-collapse:collapse;background:white}td,th{padding:8px 18px;border:1px solid #dce2e7;text-align:left}.note{background:#eaf2f6;padding:18px;border-left:4px solid #246b8e}.players{display:grid;grid-template-columns:1fr 1fr;gap:14px}article{background:white;border:1px solid #dce2e7;padding:14px;border-radius:8px}audio{width:100%;margin-top:12px}code{background:#e9edf0;padding:2px 5px}li{margin:8px 0}@media(max-width:700px){.players{grid-template-columns:1fr}}</style>
<h1>05 / 06：嘴贴腔体与未贴嘴录音的频率诊断</h1>
<p>2026-12-07 · 输入：<code>py_rec/spp_capture_005.wav</code>、<code>spp_capture_006.wav</code>。用户确认两段同一版固件、同一个人、相同内容；05 嘴贴腔体，06 未贴嘴。分析没有修改固件或原录音。</p>
<div class="note"><b>主要结论：</b>05 的突出问题是 80–300 Hz 持续过强，并伴随相对高频过量。应先考虑贴嘴状态下的低频动态补偿，并合并现有叠加的高架。仅继续削减整段高频，无法纠正贴嘴造成的低频主导。</div>
<h2>1. 实测差异</h2>
<p>采样率均为 16 kHz，32 位 WAV 容器，低 8 位为零，符合接收器 PCM24 左移 8 位的保存方式。05 时长 33.10 s，06 为 26.21 s。活跃帧 RMS 分别为 −37.05 / −60.92 dBFS，相差 23.87 dB；但 500–1500 Hz 平均功率仅相差 3.41 dB。整体响度差主要不能用统一放大来解释。</p>
<p>05 活跃帧 80–300 Hz 占 20–7900 Hz 能量的 96.1%，06 为 18.7%。把 500–1500 Hz 对齐后，以下是 05 减 06 的频段能量差。统计来自各录音独立选取的活跃帧，未做逐音素对齐，不能直接当作腔体传递函数或逐频反向 EQ。</p>
<table><tr><th>频段</th><th>05 相对 06 的过量</th></tr>''' + band_rows + '''</table>
<p>低频过量在逐帧归一化后取中位数的稳健频谱中依然存在，并非仅由文件开头或少数爆音拉高。约 120–150 Hz 的主峰随语音出现，包含基频；不能据此把该频率判为固定机械共振，再做极窄陷波。4.5 kHz 以上的平均过量约 8 dB，但 05 的总高频能量占比反而更低，因为它的低频分母过大。</p>
<img src="overview.png" alt="波形、声谱图和活跃语音频谱对比">
<h2>2. 现有滤波器的问题是级联目标，而非不稳定极点</h2>
<p>当前共 11 个双二阶节：原腔体 5 节、500 Hz PEQ 1 节、新增因果均衡 5 节。高通叠加为 70 Hz 二阶、50 Hz 四阶和 100 Hz 二阶；高频则叠加 1.5 kHz +3 dB 高架、3 kHz +6 dB 高架、2 kHz +3 dB PEQ、4.5 kHz +6 dB 高架，末尾还有 6 kHz 二阶低通。</p>
<p>不计共同 −21 dB 预衰减，完整级联在 500 Hz 约 −10.0 dB、2 kHz +5.9 dB、4.5 kHz +11.6 dB、6 kHz +11.7 dB。因而“新增搁架已降为 +6 dB”并不代表全链只有 +6 dB。多个高架加低通形成宽峰，可加重已有宽带脉冲的突出感；不能直接称为极点不稳定。</p>
<img src="filter_response.png" alt="当前完整级联与六节结构候选的响应">
<h2>3. 结构调整建议</h2>
<ol>
<li><b>统一设计一个基础 EQ：</b>用一个 80–100 Hz 二阶高通替代重复高通；保留按实测需要设置的低中频 PEQ；只留一个清晰度峰值和一个高架，最后一个 6–6.5 kHz 二阶低通。图中六节候选仅为新采集原始输入的设计示例，不是对现有 WAV 再串一次。</li>
<li><b>贴嘴补偿独立于基础 EQ：</b>用频段能量比和绝对能量共同判断低频过量，驱动 250–350 Hz 的动态低架削减。检测能量采用 10–20 ms RMS，先试 attack 10–20 ms、release 150–300 ms、最大削减 18–24 dB。需要同时观察持续 100–300 ms 的状态并设迟滞；单音节的低频强不能直接判成贴嘴。</li>
<li><b>固定贴嘴使用可直接设“贴嘴档”：</b>先用 −12 至 −18 dB 低架，必要时试 −24 dB，避免依靠一次阈值自动识别状态。远离腔体的干净录音应旁路这部分；两段样本不足以确定通用自动切换阈值。</li>
<li><b>爆音处理改为独立慢包络/事件检测：</b>当前瞬态模块默认关闭，采用逐采样绝对值阈值；<code>transientRun_</code> 一旦低于阈值就归零，3 ms 连续计时可能在高频每次过零时重置，不能可靠区分持续辅音和短脉冲。若启用，应改成平滑包络、事件保持和带迟滞的结束判定；短脉冲建议先用 1–3 ms 前视、最大 3–6 dB 衰减、5–15 ms 恢复做对照，不能用它替代贴嘴低频补偿。</li>
<li><b>输出音量与频响分开：</b>先确定总 EQ 曲线和瞬态余量，再设置预增益。结构简化后可从 −9 dB 预衰减试起，并保留软拐点峰值保护；自动增益应排除点击/气流脉冲，不用全带瞬时峰值或全带 RMS 追踪。</li>
</ol>
<p>两段在 80–300 / 500–1500 Hz 的逐帧能量比中位数约为 +23.7 / −2.0 dB，但分布有重叠。这说明能量比适合作为检测特征，不足以单独完成可靠的贴嘴分类。若检测器改放在基础 EQ 前，阈值必须在该节点重新标定，不能照搬上述数值。</p>
<h2>4. 可试的参数起点</h2>
<table><tr><th>模块</th><th>建议起点</th><th>适用与取舍</th></tr>
<tr><td>统一高通</td><td>80–100 Hz，二阶 Butterworth</td><td>不直接升到 200–300 Hz，以免干净录音变薄；贴嘴用低架单独处理</td></tr>
<tr><td>180 Hz PEQ</td><td>Q 1–1.5，−3 dB；无稳定隆起可旁路</td><td>当前 Q2/−6 dB 较窄，不能覆盖全部 80–300 Hz 过量</td></tr>
<tr><td>500 Hz PEQ</td><td>第一轮保持不动；后续可试 −4 至 −6 dB；示例曲线为 Q1.2/−3 dB</td><td>06 已作为干净参考，不能据此断定当前凹陷必须恢复；需采原始旁路录音判断</td></tr>
<tr><td>清晰度峰值</td><td>2 kHz，Q0.8–1，+1 至 +2 dB</td><td>原始腔体高架需要同时合并，不能只改新增一级</td></tr>
<tr><td>唯一高架</td><td>3–3.5 kHz，+2 至 +3 dB，S0.7–1</td><td>全链 4–6 kHz 净提升目标先控制在约 0 至 +4 dB</td></tr>
<tr><td>贴嘴低架</td><td>250–350 Hz，−12 至 −18 dB；上限可试 −24 dB</td><td>仅贴嘴档/检测触发时生效；限制最大削减以保护基频</td></tr>
<tr><td>高频动态 EQ</td><td>3.5–4.5 kHz 起，最大 −3 至 −6 dB；attack 0.5–2 ms，release 30–80 ms</td><td>用 4–7 kHz 相对中频能量检测；注意不要误压正常擦音；不与单击抑制共用时常</td></tr>
<tr><td>末级低通</td><td>6–6.5 kHz，二阶</td><td>优先减少上游叠加提升，不靠极陡低通抵消过量增强</td></tr></table>
<p>以上是待验证的试验参数，不是从两段录音估计出的唯一最优解。FIR 与 IIR 只是同一目标的实现选择；保留同样的过度增强目标，换 FIR 仍会有类似频谱问题。线性相位 FIR 还有前振铃与额外延迟的取舍。</p>
<h2>5. 起止和传输问题应单独处理</h2>
<p>06 的全段最高峰在 26.15981 s，距文件末尾约 45.9 ms，峰值 −26.0 dBFS；05 距末尾约 42 ms 也有短脉冲。06 语音虽干净，文件并非完全没有起止/点击异常。这可能涉及按键接触、结构振动或录音流边界；没有同期日志，不能唯一归因。</p>
<p>06 在 0.38475–0.44175 s 有 57 ms 精确零段，共 912=12×76 个采样。接收器在序号丢包时会补零，因此它与 12 个音频包补零一致；仅凭 WAV 不能确认是链路丢包还是源端输出零值。不要把这些边界频谱拿去拟合固定 EQ。</p>
<img src="end_events.png" alt="两段录音末尾短脉冲的全采样率波形">
<p>输出 WAV 没有满幅轨样本；但现有 −21 dB 预衰减意味着这不能排除麦克风/ADC 在 DSP 前过载。应在原始 I2S 入口增加峰值与接近满幅计数，并采集旁路样本确认。</p>
<h2>6. 离线试听对照</h2>
<p>以下只在已处理的录音上追加低/高架，用于听取“只降高频”和“贴嘴宽带低频补偿”的方向差异；不是新基础 EQ 的完整仿真，也没有自动状态切换。每个源文件所有版本使用完全相同的固定播放增益，未逐版本追平响度；跨源文件也没有强制等响，因为起止脉冲限制了安全放大量。低频被压后听起来整体变小是预期现象，需关注中频可懂度、基频保留和爆音；尚未做主观听评或识别率验证。06 的贴嘴候选是负面对照，可能使干净语音变薄。</p>
''' + ''.join(cards) + '''
<h2>7. 验证顺序</h2>
<p>先合并高架并固定基础 EQ，再比较 05 的两种贴嘴低架；用 06 验证基频和辅音没有被全局误削。之后增加不同人、贴嘴程度、元音/擦音/爆破音、轻声/大声的录音。同步保留原始 I2S 和处理后输出，并记录丢包。以分状态听评、同一转写参考下的 CER/WER、过载计数和端到端延迟判断效果，不能以低频能量下降本身判定质量提升。</p>
<p>算法公式参考：<a href="https://www.w3.org/TR/audio-eq-cookbook/">W3C Audio EQ Cookbook</a>。器件幅度与过载规格：<a href="https://product.tdk.com/en/search/sw_piezo/mic/mems-mic/info?part_no=ICS-43434">TDK ICS-43434</a>。可复现文件：<a href="metrics.json">统计 JSON</a> · <a href="spectra.csv">频谱 CSV</a> · <a href="analyze_audio.py">分析脚本</a> · <a href="trial_manifest.json">试听参数</a>。</p>
</html>'''
    (OUT/'report.html').write_text(report, encoding='utf8')
    (OUT/'trial_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf8')
    print('Created report.html, end_events.png, eight fixed-gain WAV trials, trial_manifest.json')


if __name__ == '__main__':
    main()
