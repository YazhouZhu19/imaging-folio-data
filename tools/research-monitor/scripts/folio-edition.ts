import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import type { AnalysisSnapshot } from "../lib/analysis-snapshot";
import { folioDirections, folioPapers, folioSignals } from "../lib/folio-adapter";
import type { GitHubSignal, ResearchSignal } from "../lib/research-signals";
import {
  catalogIntegrity,
  publicationIdentity,
  checkIntegrity,
  validPublicationIndex,
  type PublicationIndex,
} from "../lib/integrity";
import type { Paper } from "../lib/types";

const digest = (text: string) => createHash("sha256").update(text).digest("hex");

const imaging =
  /\b(?:CT|MRI|fMRI|x.?ray|OCT|DICOM|mammogra\w*|radiolog\w*|(?:medical |biomedical |retinal |brain |cancer |tumou?r |chest |breast |histopatholog\w* |oncologic |pathology |cardiac |lung )(?:imaging|images?|scans?|segmentation|classification|diagnos\w*|detection)|PET.?CT|ultrasound|echocardiogra\w*|magnetic resonance|computed tomography|fundus|endoscop\w*|colonoscopy|radiomics|microscopy|digital pathology|whole.slide|histopatholog\w*|neuroimag\w*|radiogra\w*)\b/i;

async function reviewLinks() {
  const read = async (name: string) =>
    JSON.parse(await readFile(new URL(`../public/folio/${name}`, import.meta.url), "utf8"));
  const review: { code: { name: string; linked: string[] }[] }[] = await read("review-2026-12-16.json");
  const previous: { repos: { title: string }[] }[] = await read("history-2026-11-17.json");
  const linked = review.flatMap((r) => r.code.filter((c) => c.linked.length).map((c) => c.name));
  linked.push(...previous.flatMap((r) => r.repos.map((c) => c.title)));
  // General-purpose toolkits highlighted in the approved edition.
  linked.push("MIC-DKFZ/nnUNet", "Project-MONAI/MONAI");
  return new Set(linked.map((name) => name.toLowerCase()));
}

// Keep every reviewed active direct repository, even with zero stars or no
// description. Then reserve space for recent imaging work before the star ranking.
export function selectFolioRepositories(
  rows: readonly ResearchSignal[],
  asOf: string,
  linked: ReadonlySet<string>,
) {
  const candidates = rows.filter(
    (row): row is GitHubSignal =>
      row.kind === "github" &&
      row.relevance?.level === "direct" &&
      !row.archived &&
      (row.stars >= 8 || linked.has(row.fullName.toLowerCase())),
  );
  const ranked = folioSignals(
    candidates.map((row) => {
      if (row.summary || !linked.has(row.fullName.toLowerCase())) return row;
      // Some reviewed tools describe themselves only in the public README.
      const sentence = row.readmeExcerpt.match(/\b[\w-]+ is [^.!?\n]{15,156}[.!?]/)?.[0];
      return sentence ? { ...row, summary: sentence } : row;
    }),
    "github",
  );

  const featured = ranked.filter((r) => linked.has(r.key.toLowerCase()));
  const recent = ranked
    .filter((r) => r.stars >= 15 && r.date && r.date <= asOf && imaging.test(r.description))
    .sort((a, b) => b.date.localeCompare(a.date))
    .slice(0, 100);
  const selected = new Map<string, (typeof ranked)[number]>();
  const descriptions = new Set<string>();
  for (const repo of [...featured, ...recent, ...ranked]) {
    const key = repo.key.toLowerCase();
    if (selected.has(key)) continue;
    const normalized = repo.description.toLowerCase().replace(/[^a-z0-9]+/g, "");
    if (!linked.has(key) && (!repo.date || repo.date > asOf || !normalized || descriptions.has(normalized)))
      continue;
    descriptions.add(normalized);
    selected.set(key, repo);
    if (selected.size >= Math.max(320, featured.length)) break;
  }
  return ranked
    .filter((r) => selected.get(r.key.toLowerCase()) === r)
    .map(({ key, url, description, stars, forks, language, date, topics }) => ({
      key,
      url,
      description:
        description.length < 182
          ? description
          : description
              .slice(0, 175)
              .replace(/\s+\S*$/, "")
              .trimEnd() + "…",
      stars,
      forks,
      language,
      date,
      topics: topics.slice(0, 5),
    }));
}

