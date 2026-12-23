import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { z } from "zod";
import { decide, emptyProof, fingerprint, ledgerSchema, type Exclusion } from "./integrity-policy";
import type { Paper } from "../lib/types";
import type { GitHubSignal } from "../lib/research-signals";
import { publicationIdentity } from "../lib/integrity";

const root = "data/integrity/";
const sha = (data: string | Buffer) => createHash("sha256").update(data).digest("hex");
const read = async (name: string) => JSON.parse(await readFile(root + name, "utf8"));
const https = z
  .string()
  .max(4096)
  .refine((s) => {
    try {
      const url = new URL(s);
      return url.protocol === "https:" && !url.username && !url.password;
    } catch {
      return false;
    }
  });
const description = z.string().min(1).max(2048);
const review = z
  .object({
    id: description,
    fingerprint: z.string().regex(/^[0-9a-f]{64}$/),
    reviewed: z.iso.date(),
    summary: description,
    evidence: description,
    reproduction: description,
    result: description,
    outcome: z.enum(["review", "removed", "retained"]),
    links: z.array(z.object({ label: description, url: https })).min(1),
    // Two independently checked findings, including a material result, are required to withhold a version.
    grounds: z
      .array(
        z.object({
          family: z.enum(["image", "repro", "reference"]),
          detail: description,
          url: https,
          points: z.literal(0),
        }),
      )
      .default([]),
  })
  .strict()
  .refine((r) =>
    r.outcome !== "removed"
      ? r.grounds.length === 0
      : r.grounds.length === 2 &&
        new Set(r.grounds.map((g) => g.url)).size === 2 &&
        r.grounds[0].detail !== r.grounds[1].detail &&
        r.grounds.every((g) => r.links.some((l) => l.url === g.url)),
  );
export const prioritySchema = z
  .array(review)
  .refine((rows) => new Set(rows.map((r) => r.id)).size === rows.length, "Repeated priority ID");
type Priority = z.infer<typeof review>;
export type PriorityNote = Omit<Priority, "grounds" | "fingerprint" | "id" | "outcome"> & {
  outcome: Priority["outcome"] | "changed";
};
type Evidence = ReturnType<typeof decide>;
type Proof = z.infer<typeof emptyProof>;
type Observations = Record<string, [string, string, string, number, number]>;

