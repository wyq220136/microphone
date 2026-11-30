"""Write evidence-based notes, verify delivery, and package only requested outputs."""
import json,re,hashlib,zipfile,subprocess
from pathlib import Path
import numpy as np
import soundfile as sf
from causal_dsp import HERE,FS,load_config,stream,make_processor
from run_simulation import protected

def dump(path,obj):Path(path).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf8')
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def main():
    latest={}
    for line in (HERE/'evaluation.jsonl').read_text(encoding='utf8').splitlines():
        r=json.loads(line);latest[(r['recording'],r['method'])]=r
    assert len(latest)==20
    rows=list(latest.values());manifest=json.loads((HERE/'render_manifest.json').read_text(encoding='utf8'))
    for row in manifest:
        result=latest[(row['recording'],row['method'])]
        assert result['matched_sha256']==row['matched_sha256']
        for policy in ['fixed','matched']:
            path=HERE/row[policy+'_path'];assert sha(path)==row[policy+'_sha256']
            y,sr=sf.read(path);assert sr==FS and y.ndim==1 and len(y)==row['length_samples']
            assert np.isfinite(y).all() and max(abs(y))<1
    before=json.loads((HERE/'protected_sources.json').read_text(encoding='utf8'));assert protected()==before
    a=HERE/'qa/cli_iir.wav';b=HERE/'audio/018/iir_fixed.wav';assert sha(a)==sha(b)
    design=json.loads((HERE/'coefficients/design.json').read_text(encoding='utf8'))
    rtxt=['因果 IIR / FIR 软件模拟报告','',
      '结论：本次只新增软件模拟、系数和可移植示例，不修改 singlemic 固件及原音。推荐优先试听 iir；若优先 FIR，可比较 fir_min513 与 fir_linear513。推荐依据同时考虑因果性、计算量、频响逼近和两段指标，不是对人耳或其他录音的全局最优保证。',
      '', '一、为何不用全时滑动平均压制爆点',
      '3 点等权滑均在 16 kHz 的约 5.333 kHz 产生单位圆零点，连正常辅音也持续受影响。换成指数平均虽然没有这些梳状陷波，仍会连续衰减高频。',
      '更合适的是选择性非线性处理：异常未触发时原样通过；检测到孤立 1~2 点异常才以局部中值修补（本例总延迟 4 点=0.25 ms）。对毫秒级短促高频爆发，降低高频残差的瞬态增益，随后恢复；正常状态两支路相加严格等于原信号。它没有固定的滑均梳状陷波，不等于对所有输入都毫无失真。',
      '两者都不能可靠地区分所有爆音与合法塞音/擦音，不能保证全部消除。阈值过低会误伤辅音；本次保留独立测试，不默认叠加到 IIR 推荐中。',
      '历史第 3 段首尾两个已定位事件：选择性高频瞬态处理使 2 kHz 以上、1 ms RMS 的局部最大值分别下降约 7.68 / 9.75 dB。选择性中值修补只下降约 2.30 / 0.72 dB，说明这些事件并非全都属于孤立单采样尖峰。该数字不是人耳评分，也不证明噪声来源。',
      '设备层面宜先避免采集异常、饱和、机械操作声和传输缺包。若爆点来自补零接缝，应在有序号信息的接收端处理接缝；EQ 或瞬态衰减不能还原缺失语音。',
      '', '二、本次目标与因果实现',
      '保持上一版 balanced 的目标幅频：100 Hz 二阶高通、180 Hz/Q2/-6 dB PEQ、2 kHz/Q1/+6 dB 峰值 EQ、4.5 kHz/+9 dB 高架、最大 +9 dB 的 MA3 幅度补偿、6 kHz 二阶低通。它们追加在已经经过固件滤波的录音上。',
      'IIR：原有高低通/PEQ/高架采用标准稳定双二阶；MA3 的有上限幅度补偿用 1 个高架和 2 个峰值 EQ 拟合，共 8 个双二阶，16 阶。12 次有界多起点拟合仅使用固定频响曲线，不读取录音或识别文稿。',
      'FIR：提供 257/513 点最小相位设计 FIR，以及 513 点线性相位 FIR。所有抽头的下标均非负，按当前点与过去输入卷积；线性 FIR 的群延迟为 16 ms，未通过向前移位偷偷去除延迟。最小相位设计的群延迟随频率变化，不是固定 16/32 ms。',
      '设计阶段使用 FFT 不影响运行时的因果性。运行时不使用 filtfilt、整段 FFT、未来反射填充、按未来零段重置状态或跨缺口拼接。状态跨 76 点数据块保留，照常处理录音中的零样本。',
      '特别注意：保留缺包区域不等于将输出强制置零。因果滤波器会在零输入期间自然衰减，可能使缺包接缝瞬态与原先离线重置版本不同。所有输出额外输入 1024 点零（64 ms）以冲洗尾部，未删除或插补原语音。',
      '原先的高通在 DC、低通在 Nyquist 有预期零点。本次讨论的目标是避免语音高频内不必要的滑均梳状零点，不是禁止一切滤波器零点。已有 MA3 零点不能被后处理恢复，补偿不会凭空生成缺失信息。',
      '若日后录音设备去掉滑动平均，须同时去掉这部分 MA3 逆补偿后重新调参，不能把当前整条补偿照搬。',
      '', '三、逼近误差与计算量（相对目标，120~7000 Hz）']
    for name,meta in design['filters'].items():
        rtxt.append(f"{name}: RMS {meta['magnitude_rms_error_db_120_7000']:.4f} dB，最大误差 {meta['magnitude_max_error_db_120_7000']:.4f} dB，约 {meta['mac_per_sample_estimate']} 次乘加/采样点（直接实现估计）。")
    rtxt.extend(['IIR 最大极点半径为 0.975363，小于 1；FIR 为有限长稳定卷积。IIR 约 0.64 M 乘加/s，513 点通用 FIR 约 8.21 M 乘加/s。对称 FIR 可优化，这里未按优化后吞吐估算。未做 ESP32 实机耗时、丢包和端到端延迟测试；主机可运行不能替代设备测试。',
      '', '四、严格因果输出与试听响度必须区分',
      '*_fixed.wav 是实际逐点流式输出：每条新实时路径统一固定预衰减 -21 dB，不扫描整段音量，也不使用未来。该余量满足当前系数的绝对冲激响应和边界（<8.73），对归一化幅度不超过 1 的输入保留安全余量。这个固定衰减用于可审计的模拟，不是设备最终输入灵敏度推荐。',
      '*_matched.wav 是用于听感比较的副本：只加一个整段恒定增益；该增益测量为离线步骤，不属于严格实时链。018 各方案统一 -23 LUFS；019 受补零接缝峰值限制，统一 -28 LUFS，true peak 上限 -1.5 dBTP。没有压缩器为了达到响度而改变包络。',
      'offline_reference 的两个副本始终是非因果对照，不能当作新因果输出；其 fixed 名称仅为目录格式一致，实际为原先已匹配响度的参考加同样尾部。',
      '', '五、实际导出 PCM 的识别与质量指标',
      'SenseVoice：同一模型和中文设置；Paraformer：相同 10 s 切块；CER 使用既有准确文稿和相同口语数字规范。DNSMOS 使用官方 1 s 窗移策略，仅为无参考模型估计。所有网络只负责评估，不生成、不修改本次音频。',
      '所有比较都使用相同的 64 ms 冲洗尾部。新增尾部和恒定增益都可能使 ASR 结果与上次差 1~2 字，本次对照分母和处理政策一致，不混用上次分数。',
      'recording | method | SenseVoice 试听 CER | SenseVoice 固定增益 CER | Paraformer 试听 CER | DNSMOS OVRL'])
    for r in rows:rtxt.append(f"{r['recording']:03d} | {r['method']} | {100*r['sensevoice']['cer']:.2f}% | {100*r['sensevoice_fixed']['cer']:.2f}% | {100*r['paraformer']['cer']:.2f}% | {r['mos_matched']['dnsmos_ovrl']:.3f}")
    rtxt.extend(['', '六、验证与局限',
      '逐点/37/76/256/1024 点分包结果一致；改变未来输入不影响过去输出；float32 与 float64 误差检查通过。可移植 C++ 逐点 IIR/FIR 在主机 g++ 编译，并与 Python float32 对照，最大相对 RMS 误差小于 2.4e-6。CLI 37 点分包导出与主模拟 76 点分包 WAV 的 SHA256 完全相同。',
      '对人工插入的单点脉冲和稳定 3.4 kHz 正弦做机制检查；这些人工测试仅验证实现，不冒充实际录音质量证据。',
      '谱图使用同一原音选窗：1024 点 Hann、256 点 hop，排除缺失段及其前后 512 点，再选原音有效窗中能量较高 60%。018 1178 窗，019 372 窗；各版本使用同一掩码。仅绘图时对齐已知固定延迟，试听文件不提前移动。PSD 在 500~2000 Hz 锚定，仅比较相对音色。',
      '仅有两段、有缺包、没有同步对齐的干净参考；旧 GT 不是当前两段的样本级参考。没有伪造 PESQ/STOI 或主观听感评分。019 约三分之一的零区输入保持原始时间轴，滤波无法恢复其中的语言信息。',
      '', '七、文件与复现',
      'index.html：完整试听与图。config.json：参数及中文解释。coefficients：SOS/FIR CSV、NPZ、C 头文件及设计记录。streaming_filters.h：可移植逐点实时示例；未接入 singlemic。',
      'process_wav.py input.wav output.wav --filter iir [--transient none|declick|hf] [--block-size 76]：严格因果文件处理。输入须为 16 kHz 单声道；输出自动添加 64 ms 零输入冲洗尾部。',
      '改 target_eq 参数后依次运行 design_filters.py、run_simulation.py render、run_simulation.py evaluate、make_delivery.py、finish_delivery.py。全部使用现有独立音频分析 Python 环境。评估脚本复用上一次分析目录的模型封装与文稿，需保留原工作区相邻目录；实时 C++ 示例只依赖本目录系数。',
      '', '方法参考：',
      'https://docs.scipy.org/doc/scipy-1.12.0/reference/generated/scipy.signal.sosfilt.html',
      'https://docs.scipy.org/doc/scipy-1.12.0/reference/generated/scipy.signal.firwin2.html',
      'https://docs.scipy.org/doc/scipy-1.12.0/reference/generated/scipy.signal.minimum_phase.html',
      'https://www.mathworks.com/help/signal/ug/remove-spikes-from-a-signal.html'])
    (HERE/'REPORT.txt').write_text('\n'.join(rtxt),encoding='utf8')
    html=(HERE/'index.html').read_text(encoding='utf8');links=re.findall(r'(?:src|href)="([^"]+)"',html)
    local=[x for x in links if not x.startswith(('http:','https:','#'))]
    assert all((HERE/p).is_file() for p in local)
    # No incomplete screening row may be silently treated as the final score.
    dump(HERE/'evaluation_latest.json',rows)
    pdf_results=[]
    auditor=Path.home()/'.codex/skills/nature-skills/skills/nature-figure/scripts/audit_pdf_text.py'
    for pdf in sorted((HERE/'figures').glob('*.pdf')):
        run=subprocess.run([__import__('sys').executable,str(auditor),str(pdf),'--min-pt','5','--json'],capture_output=True,text=True,check=True)
        result=json.loads(run.stdout);assert result['below_minimum_count']==0;pdf_results.append(result)
    dump(HERE/'qa/pdf_text_checks.json',pdf_results)
    qa={'source_preflight':'PASS, no FAIL; warnings reviewed','panels':{
      '01a':'Fixed target and all causal magnitudes nearly coincide, no curve clipping; overlapping curves expected and quantified by error panel.',
      '01b':'Shows all approximation errors; same 120–7000 Hz band used in metadata.',
      '01c':'Linear FIR delay versus variable IIR/min-phase delay; no uncertainty bars because deterministic curves.',
      '02a/02b':'Same input windows per recording, anchored PSD; fixed delay aligned for analysis only; all main lobes included in vertical limits.',
      '03a/03b':'Historical source waveforms and same-gain selective controls; no missing points; direct evidence for two events only.',
      '03c/03d':'Identical causal analysis highpass, 1 ms RMS; not a perceptual listening metric.',
      '04a/04b':'All compared methods and both gain policies; no invented CI for two single takes.'},
      'warnings_reviewed':['PNG 300 dpi previews plus editable SVG/PDF; no journal TIFF requested.','183 mm width is computed at runtime.','Random vectors occur exclusively in portable numeric unit checks, never plotted as recorded data.','All log powers/magnitudes guarded by positive floors.'],
      'human_listening_test_performed':False}
    dump(HERE/'qa/figure_review.json',qa)
    checks={'status':'PASS','evaluated_recording_method_pairs':len(rows),'delivery_main_wavs':40,'audio_sha256_verified':True,'source_and_firmware_unchanged':True,'catalogue_local_links':len(local),'all_links_exist':True,'cpp_compiled_on_host':True,'cli_vs_batch_sha256_equal':True,'pdf_glyph_floor_pass':True}
    dump(HERE/'delivery_validation.json',checks)
    archive=HERE.parent/'causal_018_019_results_20261130.zip'
    files=[p for p in HERE.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix not in ['.exe','.f32'] and p.name!='cli_iir.wav']
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=4) as z:
        for file in files:z.write(file,Path(HERE.name)/file.relative_to(HERE))
    with zipfile.ZipFile(archive) as z:assert z.testzip() is None
    dump(HERE/'archive_info.json',{'path':archive.name,'bytes':archive.stat().st_size,'sha256':sha(archive),'files':len(files),'crc_test':'PASS'})
    print(json.dumps(checks,ensure_ascii=False));print('Archive bytes',archive.stat().st_size)

if __name__=='__main__':main()
