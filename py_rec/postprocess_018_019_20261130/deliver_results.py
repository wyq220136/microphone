"""Build an offline listening catalogue, complete scores and parameter manifest."""
import argparse
import csv
import html
import importlib.metadata
import shutil
import sys
from audio_core import *
from evaluate_candidates import records,groups,utility

NAMES={'source':'原音精确副本','gain':'仅等响对照','eq':'静态滤波与频率补偿','fade':'缺口边缘淡入淡出',
       'wiener':'频谱降噪','gtcrn':'神经降噪混合','compress':'动态压缩','deess':'动态高频抑制',
       'declick':'孤立脉冲抑制','plc':'短缺口合成掩蔽','compact':'仅供ASR的缺口压缩','wpe':'单通道WPE去混响','chain':'多种处理组合'}

def finals():
    path=HERE/'final_validation.jsonl';result={}
    if path.exists():
        for line in path.read_text(encoding='utf8').splitlines():
            r=json.loads(line);result[(r['candidate_id'],r['recording'])]=r
    return result

def select():
    by=groups(records());complete=finals()
    normal=[p for p in by.values() if p[0]['recipe']['kind'] not in ['compact','plc','source']]
    joint=min(normal,key=utility)
    cautious=[p for p in normal if p[0]['recipe']['kind']=='eq' and not p[0]['recipe'].get('eq',{}).get('peq') and not p[0]['recipe'].get('eq',{}).get('hp')]
    conservative=min(cautious,key=utility)
    result={'common_balanced_candidate':joint[0]['candidate_id'],'common_conservative_candidate':conservative[0]['candidate_id'],'policy':
        'Balanced: common timeline-preserving, nonsynthetic minimum mean(CER + .04*(4-SIG) + .04*(4-OVRL)) at screening. ASR: lowest measured SenseVoice CER, quality tie-break. Quality: highest screening OVRL while CER <= baseline + .05; excludes compaction and synthetic PLC. Conservative: no additional HP or low PEQ. Scores are in-sample. Full-window quality is reported separately, not conflated with screening.',
        'by_recording':{},'recommended_copies':[]}
    target=HERE/'recommended';target.mkdir(exist_ok=True)
    for n in [18,19]:
        allrows=[r for pair in by.values() for r in pair if r['recording']==n]
        base=next(r for r in allrows if r['candidate_id']=='01_loudness_control')
        row_joint=next(r for r in joint if r['recording']==n)
        row_conservative=next(r for r in conservative if r['recording']==n)
        asr=min(allrows,key=lambda r:(r['cer'],-r['dnsmos_ovrl']))
        eligible=[r for r in allrows if r['recipe']['kind'] not in ['compact','plc','source'] and r['cer']<=base['cer']+.05]
        quality=max(eligible,key=lambda r:r['dnsmos_ovrl'])
        result['by_recording'][str(n)]={}
        for role,r in [('balanced',row_joint),('asr',asr),('quality',quality),('conservative',row_conservative)]:
            item={k:r[k] for k in ['candidate_id','recipe','cer','audio_path','duration_s','duration_change_s','dnsmos_ovrl']}
            item['screening_dnsmos_ovrl']=item.pop('dnsmos_ovrl')
            item['full_validation']=complete.get((r['candidate_id'],n))
            result['by_recording'][str(n)][role]=item
        for role,r in [('balanced',row_joint),('asr',asr),('quality',quality),('conservative',row_conservative),('input_matched',base)]:
            name=f'{n:03d}_{role}.wav';dest=target/name;shutil.copy2(HERE/r['audio_path'],dest)
            result['recommended_copies'].append({'path':dest.relative_to(HERE).as_posix(),'candidate_id':r['candidate_id'],'recording':n,'sha256':sha(dest)})
    dump(HERE/'final_selection.json',result)
    return result

def params(recipe):
    out=[];c=recipe.get('eq',{})
    if c.get('hp'):out.append(f"高通 {c['hp']} Hz / 2阶")
    for key,label in [('peq','附加PEQ'),('shelf','高频棚架'),('presence','存在感PEQ')]:
        if c.get(key):
            v=c[key];out.append(f"{label} {v['fc']:g} Hz, {v['gain']:+g} dB"+(f", Q={v['q']:g}" if 'q' in v else ''))
    if c.get('inverse_cap'):out.append(f"MA3有限补偿 ≤{c['inverse_cap']:g} dB")
    if c.get('lp'):out.append(f"低通 {c['lp']} Hz / 2阶")
    for key,value in recipe.items():
        if key not in ['id','kind','label','family','eq','grid_id','spectral_proxy_score']:out.append(f'{key}={value}')
    return '；'.join(out) or '无附加频谱处理'

