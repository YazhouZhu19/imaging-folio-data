import { integrityCues } from "./integrity-cues";

export type PublicationEvent = {
  record: string;
  doi: string;
  pmid: string;
  noticeDoi: string;
  noticePmid: string;
  date: string;
  type: "retraction" | "concern" | "correction" | "reinstatement";
};

type Label = { zh: string; en: string };
type ReviewNote = {
  doi: string;
  checked: string;
  kind: "split" | "consistency";
  quote: string;
  url: string;
  note: Label;
};
export type PublicationIndex = {
  checked: string;
  total: number;
  events: PublicationEvent[];
  reviews?: ReviewNote[];
  screening?: {
    checked: string;
    pubmed: string;
    threshold: number;
    retracted: number;
    withdrawn: number;
    riskPapers: number;
    riskProjects: number;
    figures: number;
    imagePapers: number;
    references: number;
    referencePapers: number;
    projectReferences: number;
    metrics: number;
    artifacts: number;
    independent: number;
    projects: number;
    findings: Record<string, { kind: string; detail: string; url: string; review: boolean }[]>;
  };
};
type PaperText = { id: string; doi?: string | null; pmid?: string | null; title: string; abstract: string };
export type IntegrityResult = {
  state: "retracted" | "notice" | "review" | "context" | "unflagged" | "unknown";
  findings: { id: string; status: "observed" | "review" | "unknown"; message: Label; excerpt?: string }[];
  references: { id: string; title: string; url: string; basis: Label }[];
};

const types = {
  retraction: { zh: "撤稿", en: "Retraction" },
  concern: { zh: "关注声明", en: "Expression of concern" },
  correction: { zh: "更正", en: "Correction" },
  reinstatement: { zh: "恢复发表", en: "Reinstatement" },
};
const doi = (value?: string | null) => {
  const id =
    value
      ?.trim()
      .toLowerCase()
      .replace(/^(?:https?:\/\/(?:dx\.)?doi\.org\/|doi:\s*)/, "")
      .trim() ?? "";
  return /^10\.\d{4,9}\/[^\s\x00-\x1f\x7f]+$/.test(id) ? id : "";
};
const pmid = (value?: string | null) => (value && /^[1-9]\d*$/.test(value.trim()) ? value.trim() : "");
function day(value: string) {
  return (
    typeof value === "string" &&
    /^\d{4}-\d{2}-\d{2}$/.test(value) &&
    Number.isFinite(Date.parse(value)) &&
    new Date(value).toISOString().slice(0, 10) === value
  );
}

