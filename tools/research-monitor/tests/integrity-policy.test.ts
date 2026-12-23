import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";
import type { PublicationEvent, PublicationIndex } from "../lib/integrity";
import { combine, decide, evidenceSchema, ledgerSchema, type Evidence } from "../scripts/integrity-policy";

const day = "2026-12-23";
const stale = "2026-09-23"; // 91 days before the audit
const future = "2026-12-24";
const paper = {
  id: "doi:10.1234/work",
  doi: "10.1234/work",
  pmid: "1234",
  title: "Cardiac image classification",
  abstract: "Accuracy was 90% (30/100).",
};
const project = {
  id: "github:group/demo",
  kind: "github" as const,
  title: "group/demo",
  summary: paper.abstract,
  readmeExcerpt: "Test release",
};
const source = "https://example.org/results";
const event: PublicationEvent = {
  record: "1",
  date: "2026-12-01",
  doi: paper.doi,
  pmid: paper.pmid,
  type: "retraction",
  noticeDoi: "10.1234/notice",
  noticePmid: "4321",
};
const restored: PublicationEvent = { ...event, record: "2", date: "2026-12-15", type: "reinstatement" };
const index = (...events: PublicationEvent[]): PublicationIndex => ({ checked: day, total: 100, events });
const nlm = { pmid: paper.pmid, doi: paper.doi, noticePmid: event.noticePmid };
function evidence(...events: (typeof nlm)[]): Evidence {
  return {
    pubmed: { checked: day, examined: 100, events },
    references: { records: [] },
    images: { records: [], matches: [] },
    repro: {
      summary: {
        fractionChecks: 0,
        f1Checks: 0,
        matrixChecks: 0,
        artifactChecks: 0,
        independentChecks: 0,
        projects: 1,
      },
      findings: [],
    },
  };
}
function pair(id: string, a: string, b: string) {
  return {
    left: { id, label: a, source },
    right: { id, label: b, source },
    method: "exact" as const,
    similarity: 1,
  };
}
function highRisk(id = paper.id, checked = day): Evidence {
  const data = evidence();
  data.repro.findings.push({
    id,
    kind: id === project.id ? "github" : "paper",
    rule: "repro_fraction",
    severity: "strong",
    evidence: "Accuracy 90% vs 30/100",
    source,
  });
  data.images = { records: [{ id, figures: 4, checked }], matches: [pair(id, "a", "b"), pair(id, "c", "d")] };
  return data;
}
function citation(n: number) {
  return {
    kind: "conflict",
    asserted: "publisher",
    title: "Claimed title " + n,
    doi: "10.1234/a" + n,
    alternativeDoi: "10.5678/b" + n,
    matchedTitle: "Different paper " + n,
    alternativeTitle: "Claimed title " + n,
    url: source,
    titleSimilarity: 0.04,
    authorMatch: false,
  };
}
function referenceRisk(): Evidence {
  const data = highRisk();
  data.images = { records: [], matches: [] };
  data.references.records.push({
    id: paper.id,
    doi: paper.doi,
    pmid: paper.pmid,
    checked: day,
    sampled: 4,
    verified: 1,
    mismatches: 0,
    conflicts: 2,
    unresolved: 1,
    evidence: [citation(1), citation(2)],
  });
  return data;
}
const check = (data: Evidence) => decide([paper], [], index(), evidenceSchema.parse(data), [], day);

test("Absence of evidence, notices, arXiv aliases and news do not trigger removals", () => {
  const notice = {
    ...paper,
    id: "notice",
    doi: event.noticeDoi,
    pmid: event.noticePmid,
    title: "Retraction Notice",
  };
  const preprint = { ...paper, id: "arxiv:2612.00123" };
  const normal = { id: "work", title: "Study without identifiers" };
  const news = { id: "news:1", title: "Story", kind: "news" as const };
  const result = decide([notice, preprint, normal], [news, project], index(event), evidence(nlm), [], day);
  assert.deepEqual(result.removed, []);
  assert.deepEqual(result.ledger, []);
  assert.equal(result.reviews.size, 0);
});

test("Corrections and concerns alone never remove the original", () => {
  for (const type of ["correction", "concern"] as const) {
    const result = decide([paper], [], index({ ...event, type }), evidence(), [], day);
    assert.equal(result.removed.length, 0);
  }
});

