import { comparisonBounds, type PeriodCounts } from "./analysis-comparison";
import { ANALYSIS_RULE_VERSION } from "./analysis-version";
import { groupWorks } from "./paper-works";
import { paperScope } from "./paper-scope";
import type { Paper } from "./types";
import type { GitHubSignal, ResearchSignal } from "./research-signals";

export type Text = { zh: string; en: string };
type Rule = { id: string; label: Text; pattern: RegExp };
const rule = (id: string, zh: string, en: string, pattern: RegExp): Rule => ({
  id,
  label: { zh, en },
  pattern,
});
// Physical diffusion and a fitted tissue diffusion model are common in MR studies.
// Explicit generative cues still count when the model operates on DWI or ADC maps.
const diffusionArchitecture =
  /\b(?:ddpm|ddim|(?:latent|stable|generative|conditional|score[- ]based)[- ]diffusion|denoising[- ]diffusion[- ]models?|diffusion[- ](?:transformers?|probabilistic models?|priors?|samplers?|networks?))\b|(?:潜在|潜空间|条件|生成式)扩散(?:模型|网络)?|去噪扩散(?:模型|网络)|扩散生成模型/iu;
const clinicalDiffusion =
  /\b(?:dwi|dti|dmri|ivim|adc|(?:water|mr|reaction|restricted|apparent|non[- ]gaussian|monoexponential|biexponential|multi[- ]compartment|fractional order calculus)[- ]diffusion|diffusion[- ](?:weighted|tensor|kurtosis|mri?|coefficients?|parameters?|metrics?|imaging)|intravoxel incoherent motion|magnetic resonance diffusion|diffusion[- ]models?[- ](?:(?:was |were )?fit(?:ting|ted)?|parameters?))\b|弥散|扩散(?:加权|张量|峰度|系数|参数|成像)|(?:水分子|反应)扩散/iu;
const imageGeneration =
  /\b(?:image synthesis|synthetic imag\w*|image.to.image|image translation|image generation)\b|图像合成|影像合成|跨模态转换|图像生成/iu;
const diffusionName = /\bdiffusion[- ]models?\b|扩散模型/iu;
const generativeUse =
  /\b(?:generative|synthesi[sz]\w*|inpainting|super[- ]resolution)\b|生成式|合成|超分辨/iu;
