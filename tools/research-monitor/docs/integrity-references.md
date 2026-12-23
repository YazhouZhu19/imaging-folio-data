# 医学影像论文和开源项目的引文核查

## 适用范围

每轮以 `--full` 读取完整论文快照及 GitHub 信号分片。论文检查摘要、原始摘要，项目检查描述、关联链接和公开 README 摘录。仅将明确写出的 DOI、arXiv 编号与结构化 BibTeX 用作线索。正文中相邻的链接与题名不会自动配对。系统未下载整库 PDF，也不能从书目身份推断文献是否支持原文论断。

[RefChecker](https://arxiv.org/html/2607.00738v2) 区分文献身份错误与普通字段偏差。[NeurIPS 的审核流程](https://blog.neurips.cc/2026/12/04/reflections-on-the-neurips-2026-main-track-review-process/)对程序标记结果开展复核。这里采用保守的字段比较规则，未将阈值校准成真实造假概率。查无结果、缺少字段、索引未收录、接口故障均不构成造假证据。

## 全库流程

1. 按论文原 DOI、PMID、arXiv 编号及规范化题名建立本地索引。排除自身 DOI、arXiv 版本及预印本附带的正式出版版本 DOI。每个条目内的重复指针只查一次，多义标识保持未决。逐分片核验校验和与条数。结构化 BibTeX 要求可比题名和首位作者。截断条目不得作为强冲突。
2. 用 [Crossref 的 DOI 过滤器](https://www.crossref.org/documentation/retrieve-metadata/rest-api/rest-api-filters/) 和 [PubMed EFetch](https://www.ncbi.nlm.nih.gov/sites/books/NBK25499/) 分批读取公开书目。新 ID 优先，其余队列按缓存进度继续。对同一论文，若源题名与登记题名相似度低于 0.60，停用该来源。书目缺失且有 PMID 时按剩余预算补查 [Europe PMC](https://europepmc.org/RestfulWebService) 首 100 条索引记录。若服务声明的总数超过返回条数，报告保留总数并显示覆盖缺口。
3. 检查各来源返回的所有引文，不在书目内抽样。对重复的 DOI 或规范化题名去重。优先使用本地精确匹配，再批量核对被引 DOI、PMID 及 [DataCite](https://support.datacite.org/docs/api-get-doi) 的 arXiv 登记记录。预算受限时按新增项和被引次数推进。只有裸链接时单列注册信息命中，不能将它计为已核对题名与作者的引文。
4. Crossref 的结构化题名须至少四个词且不少于 20 个规范化字符。相似度为词集合 Dice 系数的 55% 加字符序列匹配率的 45%。DOI 指向的题名相似度至少 0.90 且无明确作者矛盾，或相似度至少 0.80 且作者相符，才可直接通过。PubMed 非结构化 Citation 要求目标 PMID 的完整规范化题名和作者姓氏都出现在原记录中。无法比对的自由文本只记未决，不产生冲突。
5. 作者不符且题名接近时，核对集体署名、近似拼写和索引自动补配等情形，证据不足保留未决。显式 arXiv DOI 与 eprint 去版本后不同是普通疑点。可疑题名按预算在两个服务各检索最多五条候选。若多个不同 DOI 的相似度至少 0.86，保留歧义。明确关联版本不计冲突。
6. 强冲突要求出版方或完整 BibTeX 明确写出的 DOI 指向另一作品，题名相似度低于 0.35，署名明确不符。还须在 Crossref 和 Europe PMC 找到相同替代 DOI，其题名相似度至少 0.95、作者吻合、年份相差至多一年，原题名至少六个词。近似 DOI、共享标识不计独立强冲突。[两项索引可能共享上游数据](https://blog.europepmc.org/2026/01/europe-pmc-2025-a-year-in-review.html)，仍需检查原始材料。

## 运行与恢复

在 `tools/research-monitor` 目录使用 Python 3.9 或更高版本。传入 snapshot-cli 导出的全量 JSON。优先队列文件是本轮新增或变更 ID 组成的 JSON 字符串数组，无变更时可省略。初次可不提供 previous。输出通过临时文件原子替换。

```sh
python3 scripts/integrity_references.py --full \
  --papers /tmp/folio-archive.json --data data \
  --priority /tmp/new-paper-and-project-ids.json \
  --previous data/integrity/references.json \
  --output data/integrity/references.json \
  --cache /tmp/folio-cache/refs.json --max-requests 42
python3 -m unittest scripts.test_integrity_references
```

`--full` 不受旧版 `--max-papers`、`--max-projects` 和 `--per-paper` 的抽样上限影响。离线传 `--max-requests 0`。批量缓存 `refs.json.sqlite3` 在每批成功后提交，按 `--refresh-days` 刷新，默认 90 天。单项缓存 `refs.json` 保存 30 天。流水线应持久化两份缓存，避免重新下载。没有缓存时仍保留当前 ID、原标识及 README 哈希一致的既往结果，优先未核记录。发现无效来源或 README 变更时不得复用原判断。缓存只保留公开书目所需字段，不向外发送原始 README、摘要或项目名称。单次请求限最多 180 条，DataCite 最多 80 条。批次间隔至少 1.1 秒，串行执行，遇 403、429 或连续三次异常停止当轮联网。参考 [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication/) 与 [DataCite](https://support.datacite.org/docs/rate-limit) 限流说明。

## 指标

- `sourceHashes` 保存论文、信号清单的 SHA-256，供入库前检测快照是否改变。
- `summary.local` 统计所有论文与公开项目，包括无材料项。按论文和项目分别记录有材料、有指针的条目数、标识数、完整 BibTeX 数、本地命中、歧义、缺失、外部标识查询和登记题名命中数。不同记录引用同一指针时各计一次。外部核验可与本地命中重叠。
- `summary.online` 仅统计论文。`eligible` 包括有原 DOI、PMID 或可用结构化摘要引文的论文。`retrieved` 包括已返回空结果，`withBibliography` 为有书目，`withChecks` 为至少核对一条引文。若同一来源论文有多套重叠书目，逐套检查，汇总仅保留一套，优先保留有冲突证据或已核条数更多的结果。各索引的原始条数不能相加作为独立引文数。
- `complete` 表示所选书目全部条目均已比对，可能包含未决。`partial`、`noUsableTitles`、`noBibliography`、`pending`、`failed` 分别表示仍有未查条目、缺可比题名、未取得非空书目、尚待检索、检索失败。六类合计等于 eligible。身份可疑与未收录另有细分。
- `identified` 为所选书目的原始总数，`checked` 为实际核对的引文数，等于 `verified`、`unresolved`、`mismatches`、`conflicts` 之和。兼容字段 `sampled` 表示实际检查数。`summary.projectOnline` 使用同一口径，分母仅含有可比 BibTeX 的项目。`summary.requests` 只统计当前进程发出的请求，提前批量取回的缓存计入覆盖量。
