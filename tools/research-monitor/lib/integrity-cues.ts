export type IntegrityCue = {
  kind: "notice" | "metric" | "split" | "consistency";
  excerpt: string;
  zh: string;
  en: string;
};

// Recognize editorial labels only at the beginning of the title. Never infer
// another record's status from the text or DOI of a notice.
const notice =
  /^(?:(?:author|publisher|editorial|editor['’]s) )?(?:(?:retraction(?: note| notice)?|withdrawal(?: notice)?|corrections?|corrigendum|erratum|expression of concern)(?:\s*[:：]| (?:to|for|of|regarding)\s*[:："'“‘])|(?:撤稿声明|撤稿通知|更正声明|更正|勘误|关注声明)[:：])/i;
const labelled =
  /^(?:\[(?:retracted|withdrawn)\]|(?:retracted|withdrawn(?: as duplicate)?|已撤稿|已撤回)[:：])/i;
const withdrawn =
  /^(?:this (?:paper|manuscript|preprint|article) (?:has been|was|is) (?:withdrawn|retracted)\b|(?:本论文|本文|本预印本)已(?:被)?撤[回稿])/i;

// Bind each point and interval to a *named* bounded metric in the same clause.
// Reject ratios, changes, scientific notation and mixed units rather than
// guessing scales from other numbers in the abstract.
const point =
  /(?:\b(?:auc|auroc|auprc|dsc|dice|f1|iou|accuracy|sensitivity|specificity)\b(?:[ -](?:score|coefficient))?|准确率|灵敏度|敏感度|特异度|特异性)\s*(of\b|was\b|is\b|reached\b|为|达到|为?[:：=])?\s*([−-]?\d+(?:\.\d+)?)\s*(\\?[%％])?(?!\d|\.\d)/gi;