test("Confirmed retractions and duplicate withdrawals are distinct from risk scores", () => {
  for (const [publication, data] of [
    [index(event), evidence()],
    [index(), evidence(nlm)],
    [index(event), evidence(nlm)],
  ] as const) {
    const result = decide([paper], [project], publication, data, [], day);
    assert.deepEqual(
      result.removed.map((r) => [r.id, r.reason, r.score]),
      [[paper.id, "retracted", 0]],
    );
    assert.deepEqual(result.ledger, ledgerSchema.parse(result.removed));
  }
  const row = { ...paper, title: "WITHDRAWN AS DUPLICATE: Study" };
  assert.equal(decide([row], [], index(), evidence(nlm), [], day).removed[0].reason, "withdrawn-duplicate");
  assert.equal(decide([row], [], index(), evidence(), [], day).removed.length, 0);
});

test("A reimport with the same DOI but no PMID is covered by PubMed and the removal ledger", () => {
  const previous = decide([{ ...paper, id: "pmid:1234" }], [], index(), evidence(nlm), [], day).ledger;
  const next = { ...paper, pmid: null, doi: "https://doi.org/10.1234/WORK" };
  for (const [data, old] of [
    [evidence(nlm), []],
    [evidence(), previous],
  ] as const) {
    const result = decide([next], [], index(), data, [...old], day);
    assert.deepEqual(
      result.removed.map((r) => r.id),
      [next.id],
    );
    assert.equal(result.removed[0].reason, "retracted");
  }
});

test("A future conflict must not cancel a current retraction", () => {
  const next = { ...event, date: future, pmid: "888" };
  assert.equal(decide([paper], [], index(next), evidence(nlm), [], day).removed.length, 1);
  assert.equal(decide([paper], [], index(next), evidence(), [], day).removed.length, 0);
});

test("Reinstatement clears every matching paper alias even if only one returns to the archive", () => {
  const alias = { ...paper, id: "pmid:" + paper.pmid };
  const other = { ...paper, id: "doi:10.5678/unrelated", doi: "10.5678/unrelated", pmid: "8910" };
  const unrelated = { ...event, record: "3", doi: other.doi, pmid: other.pmid };
  const prior = decide([alias, paper, other], [], index(event, unrelated), evidence(), [], day).ledger;
  assert.equal(prior.length, 3);
  for (const row of [alias, paper]) {
    const result = decide([row], [], index(event, restored), evidence(), prior, day);
    assert.deepEqual(
      result.ledger.map((d) => d.id),
      [other.id],
    );
    assert.deepEqual(result.removed, []);
    assert.deepEqual(decide([alias, paper], [], index(), evidence(), result.ledger, day).removed, []);
  }
});

test("Ambiguous identifiers and simultaneous reinstatements preserve the paper", () => {
  for (const data of [
    evidence({ ...nlm, pmid: "999" }),
    evidence({ ...nlm, doi: "10.1111/other" }),
    evidence(nlm, { ...nlm, pmid: "999" }),
  ]) {
    const result = decide([paper], [], index(event), data, [], day);
    assert.equal(result.removed.length, 0);
    assert.ok(result.reviews.has(paper.id));
  }
  const prior = decide([paper], [], index(event), evidence(), [], day).ledger;
  for (const restoration of [restored, { ...restored, date: event.date }]) {
    const result = decide([paper], [], index(event, restoration), evidence(nlm), prior, day);
    assert.deepEqual(result.removed, []);
    assert.ok(result.reviews.has(paper.id));
    assert.ok(!result.ledger.some((d) => d.id === paper.id));
  }
  assert.deepEqual(decide([paper], [], index(event, restored), evidence(), prior, day).ledger, []);
});

test("Only independent strong evidence can reach the removal threshold", () => {
  const flag = { family: "repro" as const, points: 45, detail: "ratio", url: source };
  assert.equal(combine([flag, flag, flag]).score, 45);
  assert.equal(combine([flag, { ...flag, family: "image", points: 34 }]).remove, false);
  assert.equal(
    combine([flag, { ...flag, family: "image", points: 20 }, { ...flag, family: "reference", points: 20 }])
      .remove,
    false,
  );
  assert.equal(combine([flag, { ...flag, family: "image", points: 35 }]).remove, true);
});

