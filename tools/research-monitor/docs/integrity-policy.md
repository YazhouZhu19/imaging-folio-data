# Imaging Folio 论文与项目核查

## 删除发生在哪里

采集器先核实档案完整性，之后运行 `npm run integrity:apply`。核查模块按记录 ID 合并候选证据，在生成活动档案、检索、排名、分析和地图前删除符合条件的条目。删除只影响本系统的记录。个人笔记、外部 GitHub 仓库和历史 Git 版本保持原样。新闻不继承文中提到的论文或仓库的状态。

每次构建都会重新检查源档案。仍有应删除记录时中止发布。新生成的公开目录也会剔除含已删除 ID 的上一代分片，防止上一版缓存重新提供原文。当前排除记录见 [ledger.json](../data/integrity/ledger.json)。该文件保留标识、日期、规则和证据，未复制原文或作者信息。Git 中已保存的旧版源分片可用于恢复。对新采集但从未提交过的记录，需从原出处重新获取。

## 两条独立的删除规则

**出版状态**。用原文 DOI、PMID 和 [Crossref Retraction Watch](https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/) 精确连接。另从 PubMed 分时段检索 Retracted Publication 类型，在本机取 PMID 交集，再取回 XML 核对原文类型和标识。按 [NLM 的出版类型规范](https://www.nlm.nih.gov/bsd/policy/errata.html)区分原文、通知与更正。存在标识冲突、同日恢复、更新的恢复发表时先保留。通知自身、相似标题、正文引用、arXiv 的关联出版 DOI 均不触发原文删除。撤稿包括重复发表等原因，不推断动机。

**证据评分**。每组只取最高一项，合计上限 100。至少有两组达到强证据条件且总分达到 80 才自动移除。数据不完整、无开源代码、无法获得患者数据、文章文风均为零分。分值、90 天的图版与引用强证据时限、阈值均为本项目初始工程选择，未用标注样本校准，不能解释为造假概率。规则参考 [Frontiers 的工具对照评测](https://www.frontiersin.org/whats-new/paper-mills-benchmark)及下列公开研究。不同工具的结果可能相关，不宜把命中次数等同于独立证据数量。

| 检查 | 需要复核 | 强证据 |
|---|---|---|
| [图版查重](integrity-images.md) | 局部相似或跨研究复用计 10 分 | 同一工作有至少两组相互独立的整图重复，像素相似度至少 0.995，计 35 分。同一底图的连通分量只计一次 |
| [引文身份](integrity-references.md) | 署名、标识等明确不符计 15 分。未找到或歧义计 0 分 | 至少两条不共享标识的显式引用，其 DOI 指向明显不同的作品，且二次检索一致支持替代文献，计 45 分 |
| [实验复算](integrity-repro.md) | F1、复现或论文与项目差异等计 15 分 | 单项比例与明确标注的计数在扣除舍入后仍相差至少 5 个百分点，分母至少 20，且没有发现口径歧义，计 45 分 |

同一工作出现 2 组图版重复与 1 处强计数矛盾合计 80 分。仅有引文身份强冲突和一般数值疑点共 60 分，留在复核清单。即使同一数值问题被重复报告，也不累计。单独的划分风险与既有摘要置信区间规则继续提示复核，不参与自动删除。项目必须有自身证据，论文被撤稿不会连带删除通用工具、复现仓库、批评或讨论。项目引文强证据仅绑定内容一致的 README。高风险排除使用版本内容指纹，相关文本变化后重新判断。

## 运行与核对

在数据仓库 tools/research-monitor 中执行以下命令。构建环境需要 Node 22.13 或更高版本。图片扫描使用单独的 Python 3.11 或 3.12 虚拟环境。

```sh
node --import tsx scripts/snapshot-cli.ts export data/papers.json "$TMPDIR/folio.json"
python3 scripts/integrity_pubmed.py --papers "$TMPDIR/folio.json" --output data/integrity/pubmed.json
python3 scripts/publication_updates.py --papers "$TMPDIR/folio.json" --csv "$TMPDIR/retraction-watch.csv" --ledger data/integrity/ledger.json --output data/publication-updates.json
python3 scripts/integrity_references.py --papers "$TMPDIR/folio.json" --data data --previous data/integrity/references.json --output data/integrity/references.json --full --cache "$TMPDIR/refs.json" --max-requests 120
python3 -m pip install --only-binary=:all: -r scripts/integrity-images-requirements.txt
python3 scripts/integrity_images.py --papers "$TMPDIR/folio.json" --previous data/integrity/images.json --data data --all --new-only --workers 12 -o data/integrity/images.json
python3 scripts/integrity_repro.py --data data --runs data/integrity/runs.json --output data/integrity/repro.json
npm run integrity:preview
npm run integrity:apply
npm run build:data
```

全库扫描覆盖候选档案中每一篇论文和每一个 GitHub 项目。运行示例需要提前下载 [Retraction Watch 的公开 CSV](https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv)。每轮新采集在临时目录中先比对历史记录，优先处理新增和材料有变化的条目，更新两份撤稿索引，检查全部本地引文、图版来源和实验材料，再执行删除。图版和引文的外部请求按进度续查。常规任务处理所有新增图版来源，另处理最多 200 个积压来源，引用查询按批进行。手动发布的 deep 选项可继续整库的像素比对和最多 120 个书目批量请求。公开书目缓存可跨轮恢复，缺失时不会将之前核验的结果清零。

入库校验要求三个模块的档案哈希和记录数一致，且两份撤稿索引都覆盖当前原文标识集合。校验失败时不发布候选档案。活动档案、证据与排除清单绑定在 admission.json 中，构建时有一项变化就必须重新核查。独立页面 /research-monitor/integrity/ 按发布清单校验 integrity-report.json，区分本期扫描数、累计移除、可查材料、处理失败与排队状态。单篇只要实际比较过一张图或一条引用即计入该项覆盖，部分完成另行说明。公开发布包接近体积上限时，只清理旧版独有的兼容分片。

图片扫描不存储图像原件。已有图版可按模块文档导入 `data/integrity/local-images.json`。请只导入允许处理的公开图版，不要在公开仓库提交患者资料。独立实验需要同协议、同划分、同阈值的运行结果。默认不执行外来代码或读取不可信 pickle。

需要纠正误判时，先找出具体原因，更新来源或修正规则并补回归测试。对内容没有变化的高风险记录，在恢复原文前从排除清单中移除相应指纹。已有恢复发表通知时，重新采集并核对原文，若其他来源仍有冲突则进入复核。单次发生异常大批量移除时构建会报错，防止上游格式变化污染全库。