const interval =
  /^[\s,，([（]*\d{2}(?:\.\d+)?\s*[%％]\s*(?:CI|confidence interval|置信区间)(?:\s*\(CI\))?[\s,，:：=([（]*(\d+(?:\.\d+)?)\s*([%％])?\s*(?:[-–—−~,，]|to|至)\s*(\d+(?:\.\d+)?)\s*([%％])?(?!\d|\.\d)/i;
const change =
  /\b(?:relative|gains?|changes?|increase|improvement|difference|drop|reduction|delta|loss)(?: (?:of|in|the|mean|absolute|relative|balanced)){0,3}[- ]*$|(?:相对|提升|降低|增加|提高|下降|差异|增量|Δ\$?)\s*$/i;
const units =
  /^\s*(?:\/|×|x\s*10|\\times|e[+−-]?\d|[.,]\d|percent(?:age)? points?|increase|decrease|improvement|gain|points?\b|of (?:the )?baseline|higher|lower|greater|better|worse|(?:个)?百分点|更高|更低)/i;

function rounding(value: string) {
  return 0.5 * 10 ** -(value.split(".")[1]?.length ?? 0);
}

function numbers(sentence: string): IntegrityCue[] {
  const cues: IntegrityCue[] = [];
  for (const match of sentence.matchAll(point)) {
    const tail = sentence.slice(match.index + match[0].length);
    const before = sentence.slice(Math.max(0, match.index - 75), match.index);
    if (
      change.test(before) ||
      /\b(?:not|never|no)\b[^,;]{0,40}$|未(?:达到|发现|报告)/i.test(before) ||
      units.test(tail)
    )
      continue;
    const [, link, score, percent] = match;
    const value = Number(score.replace("−", "-"));
    // Unlabelled accuracy and sensitivity can be physical measurements.
    if (
      (value < 0 || value > 100) &&
      (percent || (link && /^(?:auc|auroc|auprc|dice|f1|iou)\b/i.test(match[0]) && !/^[\w±]/.test(tail)))
    ) {
      cues.push({
        kind: "metric",
        excerpt: sentence,
        zh: "指标值超出通常的比例和百分制范围。请核对单位、原表及摘要转录。",
        en: "The reported value is outside the usual proportion and percentage ranges. Check the units, source table and transcription.",
      });
      continue;
    }
    const ci = interval.exec(tail);
    if (!ci || units.test(tail.slice(ci[0].length))) continue;
    const low = Number(ci[1]),
      high = Number(ci[3]);
    // A trailing % often applies to both endpoints. When omitted, compare
    // proportions only with proportions and percentage-sized values with like.
    const sameScale = (a: number, b: number) => Math.max(a, b) <= 1 || Math.min(a, b) > 1;
    if (!sameScale(low, high) && !(ci[2] && ci[4])) continue;
    if (low > high) {
      cues.push({
        kind: "consistency",
        excerpt: sentence,
        zh: "置信区间的起始值大于结束值。请核对上下限和排版。",
        en: "The confidence interval starts above its end. Check the bounds and formatting.",
      });
    } else if (
      sameScale(low, value) &&
      sameScale(high, value) &&
      (value > 1 || Boolean(percent) === Boolean(ci[2] || ci[4])) &&
      (value + rounding(score) < low - rounding(ci[1]) || value - rounding(score) > high + rounding(ci[3]))
    ) {
      cues.push({
        kind: "consistency",
        excerpt: sentence,
        zh: "点估计在紧随其后的置信区间外。请核对估计方法、量纲和原始表格。",
        en: "The estimate falls outside the adjacent confidence interval. Check the estimation method, units and original table.",
      });
    }
  }
  return cues;
}

// CLAIM 2024, item 20. A split below patient level warrants a check of
// independence. It does not establish leakage, especially in protocol audits.
const lowerLevel =
  /\b(?:images|slices)\s+(?:(?:are|were) )?randomly (?:split|partitioned|divided|assigned|allocated)\b|\brandomly (?:split|partitioned|divided|assigned|allocated) (?:the )?(?:images|slices)\b|\b(?:image|slice)[ -](?:level|wise) (?:train(?:ing)?[- /](?:validation[- /])?test(?:ing)? |train(?:ing)?[- /]validation |dataset )?(?:split(?:ting)?|partition(?:ing)?)\b|\b(?:split|divided|partitioned) (?:at|on) (?:the )?(?:image|slice) level\b|(?:按|以)(?:图像|切片)(?:级别|级|为单位)?(?:进行)?(?:随机)?(?:划分|分割数据集|分配)|(?:图像|切片)(?:被)?随机(?:划分|分配)/i;
const trainAndEvaluate = /\btrain(?:ing)?\b.{0,95}\b(?:test(?:ing)?|validation)\b|训练.{0,40}(?:验证|测试)/i;
const overlap =
  /\b(?:same (?:patient|subject|participant)s?|same patient['’]s scans) (?:appeared|(?:was|were) (?:present|included|used)|occurred) in both (?:the )?train(?:ing)? and (?:the )?(?:test(?:ing)?|validation)\b|同一(?:患者|受试者)的(?:图像|切片)同时(?:出现|存在|用于|纳入|包含)在?训练集和(?:验证|测试)集/i;
const safeguards = [
  /\b(?:patient|subject|participant|case)[ -](?:wise|disjoint|level (?:split(?:ting)?|partition(?:ing)?|cross.validation|separation|holdout)|stratified)\b/i,
  /\b(?:(?:split|grouped|partitioned|divided|stratified|stratification) by |at (?:the )?)(?:patient|subject|case)s?\b/i,
  /\b(?:(?:no|without|preventing|avoiding|prevented) (?:patient|subject) overlap|no overlap between patients|patient separation|patient identifiers? (?:were )?grouped)\b/i,
  /\b(?:one (?:image |slice )?per (?:patient|subject)|per-patient basis|same (?:subset|partition|fold|set|split|group)|(?:data )?leakage (?:audit|study))\b/i,
  /按(?:患者|受试者|病例)(?:级|划分|分组)|患者(?:级划分|无重叠)|无患者重叠|同一(?:子集|分区|分组)/,
];
const excluded =
  /\b(?:not|never|unlike|no (?:patients?|subjects?|scans?|slices?|images?)|avoid\w*|instead of|rather than|previous|prior|hypothetical|could|might|would|simulat\w*|exploratory|secondary analysis)\b|没有|未采用|未按|未将|并未|而非|而不是|避免|既往|可能/i;

export function integrityCues(title: string, abstract: string): IntegrityCue[] {
  const heading = title.trim();
  if (notice.test(heading))
    return [
      {
        kind: "notice",
        excerpt: heading,
        zh: "题名显示为出版通告。请查看通告涉及的原文及变更内容。",
        en: "The title indicates a publication notice. Check the original article and the changes described.",
      },
    ];
  const text = abstract
    .replace(/<\/?[a-z][^>]*>/gi, " ")
    .replace(/\s+/g, " ")
    .trim();
  const sentences = text.split(/(?<=[.!?])\s+|(?<=[。！？])/u);
  const withdrawal = sentences.find((s) => withdrawn.test(s));
  if (labelled.test(heading) || withdrawal)
    return [
      {
        kind: "notice",
        excerpt: labelled.test(heading) ? heading : withdrawal!,
        zh: "题名或摘要含撤回或撤稿标记。请核对出版方的最新状态及适用版本。",
        en: "The title or abstract carries a withdrawal or retraction label. Check the publisher’s current status and affected version.",
      },
    ];
  const cues = new Map<IntegrityCue["kind"], IntegrityCue>();
  const checkSplit = !safeguards.some((guard) => guard.test(text));
  for (const sentence of sentences) {
    for (const cue of numbers(sentence)) if (!cues.has(cue.kind)) cues.set(cue.kind, cue);
    if (
      checkSplit &&
      !cues.has("split") &&
      !excluded.test(sentence) &&
      (overlap.test(sentence) || (lowerLevel.test(sentence) && trainAndEvaluate.test(sentence)))
    ) {
      cues.set("split", {
        kind: "split",
        excerpt: sentence,
        zh: "请核对训练与评估的划分单位，确认同一患者的图像或切片是否跨集合。",
        en: "Check how training and evaluation sets were split and whether images or slices from a patient cross partitions.",
      });
    }
  }
  // A limitation disclosed by the authors can appear well after the split.
  // Preserve it so that a design caveat cannot look like a hidden problem.
  const split = cues.get("split");
  if (split) {
    const limitation = sentences.find((s) =>
      /\b(?:does not|cannot|can’t|doesn't|did not) (?:ensure|guarantee|establish) (?:a )?(?:patient|subject)[ -](?:independent|disjoint)\b|(?:不能|无法|未能)保证患者(?:间)?独立/i.test(
        s,
      ),
    );
    if (limitation) {
      split.zh = "作者已披露划分局限。若要评估对新患者的泛化能力，请另查患者互斥的测试结果。";
      split.en =
        "The authors disclose this limitation. Look for patient-disjoint evaluation before inferring performance on new patients.";
      if (limitation !== split.excerpt) split.excerpt += " … " + limitation;
    }
  }
  return [...cues.values()];
}
