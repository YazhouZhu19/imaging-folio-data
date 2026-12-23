# 医学影像论文与项目的图片查重

## 设计依据

[SILA](https://pmc.ncbi.nlm.nih.gov/articles/PMC9622827/) 区分图内复制与跨文献复用。[PLOS ONE 的跨论文图像研究](https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0312666)将局部特征匹配、位置关系和复用来源联系起来。[ASM 的 Imagetwin 使用经验](https://journals.asm.org/doi/full/10.1128/mbio.01990-25)指出，共用对照、组图失误和内容重复需要结合原图、图注与作者说明判断。本模块借鉴这些公开方法，具体算法和阈值由 Imaging Folio 自行选定，未经造假率校准。相似度只表示像素的相关性。

## 扫描流程

1. 对可读、具有足够纹理的 PNG、JPEG 或 WebP 图版比较解码后的彩色像素摘要。低于 96 像素、超过 8 MB 或 1600 万像素的图版跳过。灰阶下 32 个分箱的信息熵低于 2.25 位时，简单掩码、表格及大量空白往往被排除，真实的低对比度图像也可能漏检。
2. 对整图计算低频离散余弦变换的 256 位指纹，比较四个直角旋转和镜像形成的八种方向。汉明距离至多 24 且长宽比误差不超过 4% 时，再比较归一化后的灰阶像素和高频细节。相关系数分别至少为 0.982、0.73 才记录近重复。
3. 对同一作品内每一对图片和单图内部比较 SIFT 特征。候选须通过最近邻距离比 0.72 和 RANSAC 的旋转、平移、等比缩放模型，允许 2.5 像素重投影误差。至少 14 对内点、12 个不同位置、凸包面积分别覆盖图版的至少 2% 和 7%，再做配准。共享区域的灰阶和细节相关系数至少为 0.94、0.73。单图内排除近邻和重叠区域，记录最先通过的一组证据。局部区域用原图相对坐标 `[xMin, yMin, xMax, yMax]` 表示。
4. 同图内相似度低于 0.99，且该图片自身 XML 图注明确比较同一样本的多种算法结果时，证据转入 `explained`。跨图和完全相同的图仍保留复核。公开数据集、共同基线、分割掩码、图像去噪对照及同一研究的预印本与期刊版本均可能出现合理复用。图片匹配无法确定谁先发布，也无法单独判定学术不端。
5. 核对同一作品内所有可分析图版及单图内部的重复区域。跨作品检索对每一张新图的八种方向与全库已有图的标准指纹逐一比较，所有命中都要重新取图、核验身份与许可并验证像素。仅复制小块区域且整图差异较大的跨作品复用可能漏检。没有检验合成图、一般性拼接或原始 DICOM 元数据。

## 公开来源和证据强度

- **文件级查重**。对 [PMC Cloud Service](https://pmc.ncbi.nlm.nih.gov/tools/cloud/) 公开清单中符合图版命名的文件，索引服务方给出的校验摘要，比较同篇及跨篇的所有重复项。要求版本 1、PMCID 与本库一致，另有 DOI 或 PMID 至少一项明确匹配，所有双方都有的标识均无冲突。排除撤稿、作者手稿、非开放记录、方程图片及重复的高清版本。文件摘要用于定位候选，记录在 `digestMatches`，不产生风险分。相同摘要还可能对应占位符、公式与无关的标识。
- **像素级查重**。论文图版下载还要求 CC BY、CC BY-SA 或 CC0。只向指定 PMC 存储桶请求合规对象，拒绝跳转。检查所有符合条件的图版。文件级检查和像素检查有重叠，不能直接相加。首次扫描后保留指纹与证据，原图不落盘。
- **项目材料**。读取并校验全部 GitHub 项目分片。仅对公开仓库标识及 URL 相符且声明 CC0-1.0、CC-BY-4.0 或 CC-BY-SA-4.0 的项目，读取默认分支根目录的 README.md。只解析 Markdown 和 HTML 中具有实验结果语境、位于同一仓库的 PNG、JPEG、WebP 文件，忽略徽章、标志、跨仓库和外部域名、含查询参数的链接及不安全路径。不运行第三方代码。其他许可下的研究图版可通过获授权的本地清单处理。未提供图版或未找到图版不能推断项目质量。
- **复核**。XML 图注只能解释本图内的特定比较。已知配对可从 `left`、`right` 的作品标识、来源和文件名定位。应同时核对版本、数据集、图注、对照说明与对应原始数据。单个信号不能推断作者意图，像素相似度不能解释为论文造假概率。再发布或进一步使用图片前需核对相应权利声明。

## 运行

在数据仓库 `tools/research-monitor` 目录使用 Python 3.11 或 3.12。

```sh
python3 -m pip install --only-binary=:all: -r scripts/integrity-images-requirements.txt
python3 -m unittest scripts.test_integrity_images
python3 scripts/integrity_images.py --papers /tmp/folio-archive.json --data data \
  --all --new-only --workers 8 \
  --previous data/integrity/images.json -o data/integrity/images.json
```

`--papers` 指向 snapshot-cli 导出的完整档案。提供 `--data` 后同时处理项目库。程序核对分片校验值、记录数、论文标识与日期，将两个输入清单的 SHA-256 写入 `sourceHashes`。每处理完 64 个条目原子写入一次检查点，最后再写完整结果。中断后将输出文件同时作为 `--previous`，加 `--new-only` 续查。论文网络并发最多 24，GitHub 同时最多 4 个项目。

- `--all` 不限制作品数量。搭配 `--new-only` 时，既有的暂时性失败即使发生在同一 UTC 日期也会重新请求。省略 `--new-only` 可强制重新检查已完成的来源。
- `--all --new-only --max-papers 100` 先处理全部新增、来源变更、尚未尝试和优先条目，再处理最多 100 条旧积压。稳定的无图结果不在每轮重复下载，暂时性请求失败在后续 UTC 日期重试。`--priority ids.json` 接受 ID 字符串数组或每行一个 ID。缺少可用来源的记录仅计入材料检查。
- `--all --catalog-only` 可先比较所有 PMC 文件摘要，再按上一条命令继续像素检查。该模式不改变 GitHub 图版处理方式。
- `--all --new-only --offline` 完全禁用网络，用于检查输入一致性和合并历史结果，移除已不在库或来源变化的旧证据。新来源保持待查，不能用离线结果证明首次网络核验已完成。

## 如何核对计数

`summary.papers` 和 `summary.projects` 各自包含下列字段。

| 字段 | 含义 |
| --- | --- |
| `total`、`eligible`、`missing` | 全部条目、有符合规则的来源、缺少可用来源或项目图版许可。缺来源的条目缺省归入 `missing`。 |
| `checked`、`figures` | 至少一张图完成像素分析的作品数、像素分析图数。 |
| `partial` | 已计入 `checked`，但有其他图版因细节不足、网络异常等未能分析，或只有旧版缓存。 |
| `pending`、`digestOnly` | 未尝试，或已核对摘要、具备像素处理条件且正在排队。 |
| `unavailable`、`failed` | 缺少满足许可和图像要求的可用图版，或请求及身份核验失败。 |
| `digestRecords`、`digests` | 完成文件级查重的作品数和文件数，可能包含无像素下载许可的作品。 |

每组均满足 `total = missing + checked + pending + digestOnly + unavailable + failed`。可用来源逐篇保留在 `status[id]` 中。顶层 `attempted` 和 `scanned` 分别统计本轮尝试的作品和实际更新的图片，`checked` 是保留的累计图数。网络刷新失败时保留上次证据和原核查日期。`matches` 保留待复核的像素配对，`explained` 单列由图注解释的配对。

### 本地图版与项目

可用下列结构准备一个 JSON 数组，使用系统当前论文或项目的精确 ID。路径必须位于清单目录内。只使用获授权、已去标识的材料。

```json
[
  {"id":"doi:10.1234/example","path":"paper/figure-2.png","label":"Fig 2","source":"https://example.org/paper"},
  {"id":"github:example/model","path":"project/result.jpg","label":"Validation","role":"result"},
  {"id":"github:example/model","path":"project/shared.jpg","label":"Baseline","role":"control"}
]
```

```sh
python3 scripts/integrity_images.py /tmp/figures/manifest.json -o data/integrity/local-images.json
```

本地清单逐块遍历并比较块间图片，无数量抽样上限。仅扫描 `role` 为 `result`、`unknown` 或未填写的图，不抓取清单内的链接。显式标记的基线、共用对照或示意图可以跳过。项目图与论文图需要列入同一份清单才能互相比对。输出包含标识、图号、来源、匹配与坐标，不包含本地文件路径或图像。生成结果后按主流程重新执行筛选。

### 出版方提供的不同分辨率

同一 PMC 原文中，带有 `_lr`、`_small` 后缀的图版与同名原图按同一图版处理。比较原图与它的缩略图不会产生复核提示。与其他图版比较时，不同分辨率共享同一图版标识，避免把同一对图重复计分。保留同一张图内不同区域的匹配，并在有定位数据时给出相对边界百分比，顺序为左、上、右、下。
