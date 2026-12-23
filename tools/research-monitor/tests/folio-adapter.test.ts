import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { ANALYSIS_SNAPSHOT_SCHEMA, type AnalysisSnapshot } from "../lib/analysis-snapshot";
import { selectFolioRepositories, writeFolioEdition } from "../scripts/folio-edition";
import { folioDirections, folioPapers, folioSignals } from "../lib/folio-adapter";
import { analyzeResearch } from "../lib/integrated-analysis";
import type { GitHubSignal, NewsSignal } from "../lib/research-signals";
import type { Paper } from "../lib/types";

const asOf = "2027-01-09";
function paper(id: string, patch: Partial<Paper> = {}): Paper {
  return {
    id,
    title: "Brain MRI",
    abstract: "Segmentation using U-Net with limited annotations.",
    authors: [{ name: "Renée Lee", affiliations: [] }],
    affiliations: [],
    doi: `10.1000/${id}`,
    source: "Europe PMC",
    sources: ["Europe PMC"],
    status: "published",
    publishedAt: "2026-12-15",
    updatedAt: null,
    firstSeenAt: "2026-12-16",
    venue: "Imaging",
    url: `https://doi.org/10.1000/${id}`,
    tasks: [],
    modalities: [],
    organs: [],
    methods: [],
    humanSignals: [],
    evidence: [],
    tracks: [],
    scope: "core",
    reviewStatus: "unreviewed",
    provenance: [],
    ...patch,
  };
}

test("Full history uses integrated analysis eligibility, work aliases and taxonomy", () => {
  const abstract = "An archived report. ".repeat(230);
  const papers = [
    paper("short", { doi: "10.1000/long" }),
    paper("long", { abstract, originalAbstract: "Brain MRI segmentation and image reconstruction." }),
    paper("old", { publishedAt: "2012-03-09" }),
    paper("early", { dateAnomaly: "future" }),
    paper("late", { publishedAt: "2027-01-10" }),
    paper("invalid", { publishedAt: "2026-02-29" }),
    paper("adjacent", { scope: "adjacent" }),
    paper("out", { scope: "out" }),
  ];
  const result = analyzeResearch({ papers, signals: [], asOf });
  const rows = folioPapers(papers, asOf);
  assert.equal(rows.length, result.historyTotal);
  assert.deepEqual(
    rows.map((p) => p.id),
    ["long", "old"],
  );
  assert.deepEqual(rows[0].paperIds, ["long", "short"]);
  assert.deepEqual(rows[0].directions, ["segmentation", "reconstruction"]);
  assert.deepEqual(rows[0].scenarios, ["brain"]);
  assert.deepEqual(rows[0].authors, ["Renée Lee"]);
  assert.equal(rows[0].abstract, abstract.trim());
  assert.equal(rows[0].journal, "Imaging");
  assert.equal(rows[0].source, "Europe PMC");
  for (const direction of result.directions) {
    assert.equal(
      rows.filter((p) => p.date >= result.windowStart && p.directions.includes(direction.id)).length,
      direction.counts.paper,
      direction.id,
    );
  }
});

test("Display normalization leaves input text and multilingual rule matching intact", () => {
  const original = paper("a", {
    title: "<i>MRI</i> &amp; CT 分割",
    abstract: "cm<sup>3</sup> Team: lab@example.org",
    url: "javascript:alert(1)",
  });
  const [view] = folioPapers([original], asOf);
  assert.equal(view.url, "");
  assert.equal(view.title, "MRI & CT");
  assert.equal(view.abstract, "cm3 Team:");
  assert.ok(view.directions.includes("segmentation"));
  assert.ok(original.title.includes("分割"));
});

test("Directions reuse snapshot metrics, valid evidence and twelve actual calendar months across years", () => {
  const papers = [
    paper("jan", { publishedAt: asOf }),
    paper("dec"),
    paper("feb", { publishedAt: "2026-02-01" }),
    paper("older", { publishedAt: "2026-01-22" }),
  ];
  const result = analyzeResearch({ papers, signals: [], asOf });
  const source = result.directions.find((row) => row.id === "segmentation")!;
  source.evidence.push({
    id: "invalid",
    kind: "paper",
    title: "Local link",
    url: "https://localhost/data",
    excerpt: "",
  });
  const summary = folioDirections(result);
  assert.ok(summary.every((row) => row.months.length === 0));
  const rows = folioDirections(result, folioPapers(papers, asOf));
  assert.deepEqual(
    rows.map((row) => row.id),
    result.directions.map((d) => d.id),
  );
  const d = rows.find((row) => row.id === "segmentation")!;
  assert.equal(d.name, "Segmentation");
  assert.equal(d.score, source.score);
  assert.deepEqual(d.comparison, source.comparison);
  assert.deepEqual(d.counts, source.counts);
  assert.equal(d.counts.paper, 4);
  assert.equal(d.monthKeys[0], "2026-02");
  assert.equal(d.monthKeys.at(-1), "2027-01");
  assert.deepEqual(d.months, [1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1]);
  assert.ok(d.evidence.length && d.evidence.every((e) => e.url.startsWith("https://doi.org/")));
  assert.ok(d.facets.problems.some((facet) => facet.name === "Limited annotations"));
  assert.ok(d.facets.methods.some((facet) => facet.evidence.length > 0));
});

