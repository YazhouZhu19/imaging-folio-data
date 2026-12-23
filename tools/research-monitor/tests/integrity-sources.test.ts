import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import type { GitHubSignal } from "../lib/research-signals";
import { projectSignature, prioritySchema } from "../scripts/integrity-direct";
import { ledgerSchema } from "../scripts/integrity-policy";
import {
  absence,
  implementationPublication,
  keepExclusion,
  sourceRecord,
} from "../scripts/integrity-sources";

const day = "2026-12-23",
  stamp = day + "T12:00:00Z",
  createdAt = "2026-02-01T12:00:00Z";
const name = "u/project",
  id = "github:" + name,
  head = "a".repeat(40),
  tree = "b".repeat(40),
  oid = "c".repeat(40);
const project = { id, kind: "github", fullName: name, title: "Test", publishedAt: createdAt } as GitHubSignal;
const receipt = sourceRecord.parse({
  name,
  canonical: name,
  head,
  tree,
  stamp,
  sig: projectSignature(project),
  path: "src/example.py",
  oid,
  complete: true,
  blobs: 1,
  read: 1,
  source: 1,
  meaningful: 0,
  state: "no-implementation",
  exampleHead: null,
  detail: "The only script is empty.",
  objects: [["src/example.py", oid, "1".repeat(64), 0, "stub"]],
  proof: {
    canonical: name,
    stamp,
    createdAt,
    nodeId: "Example",
    branches: 1,
    tags: 0,
    releases: 0,
    head,
    tree,
    public: true,
    exhaustive: true,
    scope: "automatic",
    links: [],
  },
});
test("absence requires full scans, unchanged identity, fresh independent release evidence and a matching witness", () => {
  const entry = absence(project, receipt, day);
  assert.equal(entry.reason, "no-implementation");
  assert.doesNotThrow(() => ledgerSchema.parse([entry]));
  for (const changes of [
    { complete: false },
    { meaningful: 1 },
    { read: 0 },
    { objects: [] },
    { proof: undefined },
    { head: "d".repeat(40) },
    { oid: head },
    { state: "implementation" },
    { objects: [["src/example.py", oid, "1".repeat(64), 1, "logic"]] },
  ]) {
    assert.equal(sourceRecord.safeParse({ ...receipt, ...changes }).success, false);
  }
  for (const changes of [
    { branches: 2 },
    { tags: 1 },
    { releases: 1 },
    { scope: "reviewed" },
    { public: false },
    { exhaustive: false },
  ]) {
    assert.equal(
      sourceRecord.safeParse({ ...receipt, proof: { ...receipt.proof, ...changes } }).success,
      false,
    );
  }
  assert.throws(() => absence(project, receipt, "2026-12-26"));
  assert.throws(() => absence({ ...project, summary: "new" }, receipt, day));
  assert.throws(() =>
    absence({ ...project, releaseUrl: "https://github.com/u/project/releases" }, receipt, day),
  );
  assert.throws(() => absence({ ...project, publishedAt: stamp }, receipt, day));
});
test("rediscovery cannot bypass a prior exclusion on the same version", () => {
  const entry = absence(project, receipt, day);
  const current = sourceRecord.parse({ ...receipt, proof: undefined, state: "inconclusive" });
  assert.ok(keepExclusion(project, entry, receipt, current));
  assert.ok(!keepExclusion(project, entry, receipt, { ...current, head: tree }));
  assert.ok(!keepExclusion(project, entry, receipt, { ...current, state: "implementation" }));
  assert.ok(!keepExclusion({ ...project, publishedAt: stamp }, entry, receipt, current));
});
test("public evidence is bound to catalog decisions and discloses no raw files", () => {
  const rows = new Map([[name, receipt]]);
  const { body, summary } = implementationPublication(rows, [{ id, state: "removed" }], new Set());
  assert.equal(JSON.parse(body.toString())[0].length, 16);
  assert.equal(summary.removed, 1);
  assert.equal(summary.files, 1);
  assert.ok(!body.includes("Example"));
  assert.throws(() => implementationPublication(rows, [], new Set()));
});
test("the follow-up covers the exact remaining priority cases", () => {
  const read = (f: string) =>
    prioritySchema.parse(JSON.parse(readFileSync("data/integrity/" + f + "-reviews.json", "utf8")));
  const prior = read("priority").filter((v) => v.outcome === "review"),
    later = read("followup");
  assert.equal(later.length, 17);
  assert.deepEqual(new Set(later.map((v) => v.id)), new Set(prior.map((v) => v.id)));
  assert.equal(later.filter((v) => v.outcome === "removed").length, 2);
});

test("verification evidence cannot mislabel a missing probe as execution", () => {
  const verification = { previous: "partial", large: true, run: "executed", links: [] };
  assert.throws(() => sourceRecord.parse({ ...receipt, verification }));
  const v = sourceRecord.parse({
    ...receipt,
    verification: { ...verification, large: false, run: "not-run" },
  });
  const map = new Map([[name, v]]);
  const { summary, body } = implementationPublication(map, [{ id, state: "removed" }], new Set());
  assert.equal(summary.verification?.total, 1);
  assert.equal(summary.verification?.executed, 0);
  assert.equal(summary.verification?.removed, 1);
  assert.equal(JSON.parse(body.toString())[0][16].previous, "partial");
});

test("third review covers every unresolved follow-up and preserves its fingerprint", () => {
  const load = (path: string) =>
    prioritySchema.parse(JSON.parse(readFileSync("data/integrity/" + path + ".json", "utf8")));
  const pending = load("followup-reviews").filter((r) => r.outcome === "review");
  const latest = load("priority-final");
  assert.equal(latest.length, 15);
  assert.deepEqual(
    new Map(latest.map((r) => [r.id, r.fingerprint])),
    new Map(pending.map((r) => [r.id, r.fingerprint])),
  );
  assert.ok(latest.filter((r) => r.outcome === "removed").every((r) => r.grounds.length === 2));
});
