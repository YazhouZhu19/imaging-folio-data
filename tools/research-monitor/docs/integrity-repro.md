# 实验结果复算与复现记录

在 `tools/research-monitor` 目录运行。Python 3.9 及以上即可。只读取本地归档和整理过的汇总记录，既不运行第三方项目，也不加载模型或反序列化 pickle。

```sh
python3 scripts/integrity_repro.py --data data --runs data/integrity/runs.json --output data/integrity/repro.json
python3 -B -m unittest scripts.test_integrity_repro
```

## 如何理解结果

[FabScore](https://research.google/pubs/fabscore-fine-grained-evaluation-of-fabrications-in-automated-ai-research-2/)把论文结果拆成可核验的单项声明，并比对代码与执行记录。这里取其逐项比对思路，使用可核算的公开数据和另行提供的独立运行记录。[ACM 的产物和结果核验框架](https://prod-www.acm.bloomreach.cloud/publications/policies/artifact-review-and-badging-current)区分资料公开、产物评估与独立复现。[CLAIM](https://github.com/RSNA/CLAIM/blob/main/claim_full.md)强调医学影像研究的测试集、划分方式和指标口径。

输出 `summary` 给出各步骤的覆盖量。`findings` 逐条列出来源、原始记录 ID、规则和依据。找不到可比结果时不加风险分。正文没有链接、项目没有 README、患者数据受限或独立运行记录缺失时，均无法据此判断论文可靠性。

- `repro_fraction` 将准确率、敏感度、特异度等百分比与直接注明的分子、分母比对。按末位精度留半个单位的舍入区间。分母至少为 20、超出舍入区间至少 5 个百分点且上下文未发现加权、调整、示例等歧义时标为 `strong`。这两个阈值是本地筛选策略，尚未校准成造假概率。数字转录、排版和不同统计口径都可能造成偏差。思路参考 [GRIM 的离散计数与舍入检查](https://journals.sagepub.com/doi/10.1177/1948550616673876)。
- `repro_matrix` 根据紧邻的 TP、TN、FP、FN 复算二分类指标。不同阈值或不同测试集可能造成差异，只提示复核。
- `repro_f1` 对同一行或短语中的精确率、召回率和 F1 做上界检查。由调和均值不大于算术均值可知，在同一批样本、同一标签范围和相同权重下，F1 不应大于精确率与召回率的算术均值。按各指标舍入区间取最宽松上界。宏平均、微平均及不同权重可以产生不同结果，见[指标定义](https://scikit-learn.org/stable/modules/generated/sklearn.metrics.f1_score.html)和[宏平均 F1 研究](https://arxiv.org/abs/1911.03347)。这条规则只建议核对口径。
- `repro_link_gap` 只关联摘要中的 GitHub 项目地址或项目中直接列出的原文 DOI、arXiv 链接。双方均只识别到同一个数据集名称，且各有一个同名指标时才比较。差距超过 5 个百分点及双方舍入误差时提示核实版本和测试划分。关联不转移任何风险分。
- `repro_artifact_*` 记录研究团队公开产物的复算结果。`repro_rerun_*` 记录已导入的独立运行结果。单项相符只给 `info`，单项差异均只给 `review`。来源 URL、运行者身份和独立性需要在导入前核实。模块不自动授予复现认证。

## 输入约定

`--runs` 可省略。文件为 JSON 数组，每条记录指向一个指标，示例见 [runs.json](../data/integrity/runs.json)。

- `id` 必须与当前记录相符。`claim` 在去掉 HTML 标签和压缩空白后的摘要、项目描述或 README 摘录中必须只出现一次，且包含一个完整的指标值。`source` 提供公开的结果链接。
- `claimProtocol` 和 `runProtocol` 必须一致。字段包括 `dataset`、`split`、`model`、`unit`、`positiveClass`、`threshold`、`revision` 和 `aggregation`。前两者规范说明数据集和测试划分。`revision` 为 40 或 64 位十六进制版本标识。仅接受 `aggregation = binary` 的单一二分类或单个标签结果。
- `mode = artifact` 支持直接输入 `counts` 对象，四个非负整数键为 `tp`、`tn`、`fp`、`fn`。也可以使用 `totals`，其中 `n` 为整数，`accuracy`、`precision`、`f1` 为保留原始精度的十进制小数字符串。两种输入互斥。反解时仅可核查没有用于推算的灵敏度和特异度。
- `mode = independent` 需要真实的运行者标识 `operator`、预先约定的绝对误差容限 `tolerance`（0 到 0.1）、双方协议中的测试集校验值 `splitSha256` 和直接统计得到的 `counts`。不同队列、版本或阈值的数据无法直接比较。无效或缺失输入计入 `unverifiedRuns`。
- 只保存已核实且可以公开的汇总数字和出处。不要在此文件中写入患者资料、逐例预测、访问令牌或非公开结果链接。

## 真实复算示例

[该论文第 2.2 节](https://arxiv.org/html/2610.23988v1#S2.SS2)提供了 MedGemma-27B 在 CheXpert 上判别 No Finding 的任务条件。[公开结果表](https://github.com/TruhnLab/llm-threshold-calibration/blob/main/evalOutput/eval_MedGemma27B_CheXpert/eval_MedGemma27B_CheXpert_results.csv)包含验证集选阈值后在测试集上的样本量、准确率、F1 和精确率。使用这四个数字复算摘要中另两项指标。

1. 由样本数乘以准确率得到正确分类数。错误数等于样本数减去正确数。
2. 由 `TP = 错误数 × F1 / (2 × (1 − F1))` 得到真阳性数。预测阳性数为 `TP / 精确率`。
3. 每一步使用有理数传播末位舍入区间，并额外保留 10⁻¹² 的浮点导出误差。没有整数解或存在多个整数解时不继续判定。
4. 668 个样本唯一得到 TP、TN、FP、FN 分别为 103、389、170、6。对应灵敏度 0.944954 和特异度 0.695886，分别落入摘要 0.945 和 0.696 的舍入区间。这个例子只验证两项数字与公开结果表相符。未重新训练模型，未验证原始图像和逐例预测。