const common = {
  title: "MRI segmentation",
  publisher: "Research lab",
  summary: "Imaging <b>tool</b>",
  publishedAt: "2026-03-30T00:00:00Z",
  firstSeenAt: "2026-04-01T00:00:00Z",
  observedAt: "2026-04-01T00:00:00Z",
  updatedAt: null,
  topics: ["mri", "pytorch"],
  discoveryGroups: ["featured", "mri", "brain-imaging"],
  sourceId: "source",
  relatedUrls: [],
};
const repo: GitHubSignal = {
  ...common,
  kind: "github",
  id: "repo",
  fullName: "lab/mri",
  url: "https://github.com/lab/mri",
  stars: 4,
  summaryKind: "repository-description",
  forks: 1,
  openIssues: 0,
  license: null,
  language: "Python",
  archived: true,
  pushedAt: "2026-04-01T00:00:00Z",
  releasedAt: null,
  releaseUrl: null,
  readmeExcerpt: "",
  relevance: { level: "candidate", reasons: ["Screening"] },
};
const news: NewsSignal = {
  ...common,
  kind: "news",
  id: "news",
  url: "https://news.example/study",
  summaryKind: "publisher-excerpt",
  newsType: "research",
  discoveryUrl: null,
  originalUrl: null,
};

test("Live signal projections retain full catalogs, source distinctions and only public HTTPS links", () => {
  const many = Array.from({ length: 351 }, (_, i) => ({
    ...repo,
    id: String(i),
    stars: i,
    fullName: `lab/${i}`,
    url: `https://github.com/lab/${i}`,
  }));
  const rows = folioSignals([...many, repo, news, { ...repo, url: "https://example.org/lab/mri" }], "github");
  assert.equal(rows.length, many.length + 1);
  assert.equal(rows[0].stars, 350);
  const view = rows.find((row) => row.id === repo.id)!;
  assert.equal(view.key, repo.fullName);
  assert.equal(view.date, "2026-04-01");
  assert.ok(view.archived);
  assert.equal(view.relevance, "candidate");
  assert.deepEqual(view.topics, ["MRI", "Brain imaging", "PyTorch"]);

  const stream = folioSignals(
    [
      repo,
      news,
      { ...news, url: "http://news.example/a" },
      { ...news, url: "https://name@news.example/a" },
      {
        ...news,
        id: "unknown",
        url: "https://news.example/b",
        publishedAt: null,
        summaryKind: "search-snippet",
      },
      { ...news, id: "same", url: "https://news.example/c", summary: news.title },
    ],
    "news",
  );
  assert.deepEqual(
    stream.map((row) => row.id),
    ["news", "same", "unknown"],
  );
  assert.deepEqual(
    stream.map((row) => row.description),
    ["Imaging tool", "", ""],
  );
  assert.equal(stream[0].date, "2026-03-30");
  assert.equal(stream[0].source, news.publisher);
  assert.equal(stream[2].date, "");
});

