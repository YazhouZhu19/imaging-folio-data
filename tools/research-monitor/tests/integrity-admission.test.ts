import test from "node:test";
import assert from "node:assert/strict";
import { requireComplete, identityHash } from "../scripts/integrity-admission";
import { integrityCoverage } from "../scripts/integrity-report";

test("block skipped or stale whole-corpus checks, including equal-count replacements", () => {
  const counts = { paper: 42, github: 3 };
  const sourceHashes = { papers: "p", signals: "s" };
  const summary = { papers: 42, projects: 3 };
  const reports = {
    references: { sourceHashes, summary: { local: summary } },
    images: { sourceHashes, summary: { papers: { total: 42 }, projects: { total: 3 } } },
    repro: { sourceHashes, summary },
  };
  requireComplete(counts, sourceHashes, reports);
  for (const key of Object.keys(reports) as (keyof typeof reports)[]) {
    assert.throws(
      () =>
        requireComplete(counts, sourceHashes, {
          ...reports,
          [key]: { ...reports[key], sourceHashes: { papers: "p", signals: "changed" } },
        }),
      /Outdated/,
    );
  }
  assert.throws(() => requireComplete({ ...counts, github: 4 }, sourceHashes, reports), /Partial/);
});
test("the publication cache is valid for one set of original identifiers", () => {
  const a = { id: "doi:a", doi: "10.2222/title" },
    b = { id: "pmid:b", pmid: "999" };
  const hash = identityHash([a, b]);
  assert.equal(identityHash([b, a, { id: "arxiv:c", doi: "10.1234/journal" }]), hash);
  assert.notEqual(identityHash([a, { ...b, pmid: "1000" }]), hash);
});
test("coverage partitions unavailable, failed and pending checks without counting them as passed", () => {
  const row = {
    kind: "github" as const,
    id: "image",
    labelZh: "图版",
    labelEn: "Image",
    total: 100,
    checked: 4,
    pending: 5,
    failed: 6,
  };
  assert.equal(integrityCoverage(row).missing, 85);
  assert.throws(() => integrityCoverage({ ...row, pending: 99 }));
});