test("Two disjoint figure pairs and a material arithmetic contradiction remove only the affected record", () => {
  for (const item of [paper, project]) {
    const data = highRisk(item.id);
    const result = decide([paper], [project], index(), evidenceSchema.parse(data), [], day);
    assert.deepEqual(
      result.removed.map((r) => [r.id, r.score, r.reason]),
      [[item.id, 80, "high-risk"]],
    );
    assert.equal(result.coverage.has(item.id), false);
    assert.match(result.removed[0].fingerprint ?? "", /^[a-f0-9]{64}$/);
    const replay = decide([paper], [project], index(), evidence(), result.ledger, day);
    assert.deepEqual(replay.removed, result.removed);
  }
});

test("Corrected manuscripts and new projects reusing a repository name are re-evaluated", () => {
  const previous = [
    ...check(highRisk()).ledger,
    ...decide([], [project], index(), highRisk(project.id), [], day).ledger,
  ];
  const revised = { ...paper, abstract: "Accuracy was 30% (30/100)." };
  const replacement = { ...project, summary: "A new image viewer." };
  const result = decide([revised], [replacement], index(), evidence(), previous, day);
  assert.deepEqual(result.removed, []);
  assert.deepEqual(result.ledger, []);
});

test("Repeated, connected, cropped or cross-paper images fail the independent-pairs condition", () => {
  const pairFor = (a: string, b: string) => pair(paper.id, a, b);
  const second = pairFor("c", "d");
  for (const more of [
    [pairFor("b", "a")],
    [pairFor("b", "c")],
    [second, pairFor("b", "c")],
    [{ ...second, method: "region" as const }],
    [{ ...second, method: "near" as const, similarity: 0.994 }],
    [{ ...second, right: { ...second.right, id: "another" } }],
  ]) {
    const data = highRisk();
    data.images.matches = [pairFor("a", "b"), ...more];
    const result = check(data);
    assert.equal(result.removed.length, 0);
    assert.ok(result.reviews.has(paper.id));
  }
});

test("Only distinct, publisher-asserted DOI conflicts with alternative records receive full weight", () => {
  const positive = check(referenceRisk());
  assert.equal(positive.removed[0].score, 90);
  for (const change of [
    { doi: citation(1).doi },
    { alternativeDoi: citation(1).alternativeDoi },
    { alternativeDoi: citation(2).doi },
    { alternativeTitle: "" },
    { asserted: "inferred" },
    { authorMatch: null },
    { titleSimilarity: null },
    { titleSimilarity: 0.35 },
  ]) {
    const data = referenceRisk();
    Object.assign(data.references.records[0].evidence[1], change);
    assert.equal(check(data).removed.length, 0);
  }
  const misattributed = referenceRisk();
  misattributed.references.records[0].pmid = "998";
  assert.equal(check(misattributed).coverage.has(paper.id), false);
  assert.equal(check(misattributed).removed.length, 0);
});

test("Project citations must be tied to the current README before adding risk", () => {
  const data = referenceRisk();
  data.repro = highRisk(project.id).repro;
  const row = {
    ...project,
    readmeExcerpt: "Claimed title 1, doi:10.1234/a1. Claimed title 2, doi:10.1234/a2.",
  };
  const record = data.references.records[0];
  Object.assign(record, { id: row.id, doi: "", pmid: "" });
  for (const entry of record.evidence) entry.asserted = "explicit";
  const audit = (item: typeof row) => decide([], [item], index(), evidenceSchema.parse(data), [], day);
  assert.equal(audit(row).removed.length, 0);
  record.readmeHash = createHash("sha256")
    .update(row.readmeExcerpt ?? "")
    .digest("hex");
  assert.equal(audit(row).removed[0].score, 90);
  const revised = audit({ ...row, readmeExcerpt: "Corrected bibliography." });
  assert.equal(revised.removed.length, 0);
  assert.equal(revised.coverage.has(row.id), false);
  record.conflicts = 0;
  record.mismatches = 2;
  for (const entry of record.evidence)
    Object.assign(entry, {
      kind: "arxiv-identifier",
      authorMatch: null,
      titleSimilarity: null,
      eprint: "2601.12345",
    });
  const ambiguous = audit(row);
  assert.equal(ambiguous.removed.length, 0);
  assert.match(
    ambiguous.reviews.get(row.id)!.evidence.find((e) => e.family === "reference")!.detail,
    /2601\.12345/,
  );
});

