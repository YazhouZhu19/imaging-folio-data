import { strict as assert } from "node:assert";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import {
  emptyExclusion,
  prioritySchema,
  projectSignature,
  priorEmptyDecision,
} from "../scripts/integrity-direct";
import { ledgerSchema, emptyProof } from "../scripts/integrity-policy";
import type { GitHubSignal } from "../lib/research-signals";

const day = "2026-12-23",
  created = "2026-11-02T12:00:00Z";
const proof = emptyProof.parse({
  name: "user/project",
  canonical: "user/renamed",
  nodeId: "R_example",
  createdAt: created,
  stamp: day + "T12:00:00Z",
  sig: "ba88ea4612e1031d",
  status: "empty",
  isEmpty: true,
  head: null,
  release: false,
  defaultBranch: null,
  branches: 0,
  tags: 0,
  releases: 0,
});
const sample = {
  fullName: proof.name,
  id: "github:" + proof.name,
  title: "Project",
  publishedAt: created,
  kind: "github",
} as GitHubSignal;
const check = (row = sample, v = proof, when = day) =>
  emptyExclusion(row, v, [day, proof.sig, "no-commits", 0, 0], when);

test("empty catalog decisions bind the creation time, canonical name, releases and every reference", () => {
  const item = check();
  assert.equal(item.reason, "empty-repository");
  assert.equal(item.evidence[0].url, "https://github.com/user/renamed");
  assert.equal(item.score, 0);
  assert.doesNotThrow(() => ledgerSchema.parse([item]));
  for (const field of [
    "branches",
    "tags",
    "releases",
    "release",
    "head",
    "defaultBranch",
    "isEmpty",
    "createdAt",
    "sig",
  ]) {
    assert.throws(() => check(sample, { ...proof, [field]: field === "isEmpty" ? false : 1 }));
  }
  assert.throws(() => check({ ...sample, publishedAt: "2025-11-02T12:00:00Z" }));
  assert.throws(() => check({ ...sample, summary: "new project" }));
  assert.throws(() => check({ ...sample, releaseUrl: "https://github.com/user/renamed/releases" }));
  assert.throws(() => check(sample, proof, "2026-12-25"));
  assert.throws(() => check(sample, proof, "2026-12-22"));
  assert.throws(() => emptyExclusion(sample, proof, [day, proof.sig, "unavailable", 0, 0], day));
  assert.throws(() => emptyExclusion(sample, proof, [day, proof.sig, "docs", 0, 0], day));
  assert.throws(() => ledgerSchema.parse([{ ...item, reason: "high-risk" }]));
  assert.throws(() => ledgerSchema.parse([{ ...item, id: "github:another/repo" }]));
});

test("older proofs cannot remove a different project at the same address", () => {
  const item = check();
  assert.equal(projectSignature({ ...sample, summary: "新", readmeExcerpt: "🧠" }), "43c43bff7f6276e9");
  const decide = (row: GitHubSignal, state: string, signature = proof.sig) =>
    priorEmptyDecision(row, item, [day, signature, state, 1, 2]);
  assert.equal(decide(sample, "unavailable"), "removed");
  assert.equal(decide(sample, "language"), "removed");
  assert.equal(decide(sample, "source"), "restored");
  assert.equal(decide(sample, "source", "stale"), "removed");
  assert.equal(decide({ ...sample, publishedAt: "2026-12-01T00:00:00Z" }, "unavailable"), "review");
  assert.equal(
    decide({ ...sample, releaseUrl: "https://github.com/user/project/releases/1" }, "empty"),
    "review",
  );
  assert.equal(decide({ ...sample, language: "Python" }, "unavailable"), "review");
});

test("priority register includes every requested case, with different sources for every withholding", () => {
  const list = prioritySchema.parse(JSON.parse(readFileSync("data/integrity/priority-reviews.json", "utf8")));
  assert.equal(list.length, 19);
  assert.equal(list.filter((r) => r.id.startsWith("github:")).length, 2);
  const hold = list.filter((r) => r.outcome === "removed");
  assert.equal(hold.length, 2);
  assert.ok(hold.some((r) => r.id === "doi:10.3390/diagnostics16182979"));
  assert.ok(hold.some((r) => r.id === "github:shreeyansh00/brain-tumor-segmentation"));
  assert.throws(() => prioritySchema.parse([...list, list[0]]));
  const r = hold[0];
  assert.throws(() => prioritySchema.parse([{ ...r, grounds: [] }]));
  assert.throws(() => prioritySchema.parse([{ ...r, grounds: [r.grounds[0], r.grounds[0]] }]));
  assert.throws(() =>
    prioritySchema.parse([{ ...r, links: [{ label: "Untrusted", url: "javascript:alert(1)" }] }]),
  );
});
