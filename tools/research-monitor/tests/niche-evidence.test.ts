import assert from "node:assert/strict";
import test from "node:test";
import { analyzeResearch } from "../lib/integrated-analysis";
import type { GitHubSignal } from "../lib/research-signals";
import type { Paper } from "../lib/types";

const logic = "Limited annotations motivate our U-Net. We evaluate on brain MRI. Results achieve Dice 0.9.";
const data = "Dataset available at https://zenodo.org/records/123.";
const code = "Code at https://github.com/lab/brain.";
const repository: GitHubSignal = {
  id: "brain",
  kind: "github",
  fullName: "lab/brain",
  title: "MRI segmentation",
  summary: "Brain MRI",
  summaryKind: "repository-description",
  url: "https://github.com/lab/brain",
  publisher: "lab",
  publishedAt: "2022-01-01T00:00:00Z",
  pushedAt: "2026-03-01T00:00:00Z",
  observedAt: "2026-06-30T00:00:00Z",
  firstSeenAt: "2026-06-30T00:00:00Z",
  updatedAt: null,
  sourceId: "test",
  releasedAt: null,
  releaseUrl: null,
  topics: [],
  relatedUrls: [],
  stars: 0,
  forks: 0,
  openIssues: 0,
  archived: false,
  license: null,
  language: null,
  readmeExcerpt: "",
};
function paper(id: string, publishedAt: string, resources = ""): Paper {
  return {
    id,
    title: "Brain segmentation with limited annotations",
    abstract: `${logic} ${resources}`,
    publishedAt,
    doi: `10.1000/${id}`,
    url: `https://doi.org/10.1000/${id}`,
    authors: [],
    affiliations: [],
    source: "Europe PMC",
    sources: ["Europe PMC"],
    status: "published",
    updatedAt: null,
    firstSeenAt: "2026-06-30",
    venue: null,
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
  };
}

const background = Array.from({ length: 70 }, (_, i) => ({
  ...paper(`background-${i}`, "2026-01-01"),
  title: "Image reconstruction",
  abstract: "Image reconstruction.",
}));
function analyze(members: Paper[], repo = repository) {
  const result = analyzeResearch({
    papers: [...members, ...background],
    signals: [repo],
    asOf: "2026-06-30",
  });
  return result.niches.find((n) => n.id === "segmentation:labels:brain")!;
}
const cohort = (resource: string) =>
  ["2023-01-01", "2024-01-01", "2025-01-01"].map((day, i) => paper(String(i), day, resource));

test("niche timeline shows both endpoints and a distinct intervening year, independent of IDs", () => {
  const papers = [
    paper("a", "2026-01-01"),
    paper("b", "2026-01-02"),
    paper("c", "2026-01-03"),
    paper("d", "2024-07-01"),
    paper("z", "2022-01-01"),
  ];
  const result = analyze(papers);
  assert.deepEqual(
    result.evidence.map((e) => e.id),
    ["z", "d", "c"],
  );
  assert.deepEqual(analyze(papers.reverse()).evidence, result.evidence);
  assert.deepEqual(result.years, [2022, 2024, 2026]);
});

test("a different abstract problem cannot support the selected research question", () => {
  const papers = cohort(`${data} ${code}`).map((p) => ({
    ...p,
    originalAbstract: p.abstract.replace("Limited annotations", "Domain shift"),
  }));
  assert.equal(analyze(papers).logicPapers, 0);
  assert.equal(analyze(papers).ready, false);
});

test("a shared dataset and a mature repository need a common work, even for a repeated repo", () => {
  const papers = [
    paper("a", "2022-01-01", code),
    paper("b", "2023-01-01", data),
    paper("c", "2024-01-01", data),
  ];
  const disjoint = analyze(papers);
  assert.equal(disjoint.dataSpanDays, 365);
  assert.equal(disjoint.code.length, 1);
  assert.equal(disjoint.ready, false);
  assert.match(disjoint.gaps[0].en, /same|also explicitly/i);
  papers[2].abstract += ` ${code}`;
  assert.equal(analyze(papers).ready, true);
});

test("code-only deposits, future promises and request-only datasets do not prove open data", () => {
  for (const statement of [
    "Code available at https://zenodo.org/records/123.",
    "Code released at https://github.com/lab/brain and the dataset to be made publicly available once review is completed.",
    "Dataset available on request, code available at https://github.com/lab/brain.",
    "Dataset available upon reasonable request at https://zenodo.org/records/123.",
    "Data are available by request at https://zenodo.org/records/123.",
    "Data are available after institutional approval at https://zenodo.org/records/123.",
    "Data preprocessing code is available at https://github.com/lab/brain.",
    "Code and data preprocessing details are available at https://github.com/lab/brain.",
    "The source code and dataset splits are publicly available at https://github.com/lab/brain.",
    "The training data are private and source code is available at https://github.com/lab/brain.",
    "Data are restricted and code is hosted at https://zenodo.org/records/123.",
    "Data are available from the hospital and code is available at https://github.com/lab/brain.",
    "数据预处理代码已公开于https://github.com/lab/brain。",
    "Dataset available at https://example.com/a or https://example.com/b.",
  ]) {
    const result = analyze(cohort(statement));
    assert.equal(result.data.length, 0, statement);
    assert.equal(result.ready, false, statement);
  }
});

test("explicit joint and separate disclosures can identify a repository hosting both data and code", () => {
  const dataset = "The dataset is available at https://github.com/lab/brain.";
  for (const statement of [
    dataset + " " + code,
    code + " " + dataset,
    "The dataset and source code are publicly available at https://github.com/lab/brain.",
    "Our code and dataset are freely available at https://github.com/lab/brain.",
    "数据集与代码已公开于https://github.com/lab/brain。",
    "数据已公开于https://zenodo.org/records/123。代码已公开于https://github.com/lab/brain。",
    "数据已公开于https://zenodo.org/records/123；代码已公开于https://github.com/lab/brain。",
  ]) {
    const result = analyze(cohort(statement));
    assert.equal(result.ready, true, statement);
    assert.equal(result.dataSpanDays, 731);
    assert.equal(result.code.length, 1);
  }
  for (const statement of [
    "Code will be released at https://github.com/lab/brain.",
    "Code available at https://github.com/lab/other.",
  ]) {
    const result = analyze(cohort(dataset + " " + statement));
    assert.equal(result.ready, false, statement);
    assert.equal(result.code.length, 0);
  }
});

test("all statements contribute, including a later shared data link with an explicit code association", () => {
  const papers = cohort(`${data} ${code}`);
  for (const paper of papers)
    paper.abstract = `Dataset available at https://example.com/${paper.id}. ${paper.abstract}`;
  const result = analyze(papers);
  assert.equal(result.ready, true);
  assert.equal(result.dataSpanDays, 731);
  assert.deepEqual(
    result.data.filter((e) => e.excerpt.includes("zenodo.org")).map((e) => e.id),
    ["0", "2"],
  );
});

test("a data-only GitHub URL and invalid repository dates cannot establish code maintenance", () => {
  assert.equal(analyze(cohort("Dataset available at https://github.com/lab/brain.")).code.length, 0);
  for (const pushedAt of [null, "2026-02-30", "2027-03-01", "2024-03-01"])
    assert.equal(analyze(cohort(`${data} ${code}`), { ...repository, pushedAt }).ready, false);
  const exact = { ...repository, publishedAt: "2024-06-30T13:00:00Z", pushedAt: "2025-06-30T11:00:00Z" };
  assert.equal(analyze(cohort(`${data} ${code}`), exact).ready, true);
});