def catalogue(selection):
    rows=records();by=groups(rows);fv=finals();summary=json.loads((HERE/'global_search_summary.json').read_text(encoding='utf8'))
    diag=json.loads((HERE/'source_diagnostics.json').read_text(encoding='utf8'))
    fields=['candidate_id','recording','method','label','parameters','cer','errors','reference_characters','cer_strict',
            'screening_dnsmos_sig','screening_dnsmos_bak','screening_dnsmos_ovrl','paraformer_cer','full_dnsmos_sig',
            'full_dnsmos_bak','full_dnsmos_ovrl','dnsmos_p808','duration_s','duration_change_s','output_lufs_estimate',
            'output_true_peak_estimate','audio_path','spectrum_path','recipe_json','sha256','sensevoice_text','paraformer_text']
    table=[]
    for r in rows:
        full=fv.get((r['candidate_id'],r['recording']),{})
        item={k:r.get(k) for k in fields if k in r}
        item.update(method=NAMES[r['recipe']['kind']],parameters=params(r['recipe']),recipe_json=json.dumps(r['recipe'],ensure_ascii=False),
                    screening_dnsmos_sig=r['dnsmos_sig'],screening_dnsmos_bak=r['dnsmos_bak'],screening_dnsmos_ovrl=r['dnsmos_ovrl'],
                    spectrum_path='figures/candidate_'+r['candidate_id']+'.png',sensevoice_text=r['text'],
                    **{k:r['normalization'][k] for k in ['output_lufs_estimate','output_true_peak_estimate']})
        for source,dest in [('paraformer_cer','paraformer_cer'),('paraformer_text','paraformer_text'),('dnsmos_sig','full_dnsmos_sig'),('dnsmos_bak','full_dnsmos_bak'),('dnsmos_ovrl','full_dnsmos_ovrl'),('dnsmos_p808','dnsmos_p808')]:item[dest]=full.get(source)
        table.append(item)
    with (HERE/'all_scores_and_parameters.csv').open('w',encoding='utf-8-sig',newline='') as file:
        w=csv.DictWriter(file,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(table)
    dump(HERE/'all_parameters.json',[p[0]['recipe'] for p in by.values()])
    e=html.escape
    def player(path):return f'<audio controls preload="none" src="{e(path)}"></audio><a href="{e(path)}" download>下载 WAV</a>'
    def metric(r):
        full=fv.get((r['candidate_id'],r['recording']),{})
        return f"CER {100*r['cer']:.1f}%；筛选 DNSMOS {r['dnsmos_ovrl']:.3f}"+(f"；复核 {full['dnsmos_ovrl']:.3f}；Paraformer CER {100*full['paraformer_cer']:.1f}%" if 'paraformer_cer' in full else '')
    rec=[]
    for n in [18,19]:
        for role,title in [('balanced','共同参数均衡版'),('asr','本段 SenseVoice 最低字错率'),('quality','本段模型音质得分优选'),('conservative','保守补偿：不追加高通或低频PEQ')]:
            item=selection['by_recording'][str(n)][role];r=next(r for r in by[item['candidate_id']] if r['recording']==n)
            note=' <strong>已压缩缺口，时长改变，供 ASR 对照。</strong>' if r['recipe']['kind']=='compact' else (' <strong>含短缺口合成音，未恢复缺失词语。</strong>' if r['recipe']['kind']=='plc' else '')
            rec.append(f'<article><h3>{n:03d} · {title}</h3><p>{e(params(r["recipe"]))}{note}</p><p>{e(metric(r))}</p>{player(f"recommended/{n:03d}_{role}.wav")}<p>方案编号 {e(r["candidate_id"])}</p></article>')
    candidates=[]
    ordered=sorted(by.values(),key=utility)
    for rank,pair in enumerate(ordered,1):
        pair=sorted(pair,key=lambda r:r['recording']);recipe=pair[0]['recipe'];cid=pair[0]['candidate_id']
        content=''.join(f'<div><h4>{r["recording"]:03d}</h4><p>{e(metric(r))}；时长 {r["duration_s"]:.3f} s</p>{player(r["audio_path"])}<details><summary>识别文本</summary><p>{e(r["text"])}</p></details></div>' for r in pair)
        candidates.append(f'<details class="candidate" data-search="{e(cid+" "+NAMES[recipe["kind"]]+" "+params(recipe))}"><summary>{rank:03d} · {e(NAMES[recipe["kind"]])} · {e(cid)} · CER {100*pair[0]["cer"]:.1f}% / {100*pair[1]["cer"]:.1f}%</summary><p>{e(recipe["label"])}</p><p>{e(params(recipe))}</p><div class="twocol">{content}</div><p><a href="spectra/{e(cid)}.csv">频谱数据 CSV</a></p><img loading="lazy" src="figures/candidate_{e(cid)}.png" alt="{e(cid)} spectra"></details>')
    counts={k:sum(p[0]['recipe']['kind']==k for p in by.values()) for k in NAMES}
    category_rows=[]
    for kind,count in counts.items():
        if not count:continue
        pair=sorted(min([p for p in by.values() if p[0]['recipe']['kind']==kind],key=utility),key=lambda r:r['recording'])
        category_rows.append({'method':NAMES[kind],'kind':kind,'candidate_count':count,'joint_candidate':pair[0]['candidate_id'],
            'cer18':pair[0]['cer'],'cer19':pair[1]['cer'],'screening_ovrl18':pair[0]['dnsmos_ovrl'],
            'screening_ovrl19':pair[1]['dnsmos_ovrl'],'utility':utility(pair),'parameters':params(pair[0]['recipe'])})
    with (HERE/'category_comparison.csv').open('w',encoding='utf-8-sig',newline='') as file:
        writer=csv.DictWriter(file,fieldnames=list(category_rows[0]));writer.writeheader();writer.writerows(category_rows)
    body=f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>018 / 019 离线处理测试</title>
<style>body{{max-width:1150px;margin:30px auto;padding:0 22px;font:16px/1.65 "Segoe UI","Microsoft YaHei",sans-serif;color:#21313a;background:#fafbf9}}h1,h2{{line-height:1.35}}a{{color:#176781}}audio{{display:block;width:100%;max-width:480px}}article,.candidate{{background:white;border:1px solid #d2dce0;border-radius:8px;padding:16px;margin:16px 0}}.twocol{{display:grid;grid-template-columns:1fr 1fr;gap:22px}}summary{{cursor:pointer;font-weight:600}}img{{width:100%;height:auto}}strong{{color:#94531e}}input{{font:inherit;padding:10px;width:92%}}table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #d2dce0;text-align:left;padding:7px}}@media(max-width:720px){{.twocol{{display:block}}}}</style>
<h1>018 / 019：离线处理、识别与频谱对比</h1><p>2026-11-30。固件及原始 WAV 未改动。所有识别与音质模型均在本机运行。</p>
<p><b>先听共同参数均衡版，再比较 ASR 优选与模型音质优选。</b>除“原音精确副本”外，输出以恒定增益匹配到 −23 LUFS，真峰值上限 −1.5 dBTP。原音也提供同响度对照；更响不等于更好。</p>
<p><strong>019 的 {diag['19']['missing_seconds']:.3f} 秒（{100*diag['19']['missing_fraction']:.2f}%）为连续整包补零；018 为 {1000*diag['18']['missing_seconds']:.0f} ms。EQ、降噪及短缺口合成均无法恢复缺失词语。</strong></p>
<p>静态参数网格共 {summary['total_unique_configs']:,} 组，其中 {summary['feasible_configs']:,} 组满足筛选约束；全部用频谱代理目标穷举。随后 {len(by)} 个方案、{len(rows)} 段实际输出进入 SenseVoice + DNSMOS 验证，并导出音频。实际 CER 未对全部网格逐项穷举。两段均用于调参，结果是样本内成绩。</p>
<p><a href="report.txt">详细报告</a> · <a href="PARAMETERS.txt">中文参数说明</a> · <a href="category_comparison.csv">各类方案对比</a> · <a href="all_scores_and_parameters.csv">全部成绩与参数 CSV</a> · <a href="all_parameters.json">可复现配方 JSON</a> · <a href="global_grid_scores.csv.gz">55.6 万组频谱筛选分数</a> · <a href="global_grid.json">网格与目标定义</a></p>
<h2>优选试听</h2>{''.join(rec)}<h2>等响原音对照</h2><div class="twocol"><div><h3>018</h3>{player('recommended/018_input_matched.wav')}</div><div><h3>019</h3>{player('recommended/019_input_matched.wav')}</div></div>
<h2>关键图</h2><p>频谱排除了碰到补零的窗，使用原音选定的同一批有效窗口；曲线按 500–2000 Hz 平均对数功率锚定，因此比较的是频谱形状。Older GT 是不同句子、不同次录音的历史先验，不能当作这两段的真值传递函数。缺口压缩版采用新时间轴，图中已标明。</p>
<img src="figures/00_source_diagnostics.png" alt="Source diagnostics"><img src="figures/02_recommended_spectra.png" alt="Recommended spectra"><img src="figures/01_all_candidate_tradeoffs.png" alt="All candidate tradeoffs">
<h2>全部方案（包括无改善及变差的对照）</h2><p>按筛选综合目标排序。类别数量：{e('；'.join(NAMES[k]+' '+str(v) for k,v in counts.items() if v))}。DNSMOS 是模型估计，非真人听评。</p><input id="filter" placeholder="筛选，例如 PEQ、去混响、GTCRN、方案编号或频点">
{''.join(candidates)}<script>document.querySelector('#filter').addEventListener('input',e=>{{const q=e.target.value.toLowerCase();document.querySelectorAll('.candidate').forEach(d=>d.hidden=!d.dataset.search.toLowerCase().includes(q))}});document.querySelectorAll('audio').forEach(a=>a.addEventListener('play',()=>document.querySelectorAll('audio').forEach(b=>{{if(a!==b)b.pause()}})));</script></html>'''
    (HERE/'index.html').write_text(body,encoding='utf8')
    return counts

def report(selection,counts):
    by=groups(records());full=finals();diag=json.loads((HERE/'source_diagnostics.json').read_text(encoding='utf8'))
    lines=['018 / 019 离线后处理测试报告（2026-11-30）','',
      '本次未修改 singlemic 固件、Python 接收器及原始录音。处理只写入本实验目录。',
      '音频已包含采集时的 3 点滑动平均、350 Hz / 200 Hz 带宽 / −6 dB PEQ、原有高通与高频增强；本实验配方是在此基础上追加，不能再次当作原始麦克风信号。','',
      '主要问题：',
      f"018：{diag['18']['duration_s']:.3f} s，仅 1 处 38 ms 整包补零。019：{diag['19']['duration_s']:.3f} s，100 处连续零段，合计 {diag['19']['missing_seconds']:.3f} s，占 {100*diag['19']['missing_fraction']:.2f}%。零段长度及起点符合 76 帧数据包，且接收器源码对丢包写零。没有该次接收日志，不能据 WAV 定位具体是设备端还是链路端丢弃。",
      '两段在 5.333 kHz 附近都有深陷，符合 16 kHz 下 3 点滑动平均的第一个零点。有限补偿可抬升零点附近，但无法逆转零点信息丢失。继续堆叠高频增益可能放大噪声、边界突变和齿音。',
      'perceptual_diagnostics.csv 另记录补零边界单样本振幅跳变、有效片段峰均比及频段能量比。这些是可解释的描述量，不能直接当作听感分数；淡化令跳变量变小也不等于缺失语音已修复。',
      '删除补零直接拼接、逐样本脉冲替换等操作会破坏原滑动平均的频谱零点结构，并可能引入宽带边界能量。频谱上深陷被填平，不能据此认定恢复了高频辅音；需要同时检查缺口、识别和听感。',
      '静态均衡只能改变各频率的增益，不能把真实变调、时变共振、丢失的语音或混响拖尾完全消掉。',
      '', '搜索范围与诚实边界：',
      '555,968 个去重静态参数组合均被频谱代理目标穷举，471,780 个满足筛选约束；所有分数保存在 global_grid_scores.csv.gz。包含 HP/LP、可正负增益 PEQ、高频棚架、存在感 PEQ、上限约束的 MA3 逆补偿。频谱目标以历史 7 个 GT 的相对谱形作先验，并惩罚大增益，不是字错率或听感本身。',
      f"实际完整渲染并通过 SenseVoice / DNSMOS 评测的有 {len(by)} 个方案，每方案两段，共 {2*len(by)} 个 WAV。还测试了："+'；'.join(NAMES[k]+f'（{v} 组）' for k,v in counts.items() if v),
      '初筛入围由各类别最优、全局好分数中频响有差异的方案及固定 Sobol 覆盖样本组成；再按实际 CER / 模型音质优选局部细化。降噪、动态、去混响等算法仅在文件中声明的有限网格中对照，未声称穷尽所有算法或获得全空间最低 CER。',
      '另对固定类别优选参数做了 WPE / 降噪 / 动态压缩 / 2 ms 边缘淡化的 2^4 开关组合穷举：原有空处理与 4 个单项，加上 11 个多步骤组合。这里只穷举开关交互，内部参数先由独立对照确定，不等于全部非线性参数的联合全局最优。',
      '还加入了不追加低频 PEQ、350 Hz 正增益部分回补、350/450/550 Hz 温和削减等主瓣保护对照。conservative 版在不追加高通或低频 PEQ 的静态候选中选共同 J 最低者，用于对比直接削减低频主瓣的听感取舍。',
      'static EQ 以分段反射补边的零相位 FFT 幅度响应渲染；是离线后处理，不能把结果直接等同于相位、状态和延迟不同的实时 IIR 实现。HP/LP 为 2 阶 Butterworth 幅度，PEQ/棚架为 RBJ 形式；附加 PEQ 使用 Q 参数，区别于固件的 Hz 带宽参数。','',
      '评测规则：',
      '共同均衡版在保留时间轴的实际候选中最小化两段平均 J=CER+0.04×(4−SIG)+0.04×(4−OVRL)，其中 CER 取小数。另分别给出每段最低主 CER 版和模型音质优选版；音质版要求主 CER 不劣于等响输入超过 0.05，再最大化筛选 OVRL。这是明确的工程筛选规则，不是已验证的人耳效用函数。',
      '共同均衡版与模型音质优选版均排除删除缺口和合成 PLC，避免用改变时长或重复音色取得的高分代替保留内容的改善；这些实验仍完整保存在全部方案中。',
      '参考文本为用户提供的两段，分别对应 018 / 019。计算 CER 前去标点及空白，并统一 1万+→一万多、2万/二万→两万 等数字读法；同时保留不做该数字归一的严格 CER。没有把参考文本作为识别提示或热词。',
      'SenseVoiceSmall int8 是搜索用主识别器。入围用 Paraformer-small int8 独立交叉检查，并重复 SenseVoice 以检查结果稳定性。Paraformer 对整段超过 30 s 音频出现空输出，故统一采用不重叠 10 s 分段，所有候选固定同一策略；切点本身可能增加错误。Whisper tiny 也跑了原音对照，但两段 CER 接近 100%，故不适合作为这里的有效排序依据；其失败输出仍保留。',
      '所有输出均重新从实际 PCM24 文件读回后评测。筛选 DNSMOS 使用 3 s 步进，最终入围使用 Microsoft 参考脚本的 1 s 步进和窗口计数，并附 P808；两种窗口策略分别标记，不混作同一排名。MOS 均为模型预测，不代表真人听感评审。',
      '除精确原音副本外，使用恒定增益到 −23 LUFS、−1.5 dBTP 上限，未以自动增益掩盖优劣。真实达到的响度、峰值、时长、配方、哈希均在表中。',
      '没有 018 / 019 同步无失真干净参考，因此不计算 STOI/PESQ/SI-SDR；此前 GT 不是本次同时间轴的干净目标。只有两段参与优化，无法证明新录音泛化。','', '推荐与复核结果：']
    with (HERE/'category_comparison.csv').open(encoding='utf-8-sig') as file:category=list(csv.DictReader(file))
    lines+=['','类别对照（每类取共同 J 最低的已评测方案；完整分数见 category_comparison.csv）：']
    for row in category:
        lines.append(f"{row['method']}，{row['candidate_count']} 组；类别共同优选 {row['joint_candidate']}；018/019 CER {100*float(row['cer18']):.2f}% / {100*float(row['cer19']):.2f}%；筛选 OVRL {float(row['screening_ovrl18']):.3f} / {float(row['screening_ovrl19']):.3f}。")
    for n in [18,19]:
        base=next(r for r in by['01_loudness_control'] if r['recording']==n)
        lines+=['',f"{n:03d} 等响输入 SenseVoice CER：{100*base['cer']:.2f}%（{base['errors']}/{base['reference_characters']} 字符编辑错误）。"]
        for role,label in [('balanced','共同参数均衡版'),('asr','本段主识别器最低 CER'),('quality','模型音质优选版'),('conservative','不追加高通或低频 PEQ 的保守版')]:
            item=selection['by_recording'][str(n)][role];f=full.get((item['candidate_id'],n),{})
            lines+=[f"{label}：recommended/{n:03d}_{role}.wav；方案 {item['candidate_id']}；主 CER {100*item['cer']:.2f}%；时长变化 {item['duration_change_s']:+.3f} s。",'配方：'+params(item['recipe'])]
            if f:
                lines.append(f"复核：DNSMOS SIG {f['dnsmos_sig']:.3f} / BAK {f['dnsmos_bak']:.3f} / OVRL {f['dnsmos_ovrl']:.3f}；P808 {f['dnsmos_p808']:.3f}；Paraformer CER {100*f['paraformer_cer']:.2f}%；重复主 CER {f['sensevoice_repeat_cer']}。")
            if item['recipe']['kind']=='compact':lines.append('此版删除补零并拼接有效音频，时长改变，只能作为 ASR 前端实验，不是丢失语音的恢复。')
            if item['recipe']['kind']=='plc':lines.append('此版以周期重复合成音掩蔽短缺口；不是原本丢失的音节或词语。')
    lines+=['','优先建议：019 需要先解决采集/传输丢包；后处理只能有限改善。018 更适合用有限频率补偿与温和处理比较，不建议盲目再削宽带中低频或追平深陷。请用 index.html 中的等响原音做对听，并在新录音上复测；“模型音质优选”不是已确认的人耳最优。','',
      '文件导航：index.html 为全方案试听入口；recommended 是快捷副本；audio/018 与 audio/019 含全部实际候选；figures/candidate_*.png 每个方案均有双段频谱；spectra 含每张图的 CSV；all_scores_and_parameters.csv 含参数、识别文本、CER、MOS、时长、峰值与路径；global_grid*.json/csv.gz/npy 可复现全网格。','',
      '方法来源：',
      'SenseVoice: https://k2-fsa.github.io/sherpa/onnx/sense-voice/pretrained.html',
      'Paraformer: https://k2-fsa.github.io/sherpa/onnx/pretrained_models/offline-paraformer/paraformer-models.html',
      'DNSMOS: https://github.com/microsoft/DNS-Challenge/blob/master/DNSMOS/dnsmos_local.py',
      'GTCRN: https://github.com/Xiaobin-Rong/gtcrn',
      'WPE: https://github.com/fgnt/nara_wpe','']
    (HERE/'report.txt').write_text('\n'.join(lines),encoding='utf8')

def provenance():
    versions={name:importlib.metadata.version(name) for name in ['numpy','scipy','soundfile','sherpa-onnx','sherpa-onnx-core','onnxruntime','librosa','numba','llvmlite','soxr','audioread','nara-wpe','matplotlib']}
    (HERE/'requirements_audio_eval.txt').write_text('\n'.join(f'{k}=={v}' for k,v in versions.items())+'\n',encoding='utf8')
    models=[]
    source=json.loads((CACHE/'download_sources.json').read_text(encoding='utf8'))
    for path in CACHE.glob('**/*'):
        if path.suffix=='.onnx' or path.name in ['tokens.txt','tiny-tokens.txt']:
            url=source.get(path.name)
            if 'sense-voice' in str(path):url=source.get('sensevoice_int8.tar.bz2')
            if 'whisper-tiny' in str(path):url='https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-tiny.tar.bz2'
            if 'paraformer-zh-small' in str(path):url='https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-paraformer-zh-small-2024-03-09.tar.bz2'
            if path.name=='gtcrn_simple.onnx':url='https://github.com/k2-fsa/sherpa-onnx/releases/download/speech-enhancement-models/gtcrn_simple.onnx'
            models.append({'file':path.relative_to(CACHE).as_posix(),'bytes':path.stat().st_size,'sha256':sha(path),'source':url})
    ffmpeg=subprocess.run([shutil.which('ffmpeg'),'-version'],capture_output=True,text=True,check=True).stdout.splitlines()[0]
    dump(HERE/'runtime_and_model_provenance.json',{'versions':versions,'python':sys.version,'ffmpeg':ffmpeg,'models':models,'audio_uploaded':False})

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8')
    p=argparse.ArgumentParser();p.add_argument('stage',choices=['select','all']);args=p.parse_args()
    selection=select()
    if args.stage=='all':
        available=finals()
        missing=[(item['candidate_id'],int(n)) for n,roles in selection['by_recording'].items() for item in roles.values()
                 if 'paraformer_cer' not in available.get((item['candidate_id'],int(n)),{})]
        if missing:
            print('Completing validation of selected outputs: '+str(missing),flush=True)
            subprocess.run([sys.executable,str(HERE/'final_validate.py'),'shortlist'],cwd=HERE,check=True)
            selection=select()
        counts=catalogue(selection);report(selection,counts);provenance()
    print(json.dumps({'balanced_id':selection['common_balanced_candidate'],'outputs':len(records())}),flush=True)