test("Folio publication hashes the exact catalog and abstract bytes for matching deployments", async (t) => {
  const target = await mkdtemp(join(tmpdir(), "folio-edition-"));
  t.after(() => rm(target, { recursive: true, force: true }));
  const papers = Array.from({ length: 8 }, (_, i) => paper(i === 0 ? "__proto__" : String(i)));
  papers[2].abstract = "The CT segmentation algorithm reported Dice of 107%.";
  papers[3].abstract = "";
  const relevance = { level: "direct" as const, reasons: ["medical-imaging"] };
  const repos = papers.map((p, i) => ({
    ...repo,
    id: `github:${i}`,
    fullName: `lab/${i}`,
    url: `https://github.com/lab/${i}`,
    stars: i + 10,
    summary: `MRI repository ${i}`,
    archived: i === 0,
    relevance,
  }));
  const stream = papers.map((p, i) => ({
    ...news,
    id: `news:${i}`,
    title: i === 0 ? "AI 医学图像分割" : `MRI news ${i}`,
    url: `https://news.example/${i}`,
    relevance,
  }));
  const signals = [...repos, ...stream, repo, news];
  const generatedAt = asOf + "T00:00:00Z";
  const manifestSha256 = "a".repeat(64);
  const analysis: AnalysisSnapshot = {
    schema: ANALYSIS_SNAPSHOT_SCHEMA,
    generatedAt,
    sources: {
      papers: { collectedAt: generatedAt, totalStored: papers.length, manifestSha256 },
      signals: { generatedAt, totalStored: signals.length, manifestSha256, states: [] },
    },
    result: analyzeResearch({ papers, signals, asOf }),
  };
  const sha = (body: Buffer) => createHash("sha256").update(body).digest("hex");
  const read = (name: string) => readFile(join(target, "data", name));
  const index = {
    checked: asOf,
    total: 1,
    events: [
      {
        record: "55",
        doi: "10.1000/1",
        pmid: "",
        noticeDoi: "10.1000/4",
        noticePmid: "",
        date: "2027-01-01",
        type: "retraction" as const,
      },
    ],
  };
  const hash = await writeFolioEdition(target, analysis, papers, signals, index);
  const raw = await read("folio-edition.json");
  assert.equal(sha(raw), hash);
  assert.deepEqual(raw, await readFile(join(target, "folio-edition.json")));
  const edition = JSON.parse(raw.toString());
  assert.equal(edition.integrityVersion, 1);
  assert.deepEqual(edition.publicationIndex, index);
  assert.equal(edition.archive.papers, papers.length);
  assert.equal(edition.archive.signals, signals.length);
  assert.equal(edition.archive.github, 9);
  assert.equal(edition.archive.news, 9);
  assert.deepEqual(edition.counts, { papers: 8, repos: 7, news: 7 });
  assert.deepEqual(edition.compare, analysis.result.comparison);
  assert.deepEqual(edition.totals, analysis.result.totals);
  assert.equal(edition.directions.length, analysis.result.directions.length);
  for (const [name, file] of Object.entries({
    papers: "folio-papers.json",
    repos: "folio-github.json",
    news: "folio-news.json",
  })) {
    const body = await read(file);
    assert.equal(sha(body), edition.hashes[name]);
    const rows = JSON.parse(body.toString());
    assert.equal(rows.length, edition.counts[name]);
    assert.deepEqual(edition[name], rows.slice(0, 5));
    if (name === "papers") {
      const flags = new Map<string, string>(
        rows.map((row: { id: string; integrity?: { state: string } }) => [row.id, row.integrity?.state]),
      );
      assert.equal(flags.get("1"), "retracted");
      assert.equal(flags.get("2"), "review");
      assert.equal(flags.get("3"), "unknown");
      assert.equal(flags.get("4"), undefined);
      for (const row of rows) {
        assert.equal("abstract" in row, false);
        assert.match(row.abstractFile, /^folio-abstracts\/[0-3][a-f0-9]\.json$/);
        const bucket = await read(row.abstractFile);
        assert.equal(sha(bucket), edition.abstracts[row.abstractFile]);
        assert.equal(
          JSON.parse(bucket.toString())[row.id],
          papers.find((source) => source.id === row.id)?.abstract,
        );
      }
    }
  }
  await assert.rejects(writeFolioEdition(target, analysis, papers.slice(1), signals), /paper archive/);
});

test("The 320-project selection reserves direct review links, recent imaging work and excludes duplicates", () => {
  const entry = (name: string, patch: Partial<GitHubSignal> = {}): GitHubSignal => ({
    ...repo,
    fullName: `lab/${name}`,
    id: name,
    url: `https://github.com/lab/${name}`,
    summary: `Study ${name}`,
    stars: 0,
    archived: false,
    relevance: { level: "direct", reasons: ["imaging"] },
    ...patch,
  });
  const popular = Array.from({ length: 350 }, (_, i) => entry(String(i), { stars: 100 + i }));
  const selected = selectFolioRepositories(
    [
      ...popular,
      entry("reviewed", {
        summary: "",
        readmeExcerpt: "MRI-Tools MRI-Tools is an open segmentation library. More...",
      }),
      entry("second", { summary: "" }),
      entry("recent", { summary: "A brain MRI toolbox", stars: 15 }),
      entry("duplicate", { summary: "Study 349!", stars: 410 }),
      entry("inactive", { archived: true, stars: 1_000 }),
      entry("candidate", { relevance: repo.relevance, stars: 1_000 }),
      entry("unlinked"),
    ],
    asOf,
    new Set(["lab/reviewed", "lab/second", "lab/inactive", "lab/candidate"]),
  );
  assert.equal(selected.length, 320);
  assert.equal(selected[0].key, "lab/349");
  const names = new Set(selected.map((row) => row.key));
  assert.equal(
    selected.find((row) => row.key === "lab/reviewed")?.description,
    "MRI-Tools is an open segmentation library.",
  );
  for (const key of ["lab/reviewed", "lab/second", "lab/recent"]) assert.ok(names.has(key), key);
  for (const key of ["lab/duplicate", "lab/inactive", "lab/candidate", "lab/unlinked"])
    assert.ok(!names.has(key), key);
  for (const key of ["archived", "id", "relevance"]) assert.ok(!(key in selected[0]));
});