// Keep the full archive and original publication unmodified. The small edition
// and on-demand files all come from the same verified input generation.
export async function writeFolioEdition(
  output: string,
  analysis: AnalysisSnapshot,
  papers: readonly Paper[],
  signals: readonly ResearchSignal[],
  publicationIndex?: PublicationIndex,
  samples?: ReadonlyMap<string, { figures?: number; sampled?: number; verified?: number }>,
  integrityReportSha256?: string,
) {
  const { sources, result, generatedAt } = analysis;
  assert.equal(papers.length, sources.papers.totalStored, "Folio paper archive does not match the analysis");
  assert.equal(
    signals.length,
    sources.signals.totalStored,
    "Folio signal archive does not match the analysis",
  );

  if (publicationIndex) {
    assert.ok(validPublicationIndex(publicationIndex), "Invalid publication index");
    assert.ok(publicationIndex.checked <= result.asOf, "Publication index is newer than this edition");
  }
  const byId = new Map(papers.map((p) => [p.id, p]));
  const works = folioPapers(papers, result.asOf);
  assert.equal(works.length, result.historyTotal, "Folio history differs from the analysis");
  const directions = folioDirections(result, works);
  for (const d of directions) {
    const count = works.filter((p) => p.date >= result.windowStart && p.directions.includes(d.id)).length;
    assert.equal(count, d.counts.paper, `Folio paper coverage differs for ${d.id}`);
  }

  const data = join(output, "data");
  await mkdir(join(data, "folio-abstracts"), { recursive: true });
  async function publish(path: string, value: unknown) {
    const body = JSON.stringify(value);
    await writeFile(join(data, path), body);
    return digest(body);
  }

  // Stable ID buckets avoid reassigning abstracts when new papers arrive.
  // Key by ID, not position, so an old list can never open a different work.
  const buckets = new Map<string, Record<string, string>>();
  const catalog = works.map(({ abstract, ...paper }) => {
    const bucket = createHash("sha256").update(paper.id).digest()[0] % 64;
    const abstractFile = `folio-abstracts/${bucket.toString(16).padStart(2, "0")}.json`;
    const shard = buckets.get(abstractFile) ?? Object.create(null);
    shard[paper.id] = abstract;
    buckets.set(abstractFile, shard);
    // Screen only the displayed version. No propagation to papers merged by relatedDoi.
    const pmid = byId.get(paper.id)?.pmid;
    const identity = publicationIdentity({ ...paper, pmid });
    const result = checkIntegrity({ ...paper, abstract, pmid }, analysis.result.asOf, publicationIndex);
    return {
      ...paper,
      abstractFile,
      integrity: catalogIntegrity(result),
      sample: samples?.get(paper.id),
      ...(!identity.originalDoi && !identity.originalPmid ? { noPublicationId: true } : {}),
    };
  });
  const abstracts: Record<string, string> = {};
  for (const [path, shard] of buckets) abstracts[path] = await publish(path, shard);

  const github = signals.reduce((n, row) => n + Number(row.kind === "github"), 0);
  const repos = selectFolioRepositories(signals, result.asOf, await reviewLinks());
  // Test the original headline first. Stripping a translated title can
  // otherwise leave only a ticker, a number, or a fragment such as "AI".
  const nonEnglishScript =
    /[\p{Script=Han}\p{Script=Hangul}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Cyrillic}\p{Script=Arabic}]/u;
  const news = folioSignals(
    signals.filter(
      (row) => row.kind === "news" && row.relevance?.level === "direct" && !nonEnglishScript.test(row.title),
    ),
    "news",
  ).filter((row) => row.title !== "Untitled article" && /[a-z]{3}/i.test(row.title));
  const hashes = {
    papers: await publish("folio-papers.json", catalog),
    repos: await publish("folio-github.json", repos),
    news: await publish("folio-news.json", news),
  };
  // Paper findings are already in the on-demand catalog. The advanced
  // workspace resolves the complete report by hash only when requested.
  const startupIndex =
    integrityReportSha256 && publicationIndex?.screening
      ? {
          ...publicationIndex,
          screening: {
            ...publicationIndex.screening,
            findings: Object.fromEntries(
              Object.entries(publicationIndex.screening.findings)
                .filter(([id, rows]) => id.startsWith("github:") && rows.some((r) => r.review))
                .slice(0, 20),
            ),
          },
        }
      : publicationIndex;
  const edition = JSON.stringify({
    asOf: result.asOf,
    generatedAt,
    windowStart: result.windowStart,
    integrityVersion: 1,
    publicationIndex: startupIndex,
    integrityReportSha256,
    totals: result.totals,
    compare: result.comparison,
    directions,
    papers: catalog.slice(0, 5),
    repos: repos.slice(0, 5),
    news: news.slice(0, 5),
    counts: { papers: catalog.length, repos: repos.length, news: news.length },
    archive: {
      papers: papers.length,
      signals: signals.length,
      github,
      news: signals.length - github,
      collectedAt: sources.papers.collectedAt,
      signalsGeneratedAt: sources.signals.generatedAt,
    },
    hashes,
    abstracts,
  });
  await writeFile(join(data, "folio-edition.json"), edition);
  await writeFile(join(output, "folio-edition.json"), edition);
  return digest(edition);
}