const adversarialModel = /\b(?:(?:cycle|style|pix2pix|c|w)?gans?|generative adversarial)\b|生成对抗/iu;
// Match a generic model name only outside clinical contexts, or with supporting
// generative language. Keep the taxonomy serializable for the offline benchmark.
const contains = (pattern: RegExp) => String.raw`[\s\S]*?(?:${pattern.source})`;
const diffusionModel = [
  diffusionArchitecture.source,
  `^(?=${contains(diffusionName)})(?:(?!${contains(clinicalDiffusion)})|(?=${contains(generativeUse)})|(?=${contains(imageGeneration)}))`,
].join("|");
export const DIRECTIONS = [
  rule("segmentation", "分割与结构解析", "Segmentation", /\bsegment\w*|分割/iu),
  rule(
    "diagnosis",
    "检测与辅助诊断",
    "Detection and diagnosis",
    /\b(?:lesion detection|classification|computer.aided diagnos\w*|diagnostic accuracy)\b|病灶检测|分类|辅助诊断/iu,
  ),
  rule(
    "reconstruction",
    "重建与图像增强",
    "Reconstruction and enhancement",
    /\b(?:reconstruction|denois\w*|super.resolution|image enhancement)\b|重建|去噪|超分辨|图像增强/iu,
  ),
  rule(
    "registration",
    "配准与运动分析",
    "Registration and motion",
    /\b(?:registration|motion estimation|deformable alignment)\b|配准|运动估计/iu,
  ),
  rule(
    "generation",
    "图像合成与跨模态转换",
    "Synthesis and translation",
    new RegExp(`${imageGeneration.source}|${diffusionModel}`, "iu"),
  ),
  rule(
    "foundation",
    "基础模型与视觉语言",
    "Foundation and vision-language models",
    /\b(?:foundation model\w*|vision.language|large multimodal|segment anything|medical report generation)\b|基础模型|视觉语言|影像报告生成/iu,
  ),
  rule(
    "prediction",
    "定量影像与预后预测",
    "Quantitative imaging and prognosis",
    /\b(?:radiomics|prognos\w*|survival prediction|risk prediction|imaging biomarker\w*)\b|影像组学|预后|生存预测|影像生物标志物/iu,
  ),
];
const PROBLEMS = [
  rule(
    "labels",
    "标注稀缺与标注成本",
    "Limited annotations",
    /\b(?:limited label\w*|limited annotation\w*|annotation cost\w*|label scarcity|few.shot|semi.supervised|weakly.supervised)\b|标注稀缺|标注成本|少样本|半监督|弱监督/iu,
  ),
  rule(
    "shift",
    "跨域泛化与中心差异",
    "Domain shift and generalization",
    /\b(?:domain shift|domain adaptation|domain generalization|cross.center|cross.site|generaliz\w*|generalis\w*)\b|域偏移|域适应|跨中心|泛化/iu,
  ),
  rule(
    "reliability",
    "可靠性与不确定性",
    "Reliability and uncertainty",
    /\b(?:uncertainty|calibration|robustness|out.of.distribution)\b|不确定性|校准|鲁棒性|分布外/iu,
  ),
  rule(
    "efficiency",
    "计算成本与部署效率",
    "Efficiency and deployment",
    /\b(?:computational cost|lightweight|real.time|memory.efficient|inference speed)\b|计算成本|轻量|实时|推理速度/iu,
  ),
  rule(
    "privacy",
    "隐私与分布式数据",
    "Privacy and distributed data",
    /\b(?:privacy|federated|decentralized)\b|隐私|联邦|分布式数据/iu,
  ),
  rule("interpretability", "可解释性", "Interpretability", /\b(?:interpretab\w*|explainab\w*)\b|可解释/iu),
  rule(
    "longitudinal",
    "纵向变化与疾病进展",
    "Longitudinal change",
    /\b(?:longitudinal|disease progression|temporal consistency)\b|纵向|疾病进展|时序一致/iu,
  ),
];
const METHODS = [
  rule("cnn", "CNN / U-Net", "CNN / U-Net", /\b(?:cnn|u.net|convolutional)\b|卷积/iu),
  rule(
    "transformer",
    "Transformer / 注意力",
    "Transformer / attention",
    /\b(?:transformer\w*|attention mechanism|vision transformer|vit)\b|注意力机制/iu,
  ),
  rule(
    "diffusion",
    "扩散与生成模型",
    "Diffusion and generative models",
    new RegExp(`${adversarialModel.source}|${diffusionModel}`, "iu"),
  ),
  rule(
    "selfsupervised",
    "自监督 / 对比学习",
    "Self-supervision / contrastive learning",
    /\b(?:self.supervised|contrastive learning|masked autoencoder)\b|自监督|对比学习/iu,
  ),
  rule(
    "adaptation",
    "迁移 / 域适应",
    "Transfer / domain adaptation",
    /\b(?:transfer learning|domain adaptation|fine.tun\w*|lora|adapter\w*)\b|迁移学习|域适应|微调/iu,
  ),
  rule("federated", "联邦学习", "Federated learning", /\bfederated learning\b|联邦学习/iu),
  rule(
    "radiomics",
    "影像组学 / 传统机器学习",
    "Radiomics / classical ML",
    /\b(?:radiomics|random forest|support vector|svm)\b|影像组学|随机森林|支持向量/iu,
  ),
];
const SCENARIOS = [
  rule(
    "brain",
    "脑与神经影像",
    "Brain and neuroimaging",
    /\b(?:brain|neuroimag\w*|glioma|glioblastoma|stroke)\b|脑|神经影像|卒中/iu,
  ),
  rule("chest", "胸部与肺部", "Chest and lung", /\b(?:chest|lung|pulmonary)\b|胸部|肺/iu),
  rule(
    "cardiac",
    "心血管影像",
    "Cardiovascular imaging",
    /\b(?:cardiac|cardiovascular|coronary)\b|心脏|心血管|冠脉/iu,
  ),
  rule(
    "pathology",
    "数字病理",
    "Digital pathology",
    /\b(?:histopatholog\w*|whole.slide|digital pathology)\b|数字病理|病理切片/iu,
  ),
  rule("retina", "眼底与视网膜", "Fundus and retina", /\b(?:fundus|retin\w*|ophthalm\w*)\b|眼底|视网膜/iu),
  rule("breast", "乳腺影像", "Breast imaging", /\b(?:breast|mammogra\w*)\b|乳腺/iu),
  rule(
    "abdominal",
    "腹部与盆腔",
    "Abdominal and pelvic imaging",
    /\b(?:liver|kidney|prostate|abdominal|pelvic)\b|肝脏|肾脏|前列腺|腹部|盆腔/iu,
  ),
];
// Shared with the offline benchmark; this does not change production classification.
export const ANALYSIS_TAXONOMY = {
  directions: DIRECTIONS,
  problems: PROBLEMS,
  methods: METHODS,
  scenarios: SCENARIOS,
};
export { ANALYSIS_RULE_VERSION } from "./analysis-version";
export type Kind = "paper" | "github" | "news";
export type Evidence = { id: string; kind: Kind; title: string; url: string; excerpt: string };
type Facet = { label: Text; counts: Record<Kind, number>; evidence: Evidence[] };
export type Direction = {
  id: string;
  label: Text;
  counts: Record<Kind, number>;
  comparison?: PeriodCounts;
  shares: Record<Kind, number>;
  score: number;
  mainstream: boolean;
  facets: Record<"problems" | "methods" | "scenarios", Facet[]>;
  evidence: Evidence[];
};
export type Niche = {
  id: string;
  label: Text;
  count: number;
  share: number;
  years: number[];
  spanDays: number;
  logicPapers: number;
  data: Evidence[];
  code: Evidence[];
  news: Evidence[];
  dataSpanDays: number;
  ready: boolean;
  evidenceStatus: "sufficient" | "pending";
  gaps: Text[];
  evidence: Evidence[];
};
export type AnalysisResult = {
  version: string;
  historyTotal: number;
  windowStart: string;
  totals: Record<Kind, number>;
  comparison?: PeriodCounts;
  unmatched: Record<Kind, number>;
  excluded: Record<Kind, number>;
  duplicates: Record<Kind, number>;
  directions: Direction[];
  niches: Niche[];
  asOf: string;
};
type Input = { papers: Paper[]; signals: ResearchSignal[]; asOf: string };
const kinds: Kind[] = ["paper", "github", "news"];
const zero = (): Record<Kind, number> => ({ paper: 0, github: 0, news: 0 });
const medical =
  /\b(?:medical imag\w*|mri|ct|ultrasound|radiolog\w*|histopatholog\w*|retina\w*|fundus|mammogra\w*|x.ray|brain|tumou?r|lesion)\b|医学影像|超声|病理|脑|肿瘤|病灶/iu;