// Match Python's json.dumps defaults in integrity_code_checks.inventory,
// including escaped surrogate pairs and the spaces after field separators.
export function projectSignature(row: GitHubSignal) {
  const fields = [
    row.pushedAt ?? null,
    row.language ?? null,
    row.releaseUrl ?? null,
    (row.summary ?? "") + " " + (row.readmeExcerpt ?? ""),
  ];
  const serialized = fields.map((value) =>
    JSON.stringify(value).replace(
      /[\u007f-\uffff]/g,
      (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"),
    ),
  );
  return sha("[" + serialized.join(", ") + "]").slice(0, 16);
}

export function priorEmptyDecision(
  row: GitHubSignal,
  saved: Exclusion,
  obs: Observations[string] | undefined,
) {
  const proof = saved.emptyProof;
  if (
    !proof ||
    row.id !== saved.id ||
    !row.publishedAt ||
    Date.parse(row.publishedAt) !== Date.parse(proof.createdAt)
  )
    return "review";
  if (
    obs &&
    obs[1] === projectSignature(row) &&
    obs[0] >= saved.date &&
    ["nonempty", "release", "source", "docs", "indeterminate"].includes(obs[2])
  )
    return "restored";
  return row.releaseUrl || projectSignature(row) !== proof.sig ? "review" : "removed";
}

export function emptyExclusion(
  row: GitHubSignal,
  proof: Proof,
  observation: Observations[string] | undefined,
  day: string,
): Exclusion {
  const v = emptyProof.parse(proof);
  const stamp = v.stamp.slice(0, 10);
  assert.ok(
    row.id === "github:" + v.name &&
      row.fullName.toLowerCase() === v.name &&
      projectSignature(row) === v.sig &&
      row.publishedAt &&
      Date.parse(v.createdAt) === Date.parse(row.publishedAt) &&
      !row.releaseUrl,
    "Empty repository identity or release conflict",
  );
  assert.ok(
    observation &&
      observation[1] === v.sig &&
      ["empty", "no-commits"].includes(observation[2]) &&
      observation[0] <= stamp &&
      day >= stamp &&
      Date.parse(day) - Date.parse(stamp) <= 86400000,
    "Unconfirmed or stale empty history",
  );
  const redirected =
    v.name !== v.canonical ? " Both names resolve to the same repository after a rename." : "";
  return {
    id: row.id,
    title: row.title,
    kind: "github",
    date: stamp,
    reason: "empty-repository",
    emptyProof: v,
    fingerprint: fingerprint(row),
    doi: "",
    pmid: "",
    score: 0,
    evidence: [
      {
        family: "repro",
        points: 0,
        url: "https://github.com/" + v.canonical,
        detail:
          "GitHub confirmed an empty history at " +
          v.stamp +
          ". No default branch, zero branches, tags and releases. Catalog creation time matches " +
          v.createdAt +
          "." +
          redirected +
          " Removed for lack of project content.",
      },
    ],
  };
}

export async function adjudicate(
  papers: Paper[],
  projects: GitHubSignal[],
  evidence: Evidence,
  old: Exclusion[],
  day: string,
) {
  const priorities = prioritySchema.parse(await read("priority-reviews.json"));
  const followups = prioritySchema.parse(await read("followup-reviews.json"));
  assert.deepEqual(
    new Set(followups.map((r) => r.id)),
    new Set(priorities.filter((r) => r.outcome === "review").map((r) => r.id)),
    "Follow-up coverage mismatch",
  );
  const finals = prioritySchema.parse(await read("priority-final.json"));
  assert.deepEqual(
    new Set(finals.map((r) => r.id)),
    new Set(followups.filter((r) => r.outcome === "review").map((r) => r.id)),
    "Latest priority coverage mismatch",
  );
  const last = new Map(finals.map((r) => [r.id, r]));
  const later = new Map(followups.map((r) => [r.id, r]));
  const confirmed = z.record(z.string(), emptyProof).parse(await read("confirmed-empty.json"));
  const observations: Observations = (await read("codechecks.json")).repositories;
  const active = new Map<string, Paper | GitHubSignal>();
  for (const p of papers) active.set(p.id, p);
  for (const p of projects) active.set(p.id, p);
  const registry = new Map(evidence.ledger.map((v) => [v.id, v]));
  const previous = new Map(old.map((v) => [v.id, v]));
  const priority = new Map<string, PriorityNote>();
  const latest = new Map<string, PriorityNote>();
  const followup = new Map<string, PriorityNote>();
  function remove(record: Exclusion) {
    if (evidence.removed.some((r) => r.id === record.id)) return;
    evidence.removed.push(record);
    registry.set(record.id, record);
    evidence.reviews.delete(record.id);
    evidence.coverage.delete(record.id);
    if (evidence.deep.has(record.id)) evidence.outcomes.set(record.id, "removed");
  }
  for (const [id, v] of Object.entries(confirmed)) {
    const row = active.get(id);
    if (!row) {
      assert.ok(
        previous.get(id)?.reason === "empty-repository" && previous.get(id)?.emptyProof?.nodeId === v.nodeId,
        "Unmatched empty confirmation",
      );
      continue;
    }
    assert.ok("kind" in row && row.kind === "github", "Empty proof for non-project");
    remove(emptyExclusion(row, v, observations[v.name], day));
  }
  // A rediscovered empty source stays out until a live check sees new contents.
  for (const saved of old) {
    if (saved.reason !== "empty-repository" || !active.has(saved.id) || confirmed[saved.id]) continue;
    const row = active.get(saved.id)!;
    assert.ok("kind" in row && row.kind === "github");
    if (registry.has(saved.id)) continue;
    const decision = priorEmptyDecision(row, saved, observations[saved.id.slice(7)]);
    if (decision === "removed") remove(saved);
    if (decision === "review") {
      const previousReview = evidence.reviews.get(saved.id) ?? { score: 0, remove: false, evidence: [] };
      previousReview.evidence.push({
        family: "repro",
        points: 0,
        url: "https://github.com/" + row.fullName,
        detail:
          "This address or its contents changed since the previous empty repository check. Verify the current project.",
      });
      evidence.reviews.set(saved.id, { ...previousReview, identityChanged: true });
    }
  }
  for (const r of [...priorities, ...followups, ...finals]) {
    const target = last.get(r.id) === r ? latest : later.get(r.id) === r ? followup : priority;
    const subsequent =
      target === priority ? later.get(r.id) : target === followup ? last.get(r.id) : undefined;
    if (subsequent && r !== subsequent) {
      assert.ok(
        subsequent.fingerprint === r.fingerprint && subsequent.reviewed >= r.reviewed,
        "Mismatched follow-up version",
      );
      const { id, fingerprint: _, grounds: __, ...initial } = r;
      target.set(id, initial);
      continue;
    }
    const { id, fingerprint: expected, grounds, outcome, ...info } = r;
    assert.ok(r.reviewed <= day, "Priority evidence from the future");
    const row = active.get(id);
    const saved = registry.get(id);
    const reviewSha = sha(JSON.stringify(r));
    if (saved?.reviewSha)
      assert.ok(saved.reviewSha === reviewSha && saved.fingerprint === expected, "Review proof mismatch");
    assert.ok(row || saved, "Orphan priority review");
    const conflict =
      evidence.reviews.get(id)?.evidence.some((f) => f.family === "publication") ||
      evidence.outcomes.get(id) === "changed";
    const same = row ? fingerprint(row) === expected && !conflict : saved?.fingerprint === expected;
    if (row && same && !saved && outcome === "removed") {
      const github = "kind" in row && row.kind === "github";
      const { originalDoi, originalPmid } = publicationIdentity(row);
      remove({
        id,
        kind: github ? "github" : "paper",
        title: row.title.slice(0, 1024),
        reason: "high-risk",
        date: r.reviewed,
        fingerprint: expected,
        reviewSha,
        score: 0,
        doi: github ? "" : originalDoi || "",
        pmid: github ? "" : originalPmid || "",
        evidence: grounds,
      });
    }
    const status = registry.has(id) ? "removed" : same ? outcome : "changed";
    target.set(id, { ...info, outcome: status });
    if (evidence.deep.has(id)) evidence.outcomes.set(id, status);
  }
  for (const r of registry.values())
    if (r.reviewSha)
      assert.equal(
        (latest.get(r.id) ?? followup.get(r.id) ?? priority.get(r.id))?.outcome,
        "removed",
        "Unlinked manual exclusion",
      );
  evidence.ledger = ledgerSchema.parse([...registry.values()]);
  return { priority, followup, latest };
}

export async function repositoryPublication(
  records: { id: string; state: string }[],
  ledger: Exclusion[],
  active: Set<string>,
) {
  const manifest = await read("repository-pass.json");
  const outcomes = new Map(records.map((r) => [r.id, r.state]));
  const empty = ledger.filter((r) => r.reason === "empty-repository");
  const results: unknown[][] = [];
  const summary = {
    checked: 0,
    tree: 0,
    listed: 0,
    unavailable: 0,
    empty: empty.length,
    uniqueEmpty: new Set(empty.map((r) => r.emptyProof!.nodeId)).size,
    changed: 0,
    removed: 0,
    from: "",
    to: "",
  };
  let last = "";
  for (const [i, chunk] of manifest.shards.entries()) {
    assert.equal(chunk.path, String(i).padStart(2, "0") + ".json");
    const body = await readFile(root + "repository-pass/" + chunk.path);
    assert.equal(sha(body), chunk.sha256, "Unverified repository evidence");
    const rows = JSON.parse(body.toString("utf8"));
    assert.equal(rows.length, chunk.count);
    for (const [name, stamp, state, head, tree, files, code, redirect] of rows) {
      assert.ok(name > last && Number.isFinite(Date.parse(stamp)), "Duplicate or invalid repository");
      last = name;
      if (!summary.from || stamp < summary.from) summary.from = stamp;
      if (stamp > summary.to) summary.to = stamp;
      summary.checked++;
      if (head && tree) summary.tree++;
      if (tree && state !== "nonempty") summary.listed++;
      if (state === "unavailable") summary.unavailable++;
      if (redirect) summary.changed++;
      const id = "github:" + name;
      const decision = outcomes.get(id) ?? "retained";
      assert.equal(
        active.has(id),
        decision !== "removed",
        "Repository decision conflicts with current archive: " + name,
      );
      if (decision === "removed") summary.removed++;
      results.push([
        name,
        stamp,
        state,
        head,
        tree,
        tree && state !== "nonempty" ? files : null,
        tree && state !== "nonempty" ? code : null,
        redirect,
        decision === "context" ? "retained" : decision,
      ]);
    }
  }
  assert.equal(results.length, manifest.total);
  assert.equal(results.length, 101519);
  const body = Buffer.from(JSON.stringify(results) + "\n");
  assert.ok(body.length <= 32 * 1024 * 1024, "Directory exceeds web payload limit");
  return { body, summary: { ...summary, total: results.length, sha256: sha(body), bytes: body.length } };
}