test("Stale figures and references lose strong weight, future evidence is rejected", () => {
  assert.equal(check(highRisk(paper.id, stale)).removed.length, 0);
  assert.equal(check(highRisk(paper.id, "2026-09-24")).removed.length, 1);
  assert.throws(() => check(highRisk(paper.id, future)));
  const data = referenceRisk();
  data.references.records[0].checked = stale;
  assert.equal(check(data).removed.length, 0);
  data.references.records[0].checked = future;
  assert.throws(() => check(data));
});

test("Aggregate metrics, warnings and positive checks cannot masquerade as arithmetic contradictions", () => {
  for (const change of [
    { rule: "repro_f1" },
    { rule: "repro_rerun_gap" },
    { severity: "review" },
    { severity: "info" },
    { kind: "github" },
  ]) {
    const data = highRisk();
    Object.assign(data.repro.findings[0], change);
    assert.equal(check(data).removed.length, 0);
  }
});

test("Two matching artifact metrics are visible together without increasing risk", () => {
  const data = evidence();
  for (const metric of ["specificity", "recall"])
    data.repro.findings.push({
      id: paper.id,
      kind: "paper",
      rule: "repro_artifact_match",
      severity: "info",
      evidence: metric,
      source,
    });
  const result = check(data);
  assert.equal(result.removed.length, 0);
  assert.equal(result.reviews.get(paper.id)?.score, 0);
  assert.deepEqual(
    result.reviews.get(paper.id)?.evidence.map((v) => v.detail),
    ["specificity", "recall"],
  );
});

test("Inconsistent evidence counts, impossible image scores and duplicate identifiers fail closed", () => {
  const data = referenceRisk();
  data.references.records[0].sampled = 3;
  assert.equal(evidenceSchema.safeParse(data).success, false);
  const badImage = highRisk();
  badImage.images.matches[0].similarity = 1.1;
  assert.equal(evidenceSchema.safeParse(badImage).success, false);
  assert.throws(() => check(evidence(nlm, nlm)));
  assert.throws(() => decide([paper, paper], [], index(), evidence(), [], day));
  const old = check(highRisk()).ledger;
  assert.throws(() => decide([], [], index(), evidence(), [...old, ...old], day));
  assert.throws(() => decide([], [], index(), evidence(), [{ ...old[0], date: future }], day));
  assert.throws(() =>
    decide([], [], index(), evidence(), [{ ...old[0], evidence: [old[0].evidence[0]] }], day),
  );
});

test("A repository cannot be removed by a malformed paper retraction in the ledger", () => {
  const prior = decide([paper], [], index(event), evidence(), [], day).ledger[0];
  for (const change of [
    { id: project.id, kind: "github" },
    { doi: "", pmid: "" },
    { score: 45 },
    { evidence: [{ ...prior.evidence[0], family: "image" }] },
  ])
    assert.equal(ledgerSchema.safeParse([{ ...prior, ...change }]).success, false);
  const risk = check(highRisk()).ledger[0];
  for (const change of [{ fingerprint: undefined }, { score: 79 }, { evidence: [risk.evidence[0]] }])
    assert.equal(ledgerSchema.safeParse([{ ...risk, ...change }]).success, false);
});

test("PMC derivatives cannot turn one figure into two independent duplication findings", () => {
  const data = highRisk();
  const asset = (a: string, b: string) => {
    const r = pair(paper.id, a, b);
    r.left.source = r.right.source = "https://pmc.ncbi.nlm.nih.gov/articles/PMC12345/";
    return r;
  };
  const check = () => decide([paper], [], index(), data, [], day);
  data.images.matches = [asset("f1.webp", "f1_lr.webp"), asset("f2_small.webp", "f2.webp")];
  assert.equal(check().removed.length, 0);
  assert.equal(check().reviews.get(paper.id)?.score, 45);
  data.images.matches = [asset("f1.webp", "f2.webp"), asset("f1_lr.webp", "f2_small.webp")];
  assert.equal(check().removed.length, 0);
  assert.equal(check().reviews.get(paper.id)?.score, 55);
  data.images.matches.push(asset("f3.webp", "f4.webp"));
  assert.equal(check().removed.length, 1);
  data.images.matches = [
    {
      ...asset("f1.webp", "f1.webp"),
      method: "region",
      leftBox: [0, 0, 0.5, 0.5],
      rightBox: [0.5, 0.5, 1, 1],
    },
  ];
  assert.ok(
    check()
      .reviews.get(paper.id)
      ?.evidence.some((f) => f.family === "image" && f.detail.includes("50%")),
  );
});