const sentences = (s: string) =>
  s
    .replace(/<[^>]*>/g, " ")
    .split(/(?<=[.!?。！？])\s+(?=[A-Z\p{Script=Han}])|(?<=[。！？])\s*/u)
    .filter(Boolean);
function urlKey(value: string): string {
  try {
    const u = new URL(value);
    if (!/^https?:$/.test(u.protocol)) return "";
    u.hash = "";
    for (const k of [...u.searchParams.keys()])
      if (/^utm_|^(fbclid|gclid)$/.test(k)) u.searchParams.delete(k);
    u.searchParams.sort();
    return `${u.hostname.toLowerCase().replace(/^www\./, "")}${u.pathname.replace(/\/$/, "")}${u.search}`;
  } catch {
    return "";
  }
}
function validDate(value: string | null | undefined, asOf: string) {
  if (!value) return false;
  const day = value.slice(0, 10);
  return (
    /^\d{4}-\d{2}-\d{2}$/.test(day) &&
    Number.isFinite(Date.parse(value)) &&
    new Date(`${day}T00:00:00Z`).toISOString().slice(0, 10) === day &&
    day <= asOf
  );
}
const resourceUrl = /https?:\/\/[^\s<>"'{}。！？；，、）】]+/giu;
function links(value: string) {
  return value.match(resourceUrl)?.map((s) => s.replace(/[.,;:)\]}]+$/, "")) ?? [];
}
function repoKey(value: string) {
  const match = urlKey(value).match(/^github\.com\/([^/]+\/[^/?#]+)/i);
  return match ? match[1].replace(/\.git$/i, "").toLowerCase() : "";
}
function identifiers(p: Paper) {
  return [p.doi, p.relatedDoi]
    .filter(Boolean)
    .map((v) => `doi:${v!.replace(/^https?:\/\/(?:dx\.)?doi.org\//i, "").toLowerCase()}`)
    .concat(p.arxivId ? [`arxiv:${p.arxivId.replace(/v\d+$/, "")}`] : []);
}
function signalKeys(s: ResearchSignal) {
  return s.relatedUrls.flatMap((u) => {
    const key = urlKey(u);
    if (/^(?:dx\.)?doi.org\//i.test(key))
      return [`doi:${key.replace(/^(?:dx\.)?doi.org\//i, "").toLowerCase()}`];
    if (/^arxiv.org\/abs\//i.test(key))
      return [`arxiv:${key.replace(/^arxiv.org\/abs\//i, "").replace(/v\d+$/, "")}`];
    return [];
  });
}

export function analyzeResearch(input: Input): AnalysisResult {
  if (!validDate(input.asOf, input.asOf) || input.asOf.length !== 10)
    throw new Error("Invalid analysis date");
  const totals = zero(),
    excluded = zero(),
    duplicates = zero(),
    unmatched = zero();
  const eligible = input.papers.filter((p) => {
    const ok = p.dateAnomaly !== "future" && validDate(p.publishedAt, input.asOf) && paperScope(p) === "core";
    if (!ok) excluded.paper++;
    return ok;
  });
  const groups = groupWorks(eligible, { titleAuthors: false });
  const papers = groups
    .map(
      (group) =>
        [...group].sort((a, b) => b.abstract.length - a.abstract.length || a.id.localeCompare(b.id))[0],
    )
    .sort((a, b) => a.id.localeCompare(b.id));
  duplicates.paper = eligible.length - papers.length;
  const refs = new Map(papers.map((p) => [p.id, p]));
  // Union actual URLs and declared news original URLs, including transitive reposts.
  const signals = input.signals
    .filter((s) => {
      const ok =
        validDate(s.observedAt, input.asOf) &&
        (!s.publishedAt || validDate(s.publishedAt, input.asOf)) &&
        (s.relevance?.level === "direct" || (!s.relevance && medical.test(`${s.title} ${s.summary}`)));
      if (!ok) excluded[s.kind]++;
      return ok;
    })
    .sort((a, b) => a.id.localeCompare(b.id));
  const parents = signals.map((_, i) => i);
  const root = (i: number): number => {
    while (parents[i] !== i) {
      parents[i] = parents[parents[i]];
      i = parents[i];
    }
    return i;
  };
  const seen = new Map<string, number>();
  signals.forEach((s, i) => {
    for (const u of [s.url, s.kind === "news" ? s.originalUrl : null]) {
      const key = u && (s.kind === "github" ? repoKey(u) : urlKey(u));
      if (!key) continue;
      const k = `${s.kind}:${key}`;
      const prev = seen.get(k);
      if (prev !== undefined) parents[root(i)] = root(prev);
      seen.set(k, i);
    }
  });
  const unique = signals.filter((s, i) => {
    if (root(i) !== i) {
      duplicates[s.kind]++;
      return false;
    }
    return true;
  });
  const newsByKey = new Map<string, ResearchSignal[]>();
  for (const s of unique.filter((s) => s.kind === "news"))
    for (const key of [
      ...signalKeys(s),
      ...s.relatedUrls
        .map(repoKey)
        .filter(Boolean)
        .map((key) => `repo:${key}`),
    ]) {
      const bucket = newsByKey.get(key) ?? [];
      bucket.push(s);
      newsByKey.set(key, bucket);
    }
  const codeByKey = new Map<string, ResearchSignal[]>();
  for (const s of unique.filter((s) => s.kind === "github"))
    for (const key of [`repo:${repoKey(s.url)}`, ...signalKeys(s)]) {
      const bucket = codeByKey.get(key) ?? [];
      bucket.push(s);
      codeByKey.set(key, bucket);
    }
  const rows = [
    ...papers.map((p) => ({
      id: p.id,
      kind: "paper" as Kind,
      title: p.title,
      url: p.url,
      text: `${p.title}. ${p.originalAbstract || p.abstract}`,
      date: p.publishedAt,
    })),
    ...unique.map((s) => ({
      id: s.id,
      kind: s.kind as Kind,
      title: s.title,
      url: s.url,
      text: `${s.title}. ${s.summary} ${s.kind === "github" ? s.readmeExcerpt : ""}`,
      date: s.kind === "github" ? s.pushedAt : s.publishedAt,
    })),
  ];
  const emptyPeriods = (): PeriodCounts => ({ previous: zero(), recent: zero() });
  const comparison = emptyPeriods();
  const { previousStart, recentStart } = comparisonBounds(input.asOf);
  const directionMap = new Map(
    DIRECTIONS.map((d) => [
      d.id,
      {
        id: d.id,
        label: d.label,
        counts: zero(),
        comparison: emptyPeriods(),
        shares: zero(),
        score: 0,
        mainstream: false,
        facets: { problems: [], methods: [], scenarios: [] } as Direction["facets"],
        evidence: [] as Evidence[],
      },
    ]),
  );
  const facetMap = new Map<string, Facet>();
  const nicheMap = new Map<string, { label: Text; papers: Set<string> }>();
  // Keep three examples per source. A later sentence linking both cues outranks
  // record-level co-occurrence, with the existing ID order breaking ties.
  const jointEvidence = new WeakSet<Evidence>();
  const addEvidence = (list: Evidence[], row: (typeof rows)[number], excerpt: string, joint = false) => {
    const sameSource = list.filter((item) => item.kind === row.kind);
    if (sameSource.length === 3) {
      const last = sameSource[2];
      if (!joint || jointEvidence.has(last)) return;
      list.splice(list.indexOf(last), 1);
    }
    const { id, kind, title, url } = row;
    const item = { id, kind, title, url, excerpt };
    const fallback = joint && list.find((other) => other.kind === kind && !jointEvidence.has(other));
    if (joint) jointEvidence.add(item);
    if (fallback) list.splice(list.indexOf(fallback), 0, item);
    else list.push(item);
  };
  const windowStart = new Date(Date.parse(input.asOf) - 364 * 86400000).toISOString().slice(0, 10);
  for (const row of rows) {
    const inWindow = validDate(row.date, input.asOf) && row.date!.slice(0, 10) >= windowStart;
    if (inWindow) totals[row.kind]++;
    const day = inWindow ? row.date!.slice(0, 10) : "";
    const period =
      day < previousStart || day >= input.asOf ? null : day < recentStart ? "previous" : "recent";
    if (period) comparison[period][row.kind]++;
    const parts = sentences(row.text);
    const matched = DIRECTIONS.filter((d) => d.pattern.test(row.text));
    if (inWindow && !matched.length) unmatched[row.kind]++;
    const facets = {
      problems: PROBLEMS.filter((r) => r.pattern.test(row.text)),
      methods: METHODS.filter((r) => r.pattern.test(row.text)),
      scenarios: SCENARIOS.filter((r) => r.pattern.test(row.text)),
    };
    for (const d of matched) {
      if (inWindow) {
        const target = directionMap.get(d.id)!;
        target.counts[row.kind]++;
        if (period) target.comparison[period][row.kind]++;
        const directionSentences = parts.filter((s) => d.pattern.test(s));
        addEvidence(target.evidence, row, directionSentences[0] ?? row.title);
        for (const dimension of ["problems", "methods", "scenarios"] as const)
          for (const r of facets[dimension]) {
            const key = `${d.id}:${dimension}:${r.id}`;
            let facet = facetMap.get(key);
            if (!facet) {
              facet = { label: r.label, counts: zero(), evidence: [] };
              facetMap.set(key, facet);
              target.facets[dimension].push(facet);
            }
            facet.counts[row.kind]++;
            const joint = directionSentences.find((s) => r.pattern.test(s));
            const excerpt = joint ?? parts.find((s) => r.pattern.test(s)) ?? row.title;
            addEvidence(facet.evidence, row, excerpt, joint !== undefined);
          }
      }
      if (row.kind === "paper")
        for (const problem of facets.problems)
          for (const scenario of facets.scenarios) {
            const key = `${d.id}:${problem.id}:${scenario.id}`;
            const niche = nicheMap.get(key) ?? {
              label: {
                zh: `${scenario.label.zh} · ${d.label.zh} · ${problem.label.zh}`,
                en: `${scenario.label.en} · ${d.label.en} · ${problem.label.en}`,
              },
              papers: new Set<string>(),
            };
            niche.papers.add(row.id);
            nicheMap.set(key, niche);
          }
    }
  }
  const shareScore = (counts: Record<Kind, number>) =>
    kinds.reduce((n, k) => n + (totals[k] ? counts[k] / totals[k] : 0), 0) / 3;
  const directions = [...directionMap.values()]
    .map((d) => {
      d.score = shareScore(d.counts);
      d.shares = Object.fromEntries(kinds.map((k) => [k, totals[k] ? d.counts[k] / totals[k] : 0])) as Record<
        Kind,
        number
      >;
      d.mainstream =
        d.counts.paper >= 3 && kinds.filter((k) => d.counts[k] >= 2).length >= 2 && d.score >= 0.05;
      for (const f of Object.values(d.facets))
        f.sort((a, b) => shareScore(b.counts) - shareScore(a.counts) || a.label.en.localeCompare(b.label.en));
      return d;
    })
    .sort((a, b) => b.score - a.score || a.id.localeCompare(b.id));
  const niches: Niche[] = [];
  const features = new Map<string, ReturnType<typeof extractPaperEvidence>>();
  for (const [id, n] of nicheMap) {
    const share = n.papers.size / (papers.length || 1);
    if (share >= 0.1) continue;
    const members = [...n.papers].map((id) => refs.get(id)!).sort(byPublicationDay);
    const dates = members.map((p) => p.publishedAt.slice(0, 10));
    const years = [...new Set(dates.map((d) => Number(d.slice(0, 4))))];
    const spanDays = daysBetween(dates[0], dates.at(-1)!);
    const problemId = id.split(":")[1];
    const logicIds = new Set<string>();
    const code = new Map<string, Evidence>();
    const codeByPaper = new Map<string, Evidence>();
    const news: Evidence[] = [];
    const newsIds = new Set<string>();
    const datasets = new Map<string, Map<string, Evidence>>();
    for (const p of members) {
      let feature = features.get(p.id);
      if (!feature) {
        feature = extractPaperEvidence(p.originalAbstract || p.abstract);
        features.set(p.id, feature);
      }
      if (feature.logicProblems.includes(problemId)) logicIds.add(p.id);
      for (const { link, statement } of feature.data) {
        const key = urlKey(link);
        const references = datasets.get(key) ?? new Map<string, Evidence>();
        references.set(p.id, paperEvidence(p, statement));
        datasets.set(key, references);
      }
      const keys = [...identifiers(p), ...feature.repositories.map((k) => `repo:${k}`)];
      for (const key of keys)
        for (const s of newsByKey.get(key) ?? [])
          if (!newsIds.has(s.id)) {
            newsIds.add(s.id);
            if (news.length < 5)
              news.push({
                id: s.id,
                kind: "news",
                title: s.title,
                url: s.url,
                excerpt: `${key} · ${s.summary}`,
              });
          }
      for (const key of keys)
        for (const s of codeByKey.get(key) ?? [])
          if (isMaintainedRepository(s, input.asOf) && !feature.dataOnly.has(repoKey(s.url))) {
            const entry: Evidence = {
              id: s.id,
              kind: "github",
              title: s.title,
              url: s.url,
              excerpt: `${key} · created ${s.publishedAt} · pushed ${s.pushedAt}`,
            };
            if (!code.has(s.id)) code.set(s.id, entry);
            // The same repository may also be linked from a later paper with the dataset.
            if (!codeByPaper.has(p.id)) codeByPaper.set(p.id, entry);
          }
    }
    const evidence = trajectorySample(members, logicIds).map((p) =>
      paperEvidence(p, (p.originalAbstract || p.abstract).slice(0, 600)),
    );
    const logicPapers = logicIds.size;
    const { data, dataSpanDays, linkedCode } = datasetTrajectory(datasets, refs, codeByPaper);
    // Retain the common work's repository even when more than five codes are available.
    if (linkedCode) code.delete(linkedCode.id);
    const repositories = linkedCode ? [linkedCode, ...code.values()] : [...code.values()];
    const gaps: Text[] = [];
    if (members.length < 3 || spanDays < 730 || years.length < 3)
      gaps.push({
        zh: "尚不足 3 篇独立作品、730 天跨度及 3 个发表年份",
        en: "Requires 3 works, a 730-day span and 3 publication years",
      });
    if (logicPapers < 2)
      gaps.push({
        zh: "不足 2 篇摘要同时包含本方向的问题、方法、验证和结果线索",
        en: "Fewer than 2 abstracts address this problem with method, evaluation and result cues",
      });
    if (!data.length || dataSpanDays < 365)
      gaps.push({
        zh: "未找到跨至少一年重复出现的同一数据资源开放链接",
        en: "No shared data availability link documented across at least one year",
      });
    if (!repositories.length)
      gaps.push({
        zh: "未找到明确关联、创建满两年且近一年有提交的非归档仓库",
        en: "No explicitly linked, non-archived repository created at least two years ago and pushed within a year",
      });
    else if (dataSpanDays >= 365 && !linkedCode)
      gaps.push({
        zh: "引用该跨年数据资源的论文中，尚未找到同时明确关联合格代码仓库的作品",
        en: "No paper citing the shared dataset also explicitly links a qualifying repository",
      });
    niches.push({
      id,
      label: n.label,
      count: members.length,
      share,
      years,
      spanDays,
      logicPapers,
      data,
      code: repositories.slice(0, 5),
      news,
      dataSpanDays,
      ready: !gaps.length,
      evidenceStatus: gaps.length ? "pending" : "sufficient",
      gaps,
      evidence,
    });
  }
  niches.sort(
    (a, b) =>
      Number(b.ready) - Number(a.ready) ||
      a.gaps.length - b.gaps.length ||
      b.spanDays - a.spanDays ||
      a.id.localeCompare(b.id),
  );
  return {
    version: ANALYSIS_RULE_VERSION,
    historyTotal: papers.length,
    windowStart,
    totals,
    comparison,
    excluded,
    duplicates,
    unmatched,
    directions,
    niches,
    asOf: input.asOf,
  };
}

function daysBetween(start: string, end: string) {
  return (Date.parse(end.slice(0, 10)) - Date.parse(start.slice(0, 10))) / 86400000;
}

function byPublicationDay(a: Paper, b: Paper) {
  return a.publishedAt.slice(0, 10).localeCompare(b.publishedAt.slice(0, 10)) || a.id.localeCompare(b.id);
}

function paperEvidence(paper: Paper, excerpt: string): Evidence {
  return {
    id: paper.id,
    kind: "paper",
    title: paper.title,
    url: paper.url,
    excerpt: `${paper.publishedAt.slice(0, 10)} · ${excerpt}`,
  };
}

// Work within the three-example budget while making the displayed date range verifiable.
function trajectorySample(ordered: Paper[], logicIds: Set<string>) {
  if (ordered.length <= 3) return ordered;
  const first = ordered[0],
    last = ordered.at(-1)!;
  const endpoints = new Set([first.publishedAt.slice(0, 4), last.publishedAt.slice(0, 4)]);
  const interior = ordered.slice(1, -1);
  const otherYears = interior.filter((p) => !endpoints.has(p.publishedAt.slice(0, 4)));
  const candidates = otherYears.length ? otherYears : interior;
  const complete = candidates.filter((p) => logicIds.has(p.id));
  const midpoint = daysBetween(first.publishedAt, last.publishedAt) / 2;
  const distance = (p: Paper) => Math.abs(daysBetween(first.publishedAt, p.publishedAt) - midpoint);
  const middle = (complete.length ? complete : candidates).reduce((a, b) =>
    distance(a) <= distance(b) ? a : b,
  );
  return [first, middle, last];
}

export function isMaintainedRepository(s: ResearchSignal, asOf: string): s is GitHubSignal {
  return (
    s.kind === "github" &&
    s.archived === false &&
    s.publishedAt !== null &&
    s.pushedAt !== null &&
    validDate(s.publishedAt, asOf) &&
    validDate(s.pushedAt, asOf) &&
    daysBetween(s.publishedAt, asOf) >= 730 &&
    daysBetween(s.pushedAt, asOf) <= 365 &&
    Date.parse(s.pushedAt) >= Date.parse(s.publishedAt)
  );
}

// Keep the benchmark and the production analysis on the same per-paper facts.
export function extractPaperEvidence(body: string) {
  const parts = sentences(body);
  const affirmative = parts
    .filter(
      (s) =>
        !/\b(?:not|no|never|without|cannot|lack|will|plan|aims?)\b|未进行|未验证|没有|计划|旨在/iu.test(s),
    )
    .join(" ");
  const complete =
    METHODS.some((r) => r.pattern.test(affirmative)) &&
    /\b(?:evaluat\w*|experiment\w*|validation|benchmark\w*)\b|实验|验证|评估/iu.test(affirmative) &&
    /\b(?:results|achiev\w*|dice|auc|accuracy)\b|结果|准确率/iu.test(affirmative);
  const logicProblems = complete ? PROBLEMS.filter((r) => r.pattern.test(body)).map((r) => r.id) : [];
  const repositories = [...new Set(links(body).map(repoKey).filter(Boolean))];
  const statements = parts.flatMap((s) => s.split(/[;；]\s*/u));
  const data = openDataStatements(statements);
  const dataOnly = new Set(data.map(({ link }) => repoKey(link)).filter(Boolean));
  // A repository disclosed for a dataset may independently host code. Require
  // an explicit code statement for that same repository, in either order.
  if (dataOnly.size)
    for (const statement of statements) {
      const urls = links(statement);
      if (urls.length !== 1) continue;
      const text = statement.replace(resourceUrl, "");
      if (codeCue.test(text) && !unreleased.test(text)) dataOnly.delete(repoKey(urls[0]));
    }
  return { logicProblems, repositories, data, dataOnly };
}

const codeCue = /\b(?:code|software|implementation)\b|代码|源码/iu;
const unreleased =
  /\b(?:not|no|never|cannot|unavailable|private|restricted|controlled[- ]access|will|plans?|planned|future|pending|soon|to be (?:made |publicly )?(?:publicly )?(?:available|released|accessible)|(?:on|upon|by) (?:reasonable )?request|after (?:acceptance|publication)|approval|with permission)\b|不公开|未开放|未公开|将开放|计划|拟公开|申请后|需申请|私有|受限/iu;
// Only bind an availability predicate to data or a coordinated subject like
// "dataset and source code". A data preprocessing script is not a dataset.
const releasedData =
  /\b(?:data|datasets?)(?:\s+(?:and|&)\s+(?:the\s+)?(?:(?:source|benchmark|evaluation|analysis|training|preprocessing|inference)\s+)?(?:code|software|implementation|models?))?\s+(?:(?:is|are|has been|have been|also|now|made|openly|freely|publicly)\s+){0,4}(?:available|released|accessible|downloadable)\b|数据集?(?:[和及与](?:源?代码|源码))?(?:均|现)?(?:可下载|已开放|已公开)/iu;
const dataHost =
  /^(?:zenodo\.org|figshare\.com|openneuro\.org|physionet\.org|kaggle\.com|grand-challenge\.org|huggingface\.co\/datasets)\//iu;
function openDataStatements(statements: string[]) {
  const result: { link: string; statement: string }[] = [];
  for (const statement of statements) {
    const urls = links(statement);
    if (!urls.length) continue;
    if (unreleased.test(statement.replace(resourceUrl, ""))) continue;
    // A hosting service can also contain code. Require a data cue bound to the link.
    const known = urls.filter((url) => dataHost.test(urlKey(url)));
    const link = known.length === 1 ? known[0] : urls.length === 1 ? urls[0] : null;
    if (!link || !urlKey(link)) continue;
    const prefix = statement.slice(0, statement.indexOf(link));
    const dataClause = prefix.split(/[,，]\s*|\b(?:while|whereas|but)\b/iu).at(-1)!;
    const release = releasedData.exec(dataClause);
    const direct =
      known.length &&
      /(?:\b(?:data|datasets?)\b(?:\s+(?:at|on|from))?|数据集?)\s*[:：(（]?\s*$/iu.test(dataClause);
    if (!direct && !release) continue;
    if (release && codeCue.test(dataClause.slice(release.index + release[0].length))) continue;
    result.push({ link, statement: statement.trim() });
  }
  return result;
}

function datasetTrajectory(
  datasets: Map<string, Map<string, Evidence>>,
  papers: Map<string, Paper>,
  codeByPaper: Map<string, Evidence>,
) {
  // References were added in publication order. Never combine dates from different links.
  const resources = [...datasets.values()].map((references) => {
    const entries = [...references.values()];
    const span = daysBetween(
      papers.get(entries[0].id)!.publishedAt,
      papers.get(entries.at(-1)!.id)!.publishedAt,
    );
    const common = span >= 365 ? entries.find((entry) => codeByPaper.has(entry.id)) : undefined;
    return { entries, span, common };
  });
  resources.sort((a, b) => Number(!!b.common) - Number(!!a.common) || b.span - a.span);
  const best = resources[0];
  if (!best) return { data: [], dataSpanDays: 0, linkedCode: undefined };
  const { entries, span, common } = best;
  const sample = new Set([entries[0], entries.at(-1)!]);
  if (common) sample.add(common);
  for (const resource of resources) {
    if (sample.size >= 3) break;
    sample.add(resource.entries[0]);
  }
  return {
    data: [...sample].sort((a, b) => byPublicationDay(papers.get(a.id)!, papers.get(b.id)!)),
    dataSpanDays: span,
    linkedCode: common && codeByPaper.get(common.id),
  };
}