export function validPublicationIndex(value: unknown): value is PublicationIndex {
  const index = value as PublicationIndex | null;
  if (
    !index ||
    !day(index.checked) ||
    !Number.isSafeInteger(index.total) ||
    index.total < 1 ||
    !Array.isArray(index.events) ||
    index.events.length > index.total
  )
    return false;
  const audit = index.screening;
  if (
    audit !== undefined &&
    (!audit ||
      !day(audit.checked) ||
      !day(audit.pubmed) ||
      ![
        audit.retracted,
        audit.withdrawn,
        audit.threshold,
        audit.riskPapers,
        audit.riskProjects,
        audit.figures,
        audit.references,
        audit.metrics,
        audit.artifacts,
        audit.independent,
        audit.projects,
        audit.imagePapers,
        audit.referencePapers,
        audit.projectReferences,
      ].every((n) => Number.isSafeInteger(n) && n >= 0) ||
      !audit.findings ||
      typeof audit.findings !== "object" ||
      Array.isArray(audit.findings) ||
      !Object.values(audit.findings).every(
        (rows) =>
          Array.isArray(rows) &&
          rows.every(
            (r) =>
              r &&
              ["image", "reference", "repro", "publication"].includes(r.kind) &&
              typeof r.review === "boolean" &&
              typeof r.detail === "string" &&
              typeof r.url === "string" &&
              (!r.url || /^https:\/\/[^\s/@]+\//.test(r.url)),
          ),
      ))
  )
    return false;
  const ids = new Set<string>();
  for (const e of index.events) {
    if (
      !e ||
      ![e.doi, e.pmid, e.noticeDoi, e.noticePmid, e.record, e.date, e.type].every(
        (v) => typeof v === "string",
      ) ||
      !Object.hasOwn(types, e.type) ||
      !day(e.date) ||
      !/^[1-9]\d*$/.test(e.record) ||
      ids.has(e.record) ||
      !(e.doi || e.pmid) ||
      e.doi !== doi(e.doi) ||
      e.pmid !== pmid(e.pmid) ||
      e.noticeDoi !== doi(e.noticeDoi) ||
      e.noticePmid !== pmid(e.noticePmid)
    )
      return false;
    ids.add(e.record);
  }
  return (
    index.reviews === undefined ||
    (Array.isArray(index.reviews) &&
      index.reviews.every(
        (r) =>
          r &&
          [r.doi, r.quote, r.url, r.note?.zh, r.note?.en].every((t) => typeof t === "string" && t.trim()) &&
          r.doi === doi(r.doi) &&
          day(r.checked) &&
          (r.kind === "split" || r.kind === "consistency") &&
          /^https:\/\/[^\s/@]+\//.test(r.url),
      ))
  );
}

const documentation = "https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/";
function noticeLink(event: PublicationEvent) {
  if (doi(event.noticeDoi))
    return "https://doi.org/" + event.noticeDoi.split("/").map(encodeURIComponent).join("/");
  if (pmid(event.noticePmid)) return "https://pubmed.ncbi.nlm.nih.gov/" + event.noticePmid + "/";
  return documentation;
}

// A paper's own identifiers are the only join keys. Never propagate status via a
// related version, a shared title, an abstract citation or the notice identifier.
export function publicationIdentity(paper: Pick<PaperText, "id" | "doi" | "pmid">) {
  // arXiv imports can carry a journal version's DOI in the doi field.
  return /^arxiv:/i.test(paper.id)
    ? { originalDoi: "", originalPmid: "" }
    : { originalDoi: doi(paper.doi), originalPmid: pmid(paper.pmid) };
}

export function checkIntegrity(paper: PaperText, asOf: string, index?: PublicationIndex): IntegrityResult {
  const findings: IntegrityResult["findings"] = [];
  const references: IntegrityResult["references"] = [];
  const { originalDoi, originalPmid } = publicationIdentity(paper);
  const usable = index && index.checked <= asOf ? index : undefined;
  const matched =
    usable?.events.filter(
      (e) =>
        e.date <= usable.checked &&
        ((originalDoi && e.doi === originalDoi) || (originalPmid && e.pmid === originalPmid)),
    ) ?? [];
  let retraction = "",
    reinstatement = "",
    concern = "",
    conflict = false;
  for (const event of matched) {
    const label = types[event.type];
    const mismatch = Boolean(
      (originalDoi && event.doi && originalDoi !== event.doi) ||
        (originalPmid && event.pmid && originalPmid !== event.pmid),
    );
    const key = originalDoi && originalDoi === event.doi ? "DOI " + originalDoi : "PMID " + originalPmid;
    const source = "Retraction Watch #" + event.record + " · " + event.date;
    const url = noticeLink(event);
    references.push({
      id: "rw:" + event.record,
      title: url === documentation ? "Crossref · Retraction Watch" : source,
      url,
      basis: {
        zh: label.zh + " · " + key + (mismatch ? "，另一标识有冲突，需核对原文。" : "，与原文匹配。"),
        en:
          label.en +
          " · " +
          key +
          (mismatch
            ? " matches but the other identifier conflicts. Check the original."
            : " matches the original article."),
      },
    });
    if (mismatch) {
      conflict = true;
      continue;
    }
    if (event.type === "retraction" && event.date > retraction) retraction = event.date;
    if (event.type === "reinstatement" && event.date > reinstatement) reinstatement = event.date;
    if (event.type === "concern" && event.date > concern) concern = event.date;
  }
  const ambiguous = conflict || Boolean(retraction && retraction === reinstatement);
  const retracted = !ambiguous && retraction > reinstatement;
  if (matched.length) {
    findings.push({
      id: "publication",
      status: ambiguous || concern > reinstatement ? "review" : "observed",
      message: ambiguous
        ? {
            zh: "标识或通告时间有冲突，请核对出版方记录。",
            en: "Identifiers or notice dates conflict. Check the publisher’s record.",
          }
        : retracted
          ? {
              zh: "原文匹配撤稿通告。请查阅通告了解原因。",
              en: "A retraction matches the original paper. Read the notice for the reason.",
            }
          : reinstatement && reinstatement >= concern
            ? {
                zh: "记录含恢复发表通告，请确认当前版本。",
                en: "A reinstatement is recorded. Verify the current version.",
              }
            : {
                zh: "原文匹配出版更新，请核对其影响。",
                en: "An editorial update matches the original paper. Check what changed.",
              },
    });
  }
  const cues = integrityCues(paper.title, paper.abstract);
  for (const { kind, excerpt, zh, en } of cues) {
    // A dated note can answer only its own split question, with the *same*
    // sentence. Other issues or a revised abstract still require review.
    const note = usable?.reviews?.find(
      (r) =>
        r.doi === originalDoi &&
        r.kind === kind &&
        r.checked <= asOf &&
        (kind === "split" ? excerpt === r.quote : excerpt.includes(r.quote)),
    );
    const explained = note && kind === "split";
    findings.push({
      id: kind,
      status: kind === "notice" || explained ? "observed" : "review",
      message: explained
        ? {
            zh: "摘要提到按图像划分，正文补充了患者分组说明。",
            en: "The paper clarifies patient separation for the image split described in the abstract.",
          }
        : { zh, en },
      excerpt,
    });
    if (note)
      references.push({
        id: "context:" + kind,
        title: "DOI " + originalDoi + " · " + note.checked,
        url: note.url,
        basis: note.note,
      });
  }
  const audit = usable?.screening;
  if (audit && audit.checked <= asOf && Object.hasOwn(audit.findings, paper.id)) {
    for (const f of audit.findings[paper.id]) {
      const label = (
        { image: "图版查重", reference: "引文核对", repro: "实验复算", publication: "出版状态" } as Record<
          string,
          string
        >
      )[f.kind];
      const message = { zh: label + " · " + f.detail, en: f.detail };
      findings.push({ id: f.kind, status: f.review ? "review" : "observed", message });
      if (f.url)
        references.push({
          id: "audit:" + f.kind,
          title: "Evidence · " + audit.checked,
          url: f.url,
          basis: message,
        });
    }
  }
  const missing = !paper.abstract.trim();
  if (missing)
    findings.push({
      id: "missing",
      status: "unknown",
      message: {
        zh: "无可用摘要，无法检查数值和数据划分。",
        en: "No abstract is available for numerical and split checks.",
      },
    });
  const coverage = !usable
    ? { zh: "截止日内没有可用的出版更新索引。", en: "No publication index is available within the cutoff." }
    : !originalDoi && !originalPmid
      ? {
          zh: "无原文 DOI 或 PMID，未核对出版状态。",
          en: "No original DOI or PMID is available for checking publication status.",
        }
      : {
          zh: "Retraction Watch 索引日期为 " + usable.checked + (matched.length ? "。" : "，未匹配到通告。"),
          en:
            "Retraction Watch index dated " +
            usable.checked +
            (matched.length ? "." : " has no matching notice."),
        };
  findings.push({
    id: "limits",
    status: "unknown",
    message: {
      zh:
        coverage.zh +
        "全库逐条筛查，图版、引文和实验核查受可获取材料和处理进度限制。缺失数据不计分，未命中不能证明可靠。",
      en:
        coverage.en +
        " Figure, citation and result checks depend on available evidence. Missing data carry no penalty. A clear screen cannot establish validity.",
    },
  });
  const state = retracted
    ? "retracted"
    : findings.some((f) => f.status === "review")
      ? "review"
      : matched.length || cues.some((c) => c.kind === "notice")
        ? "notice"
        : cues.length
          ? "context"
          : missing
            ? "unknown"
            : "unflagged";
  return { state, findings, references };
}

// Keep the frequently loaded catalog small. Only flagged rows carry evidence.
// An edition without a screening version must never default to "unflagged".
export function catalogIntegrity(result: IntegrityResult) {
  if (result.state === "unflagged" && !result.findings.some((f) => f.status === "observed")) return undefined;
  if (result.state === "unknown") return { state: result.state };
  return {
    state: result.state,
    reasons: result.findings
      .filter((f) => f.status !== "unknown")
      .map((f) => ({
        kind: f.id,
        message: f.message.en,
        ...(f.excerpt ? { excerpt: f.excerpt } : {}),
      })),
    ...(result.references.length
      ? { links: result.references.map((r) => ({ title: r.title, url: r.url, basis: r.basis.en })) }
      : {}),
  };
}