import { caseList, fingerprint, triggerDigest } from "../scripts/integrity-policy";

const revision = "e".repeat(40);
const sourceReview = {
  id: project.id,
  fingerprint: fingerprint(project),
  triggers: triggerDigest([]),
  revision,
  links: [{ label: "Snapshot", url: source + "/" + revision + "/tree" }],
  summary: "Double check",
  figures: "Train and test files",
  citations: "No bibliography",
  code: "Evaluation script",
  fullText: "README",
  reproduction: "Independent calculation",
  fullTextAvailable: false,
  assets: 2,
  referenceCount: 0,
  resolved: 0,
  calculations: 1,
  reviewed: day,
  outcome: "removed",
  grounds: [
    { family: "image", points: 35, detail: "Identical source files in different splits", url: source },
    { family: "repro", points: 45, detail: "Wrong denominator in evaluation", url: source },
  ],
};
test("a case requires independent evidence and a source revision", () => {
  for (const invalid of [
    { ...sourceReview, grounds: [sourceReview.grounds[0]] },
    { ...sourceReview, revision: undefined },
    { ...sourceReview, links: [{ label: "Snapshot", url: "javascript:void(0)" }] },
    { ...sourceReview, grounds: [sourceReview.grounds[1], sourceReview.grounds[1]] },
    { ...sourceReview, outcome: "retained" },
  ])
    assert.throws(() => caseList.parse([invalid]));
  assert.throws(() => caseList.parse([sourceReview, sourceReview]));
});
test("remove and replay only the reviewed revision, reopen a changed project", () => {
  const cases = caseList.parse([sourceReview]);
  const first = decide([], [project], index(), evidence(), [], day, cases);
  assert.equal(first.ledger[0].score, 80);
  assert.equal(first.outcomes.get(project.id), "removed");
  const next = decide(
    [],
    [{ ...project, pushedAt: "2026-12-23T00:00:00Z" }],
    index(),
    evidence(),
    first.ledger,
    day,
    cases,
  );
  assert.equal(next.removed.length, 0);
  assert.equal(next.outcomes.get(project.id), "changed");
  assert.equal(next.ledger.length, 0);
});
test("reviewed retention cannot mask later evidence or a retraction", () => {
  const cases = caseList.parse([
    { ...sourceReview, id: paper.id, fingerprint: fingerprint(paper), outcome: "retained", grounds: [] },
  ]);
  assert.equal(decide([paper], [], index(), evidence(), [], day, cases).outcomes.get(paper.id), "retained");
  const audit = evidence();
  audit.images.matches.push(pair(paper.id, "a", "b"));
  audit.images.records.push({ id: paper.id, checked: day, figures: 2 });
  assert.equal(decide([paper], [], index(), audit, [], day, cases).outcomes.get(paper.id), "changed");
  assert.equal(decide([paper], [], index(event), audit, [], day, cases).outcomes.get(paper.id), "removed");
});

test("withhold an adjudicated timeline conflict without converting one image issue into two scores", () => {
  const panelConflict = {
    firstLabel: "Day 3",
    secondLabel: "Week 1",
    finding: "Conflicting device status",
    source,
    matches: [1, 2, 3].map((n) => ({ left: "A" + n, right: "B" + n, correlation: 0.998, inliers: 350 })),
  };
  const special = {
    ...sourceReview,
    id: paper.id,
    fingerprint: fingerprint(paper),
    fullTextAvailable: true,
    panelConflict,
    grounds: [1, 2].map((n) => ({ family: "image", points: 0, detail: "View " + n, url: source + "/" + n })),
  };
  const cases = caseList.parse([special]);
  const result = decide([paper], [], index(), evidence(), [], day, cases);
  assert.equal(result.removed[0].reason, "high-risk");
  assert.equal(result.removed[0].score, 0);
  assert.equal(
    decide([{ ...paper, abstract: "Updated version" }], [], index(), evidence(), result.ledger, day, cases)
      .removed.length,
    0,
  );
  assert.throws(() => caseList.parse([{ ...special, panelConflict: undefined }]));
  assert.throws(() =>
    caseList.parse([
      { ...special, panelConflict: { ...panelConflict, secondLabel: panelConflict.firstLabel } },
    ]),
  );
  assert.throws(() =>
    caseList.parse([
      { ...special, panelConflict: { ...panelConflict, matches: panelConflict.matches.slice(0, 1) } },
    ]),
  );
});
