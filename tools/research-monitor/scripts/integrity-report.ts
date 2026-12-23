import type { PriorityNote } from "./integrity-direct";
import assert from "node:assert/strict";
import { checkIntegrity, publicationIdentity } from "../lib/integrity";
import type { Paper } from "../lib/types";
import type { ResearchSignalsData } from "../lib/research-signals";
import type { DeepCase } from "./integrity-policy";
import type { verifiedGate } from "./integrity-gate";

type Kind = "paper" | "github";
type Finding = { family: string; detail: string; detailZh?: string; url?: string; points?: number };
type Decision = {
  latest?: PriorityNote;
  followup?: PriorityNote;
  priority?: PriorityNote;
  id: string;
  kind: Kind;
  title: string;
  doi?: string;
  pmid?: string;
  url?: string;
  deep?: Omit<DeepCase, "triggers" | "fingerprint" | "grounds" | "id" | "outcome"> & {
    outcome: DeepCase["outcome"] | "changed";
  };
  state: "removed" | "review" | "context";
  reason?: string;
  date: string;
  score: number;
  evidence: Finding[];
};
type Check = {
  kind: Kind;
  id: string;
  total: number;
  checked: number;
  missing: number;
  failed: number;
  pending: number;
  labelZh: string;
  labelEn: string;
  noteZh?: string;
  noteEn?: string;
  units?: number;
};
export function integrityCoverage(input: Omit<Check, "missing">): Check {
  const missing = input.total - input.checked - input.failed - input.pending;
  for (const n of [input.total, input.checked, input.failed, input.pending, missing, input.units ?? 0])
    assert.ok(Number.isSafeInteger(n) && n >= 0, "Invalid " + input.id + " coverage");
  return { ...input, missing };
}
export function createIntegrityReport(
  { gate, admission, publication }: Awaited<ReturnType<typeof verifiedGate>>,
  papers: Paper[],
  signals: ResearchSignalsData,
  collectedAt: string,
) {
  const { checked, scanned } = admission;
  const records: Decision[] = gate.ledger.map(
    ({ fingerprint: _, emptyProof: _proof, reviewSha: _sha, sourceSha: _sourceSha, ...r }) => ({
      ...r,
      title: r.title || r.doi || r.id,
      state: "removed",
    }),
  );
  const projects = signals.records.filter((r) => r.kind === "github");
  // Evaluate every paper in the archive, including works outside the visible catalog.
  for (const p of papers) {
    const cues = checkIntegrity(
      { ...p, abstract: p.originalAbstract || p.abstract || "" },
      checked,
      gate.publication,
    );
    const entry = gate.reviews.get(p.id);
    const extra = gate.expanded.flags.get(p.id);
    const evidence: Finding[] = [...(extra ?? []), ...(entry?.evidence ?? [])];
    for (const f of cues.findings) {
      if (f.status === "unknown") continue;
      const source = cues.references.find((r) =>
        f.id === "publication" ? r.id.startsWith("rw:") : r.id === "context:" + f.id,
      );
      const quote = f.excerpt ? " · " + f.excerpt.slice(0, 320) : "";
      evidence.push({
        family: f.id,
        detail: f.message.en + quote,
        detailZh: f.message.zh + quote,
        url: source?.url,
        points: 0,
      });
    }
    if (!evidence.length && !gate.deep.has(p.id) && !gate.priority.has(p.id)) continue;
    const { originalDoi, originalPmid } = publicationIdentity(p);
    const review =
      entry?.identityChanged ||
      !!extra?.length ||
      cues.state === "review" ||
      entry?.evidence.some((f) => f.points || f.family === "publication");
    records.push({
      id: p.id,
      title: p.title,
      kind: "paper",
      url: p.url,
      doi: originalDoi,
      pmid: originalPmid,
      date: checked,
      score: entry?.score ?? 0,
      state: review ? "review" : "context",
      evidence,
    });
  }
  for (const p of projects) {
    const r = gate.reviews.get(p.id);
    const extra = gate.expanded.flags.get(p.id);
    if (r || extra || gate.deep.has(p.id) || gate.priority.has(p.id))
      records.push({
        id: p.id,
        title: p.title,
        kind: "github",
        url: p.url,
        date: checked,
        score: r?.score ?? 0,
        state: r?.score || extra || r?.identityChanged ? "review" : "context",
        evidence: [...(extra ?? []), ...(r?.evidence ?? [])],
      });
  }
  for (const item of records) {
    const reviewed = gate.deep.get(item.id);
    const outcome = gate.outcomes.get(item.id);
    if (!reviewed || !outcome) continue;
    const { triggers, fingerprint, grounds, id, ...details } = reviewed;
    item.deep = { ...details, outcome };
    if (item.state !== "removed") item.state = outcome === "retained" ? "context" : "review";
  }
  for (const item of records) {
    const priority = gate.priority.get(item.id);
    if (!priority) continue;
    item.priority = priority;
    item.followup = gate.followup.get(item.id);
    item.latest = gate.latest.get(item.id);
    const current = item.latest ?? item.followup ?? priority;
    if (item.state !== "removed")
      item.state = current.outcome === "retained" && !gate.expanded.flags.has(item.id) ? "context" : "review";
  }
  const order = { removed: 0, review: 1, context: 2 };
  records.sort((a, b) => order[a.state] - order[b.state] || b.score - a.score || a.id.localeCompare(b.id));
  const countsFor = (kind: Kind, retained: number) => {
    const removed = records.filter((r) => r.kind === kind && r.state === "removed").length;
    const review = records.filter((r) => r.kind === kind && r.state === "review").length;
    return { before: retained + removed, scanned: scanned[kind], retained, removed, review };
  };
  const counts = { paper: countsFor("paper", papers.length), github: countsFor("github", projects.length) };
  const checks: Check[] = [];
  const repro = gate.evidence.repro.summary;
  const refs = gate.raw.references.summary;
  for (const kind of ["paper", "github"] as const) {
    const paper = kind === "paper",
      total = scanned[kind];
    const add = (
      id: string,
      labelZh: string,
      labelEn: string,
      n: number,
      options: Partial<Pick<Check, "units" | "failed" | "pending" | "noteZh" | "noteEn">> = {},
    ) => {
      checks.push(
        integrityCoverage({
          kind,
          total,
          id,
          labelZh,
          labelEn,
          checked: n,
          failed: 0,
          pending: 0,
          ...options,
        }),
      );
    };
    add("screen", "逐条入库筛查", "Admission screening", total, {
      noteZh: "身份、移除记录、可用证据与风险规则",
      noteEn: "Identity, exclusions, available evidence and risk rules",
    });
    if (paper)
      add("publication", "原文撤稿核对", "Original publication status", admission.publicationIds, {
        noteZh:
          "Retraction Watch " +
          gate.publication.checked +
          " · PubMed " +
          gate.evidence.pubmed.checked +
          "。预印本不沿用期刊版撤稿状态。",
        noteEn:
          "Retraction Watch " +
          gate.publication.checked +
          " · PubMed " +
          gate.evidence.pubmed.checked +
          ". Preprints are assessed separately.",
      });
    add(
      "abstract",
      paper ? "摘要与实验设计" : "项目说明与实验材料",
      paper ? "Abstract and study design" : "Project descriptions and materials",
      paper ? repro.abstracts : repro.projectMaterials,
      paper
        ? {}
        : {
            noteZh:
              repro.readmeExcerpts +
              " 个项目有 README 摘录，" +
              repro.explicitPairs +
              " 对论文与代码存在明确关联。",
            noteEn:
              repro.readmeExcerpts +
              " README excerpts and " +
              repro.explicitPairs +
              " explicit paper–repository links.",
          },
    );
    const im = gate.raw.images.summary[paper ? "papers" : "projects"];
    if (paper && im.digestRecords)
      add("digest", "图版文件指纹比对", "Figure file fingerprints", im.digestRecords, {
        units: im.digests,
        noteZh: "相同文件仅作为候选，需进一步检查像素和来源。",
        noteEn: "Matching files are candidates for pixel and attribution checks.",
      });
    add("image", "图版像素查重", "Pixel-level figure comparison", im.checked, {
      units: im.figures,
      failed: im.failed,
      pending: im.pending + (im.digestOnly ?? 0),
      noteZh: "至少比较一幅图，含 " + im.partial + " 条部分完成的记录。",
      noteEn: "At least one image compared, including " + im.partial + " partial records.",
    });
    add(
      "local",
      "本地引用标识检索",
      "Local reference identifier scan",
      refs.local[paper ? "paperRecordsWithMaterials" : "projectRecordsWithMaterials"],
      {
        units: refs.local[paper ? "paperIdentifiers" : "projectIdentifiers"],
        noteZh:
          "定位 DOI、PMID 及 arXiv 链接，库内未命中不计分。" +
          (!paper && refs.local.projectRegistryQueries
            ? "已向登记机构核对 " +
              refs.local.projectRegistryQueries +
              " 个项目引用标识，命中 " +
              refs.local.projectRegistryMatches +
              " 个。"
            : ""),
        noteEn:
          "Locate DOI, PMID and arXiv links. Absence from the local index carries no penalty." +
          (!paper && refs.local.projectRegistryQueries
            ? " Registry hits: " +
              refs.local.projectRegistryMatches +
              " / " +
              refs.local.projectRegistryQueries +
              "."
            : ""),
      },
    );
    const online = paper ? refs.online : refs.projectOnline;
    const pending = online.pending + Math.max(0, online.partial + online.complete - online.withChecks);
    add("reference", "参考文献元数据核对", "Reference metadata checks", online.withChecks, {
      units: online.checked,
      failed: online.failed,
      pending,
      noteZh:
        "至少核对一条引用。取得 " +
        online.withBibliography +
        " 份书目，含 " +
        online.identified +
        " 条引文，其中 " +
        online.verified +
        " 条匹配，" +
        online.unresolved +
        " 条暂无法确认，" +
        (online.mismatches + online.conflicts) +
        " 条需核对差异。",
      noteEn:
        "At least one citation checked. " +
        online.withBibliography +
        " bibliographies with " +
        online.identified +
        " entries, " +
        online.verified +
        " matching and " +
        online.unresolved +
        " unresolved citations and " +
        (online.mismatches + online.conflicts) +
        " discrepancies to check.",
    });
    add("repro", "结果复算", "Recomputed results", repro[kind + "Recomputed"], {
      units: repro[kind + "Checks"],
      noteZh:
        "可提取指标的记录有 " +
        repro[paper ? "papersWithScores" : "projectsWithScores"] +
        " 条。仅统计具备复算条件且已计算的记录。",
      noteEn:
        repro[paper ? "papersWithScores" : "projectsWithScores"] +
        " records had metrics. Only actual recalculations are counted.",
    });
  }
  const extension = gate.expanded;
  const { papers: expandedPapers, projects: expandedProjects } = extension.batches.datachecks.summary;
  for (const c of extension.coverage) {
    const total = c.kind === "paper" ? expandedPapers : expandedProjects;
    checks.push(
      integrityCoverage({
        id: c.id,
        kind: c.kind,
        total,
        checked: c.checked,
        units: c.units,
        pending: c.id === "code-repo" ? total - c.checked : 0,
        failed: 0,
        labelZh: c.label,
        labelEn: c.label,
        noteZh: c.note,
        noteEn: c.note,
      }),
    );
  }
  const listed = new Set(records.map((r) => r.id));
  const context = [...papers, ...projects]
    .filter((r) => !listed.has(r.id) && Object.hasOwn(extension.profiles, r.id))
    .map((r) => [r.id, r.title, r.url]);
  return {
    schemaVersion: 1,
    expanded: {
      checked: extension.checked,
      papers: expandedPapers,
      projects: expandedProjects,
      records: extension.flags.size,
      profiles: extension.profiles,
      context,
    },
    screeningFindings: publication.screening.findings,
    checked,
    collectedAt,
    threshold: 80,
    counts,
    checks,
    records,
    artifacts: repro.artifactChecks,
    independent: repro.independentChecks,
    signalsGeneratedAt: signals.generatedAt,
  };
}
