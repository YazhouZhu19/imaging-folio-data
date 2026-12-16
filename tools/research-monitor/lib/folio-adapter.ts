import { textOnly } from "./classify";
import { ANALYSIS_TAXONOMY, type AnalysisResult, type Direction, type Evidence } from "./integrated-analysis";
import { paperScope } from "./paper-scope";
import { groupWorks } from "./paper-works";
import { safeSignalUrl, type GitHubSignal, type NewsSignal, type ResearchSignal } from "./research-signals";
import type { Paper } from "./types";

// Only the display copy is normalized. The original multilingual text remains
// available to the classifier, work grouping, synchronization and exports.
const cjk =
  /[\p{Script=Han}\p{Script=Hangul}\p{Script=Hiragana}\p{Script=Katakana}\u3000-\u303f\uff00-\uffef]/gu;
function plain(value?: string | null) {
  if (!value) return "";
  const text = textOnly(
    value
      .replace(/<\/?su[bp]>/gi, "")
      .replace(/\[&ge;\]/g, "≥")
      .replace(/\[&le;\]/g, "≤"),
  );
  return (text.includes("@") ? text.replace(/[\w.+%-]+@[\w.-]+\.[a-z]{2,}/gi, "") : text)
    .replace(cjk, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function publicLink(url: string) {
  return /^https:\/\//i.test(url) && safeSignalUrl(url);
}

function validPublication(value: string, asOf: string) {
  const day = value.slice(0, 10);
  return (
    /^\d{4}-\d{2}-\d{2}$/.test(day) &&
    day <= asOf &&
    Number.isFinite(Date.parse(value)) &&
    new Date(day).toISOString().slice(0, 10) === day
  );
}

/** Project the same eligible works and representatives used in analyzeResearch. */
export function folioPapers(papers: readonly Paper[], asOf = new Date().toISOString().slice(0, 10)) {
  const eligible = papers.filter(
    (p) => p.dateAnomaly !== "future" && validPublication(p.publishedAt, asOf) && paperScope(p) === "core",
  );
  return groupWorks(eligible, { titleAuthors: false })
    .map((group) => {
      const members = [...group].sort(
        (a, b) => b.abstract.length - a.abstract.length || a.id.localeCompare(b.id),
      );
      const p = members[0];
      const text = p.title + ". " + (p.originalAbstract || p.abstract);
      const match = (type: "directions" | "scenarios") =>
        ANALYSIS_TAXONOMY[type].filter((rule) => rule.pattern.test(text)).map((rule) => rule.id);
      return {
        id: p.id,
        paperIds: members.map((member) => member.id),
        title: plain(p.title).replace(/^[‘’:,][\s‘’:,]+\s+/u, "") || "Untitled article",
        date: p.publishedAt.slice(0, 10),
        url: members.find((member) => publicLink(member.url))?.url ?? "",
        journal: plain(p.venue),
        doi: p.doi || "",
        source: plain(p.source),
        authors: p.authors.map((a) => plain(a.name)).filter(Boolean),
        directions: match("directions"),
        scenarios: match("scenarios"),
        abstract: plain(p.abstract),
      };
    })
    .sort((a, b) => b.date.localeCompare(a.date) || a.id.localeCompare(b.id));
}
export type FolioPaper = ReturnType<typeof folioPapers>[number];

const topicLabels = new Map(
  Object.entries({
    ct: "CT",
    mri: "MRI",
    "ct-mri": "CT & MRI",
    xray: "X-ray",
    "pet-spect": "PET & SPECT",
    "nifti-itk": "NIfTI & ITK",
    "dicom-pacs": "DICOM & PACS",
    ai: "AI",
    pytorch: "PyTorch",
    cnn: "CNN",
    dicom: "DICOM",
    monai: "MONAI",
    "3d": "3D",
  }),
);
const collectionTags = new Set(["forked-projects", "featured", "curated", "paper-code"]);

function signalTopics(row: ResearchSignal) {
  const labels = new Set<string>();
  for (const raw of [...(row.discoveryGroups ?? []), ...row.topics]) {
    if (collectionTags.has(raw)) continue;
    const tag = plain(raw);
    if (tag)
      labels.add(topicLabels.get(tag) ?? tag.replaceAll("-", " ").replace(/^./, (c) => c.toUpperCase()));
  }
  return [...labels];
}

function repository(row: GitHubSignal) {
  return {
    id: row.id,
    key: row.fullName,
    url: row.url,
    description: plain(row.summary),
    stars: row.stars,
    forks: row.forks,
    language: plain(row.language),
    date: (row.pushedAt || row.updatedAt || row.publishedAt || "").slice(0, 10),
    topics: signalTopics(row),
    archived: row.archived,
    relevance: row.relevance?.level,
  };
}
function newsItem(row: NewsSignal) {
  const title = plain(row.title) || "Untitled article";
  const description = row.summaryKind === "publisher-excerpt" ? plain(row.summary) : "";
  return {
    id: row.id,
    title,
    url: row.url,
    date: row.publishedAt?.slice(0, 10) ?? "",
    source: plain(row.publisher),
    description: description.startsWith(title) ? "" : description,
    topics: signalTopics(row),
    relevance: row.relevance?.level,
  };
}

export type FolioRepo = ReturnType<typeof repository>;
export type FolioNews = ReturnType<typeof newsItem>;

export function folioSignals(rows: readonly ResearchSignal[], kind: "github"): FolioRepo[];
export function folioSignals(rows: readonly ResearchSignal[], kind: "news"): FolioNews[];
export function folioSignals(
  rows: readonly ResearchSignal[],
  kind: ResearchSignal["kind"],
): FolioRepo[] | FolioNews[];
export function folioSignals(rows: readonly ResearchSignal[], kind: ResearchSignal["kind"]) {
  if (kind === "github") {
    return rows
      .filter(
        (row): row is GitHubSignal =>
          row.kind === "github" &&
          publicLink(row.url) &&
          row.url.replace(/\/$/, "").toLowerCase() === "https://github.com/" + row.fullName.toLowerCase(),
      )
      .map(repository)
      .sort((a, b) => b.stars - a.stars || b.forks - a.forks || a.key.localeCompare(b.key));
  }
  return rows
    .filter((row): row is NewsSignal => row.kind === "news" && publicLink(row.url))
    .map(newsItem)
    .sort((a, b) => b.date.localeCompare(a.date) || a.id.localeCompare(b.id));
}

function examples(evidence: Evidence[]) {
  return evidence.flatMap(({ title, url, kind }) => {
    const name = plain(title);
    return name && publicLink(url) ? [{ title: name, url, kind }] : [];
  });
}
function facets(rows: Direction["facets"]["problems"]) {
  return rows.map((row) => ({ name: row.label.en, counts: row.counts, evidence: examples(row.evidence) }));
}

/** Preserve ranking, evidence counts and comparison windows from the snapshot.
 * Empty series mean that the full paper archive has not been loaded yet. */
export function folioDirections(result: AnalysisResult, papers?: readonly FolioPaper[]) {
  const [year, month] = result.asOf.split("-").map(Number);
  const monthKeys = Array.from({ length: 12 }, (_, i) =>
    new Date(Date.UTC(year, month - 12 + i, 1)).toISOString().slice(0, 7),
  );
  const series = new Map(result.directions.map(({ id }) => [id, papers ? monthKeys.map(() => 0) : []]));
  for (const paper of papers ?? []) {
    if (paper.date > result.asOf) continue;
    const index = monthKeys.indexOf(paper.date.slice(0, 7));
    if (index < 0) continue;
    for (const id of paper.directions) {
      const counts = series.get(id);
      if (counts) counts[index]++;
    }
  }
  return result.directions.map((d) => ({
    id: d.id,
    name: d.label.en,
    counts: d.counts,
    shares: d.shares,
    comparison: d.comparison,
    score: d.score,
    mainstream: d.mainstream,
    evidence: examples(d.evidence),
    facets: {
      problems: facets(d.facets.problems),
      methods: facets(d.facets.methods),
      scenarios: facets(d.facets.scenarios),
    },
    months: series.get(d.id) ?? [],
    monthKeys,
  }));
}
export type FolioDirection = ReturnType<typeof folioDirections>[number];
