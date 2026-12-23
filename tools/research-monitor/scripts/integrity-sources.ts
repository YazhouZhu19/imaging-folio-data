import { strict as assert } from "node:assert";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { z } from "zod";
import { inputs } from "./integrity-admission";
import { projectSignature } from "./integrity-direct";
import { fingerprint, ledgerSchema, type Exclusion, type decide } from "./integrity-policy";
import type { expandedAudits } from "./integrity-expanded";
import type { GitHubSignal } from "../lib/research-signals";
import type { Paper } from "../lib/types";

const base = "data/integrity/";
const hash = (b: Buffer | string) => createHash("sha256").update(b).digest("hex");
const file = async (path: string) => JSON.parse(await readFile(base + path, "utf8"));
const slug = z.string().regex(/^[a-z0-9][a-z0-9-]{0,38}\/(?!\.{1,2}$)[a-z0-9_.-]{1,100}$/);
const key = z.string().regex(/^([a-f0-9]{40}|[a-f0-9]{64})$/);
const sig = z.string().regex(/^[a-f0-9]{16}$/);
const stamp = z.iso.datetime({ offset: true });
const n = z.number().int().nonnegative();
const proof = z.object({
  nodeId: z.string().min(1),
  createdAt: stamp,
  stamp,
  head: key,
  tree: key,
  canonical: slug,
  branches: z.literal(1),
  tags: z.literal(0),
  releases: z.literal(0),
  public: z.literal(true),
  exhaustive: z.literal(true),
  scope: z.enum(["automatic", "reviewed"]),
  links: z.array(z.string().startsWith("https://github.com/")),
});
const note = z.object({
  name: slug,
  canonical: slug,
  stamp,
  head: key.nullable(),
  path: z.string().max(4096).nullable(),
  exampleHead: key.nullable(),
  state: z.enum([
    "implementation",
    "no-implementation",
    "partial",
    "materials",
    "unavailable",
    "inconclusive",
  ]),
  detail: z.string().min(1).max(1700),
});
const object = z.tuple([z.string(), key, z.string().regex(/^[a-f0-9]{64}$/), n, z.string()]);
const verification = z
  .object({
    previous: note.shape.state,
    large: z.boolean(),
    run: z.enum(["executed", "attempted", "syntax-only", "not-run"]),
    runtime: z
      .object({
        path: z.string().min(1),
        oid: key,
        revision: key,
        language: z.enum(["Python", "JavaScript", "Bash"]),
        sha256: z.string().regex(/^[a-f0-9]{64}$/),
      })
      .optional(),
    links: z.array(z.string().max(4096).startsWith("https://")),
  })
  .refine((v) => !!v.runtime === (v.run !== "not-run"));
export const sourceRecord = note
  .extend({
    tree: key.nullable(),
    sig,
    complete: z.boolean(),
    blobs: n,
    source: n,
    read: n,
    meaningful: n,
    oid: key.nullable(),
    objects: z.array(object),
    concern: z.boolean().optional(),
    proof: proof.optional(),
    verification: verification.optional(),
  })
  .refine(
    (r) =>
      r.read === r.objects.length &&
      r.meaningful <= r.read &&
      Boolean(r.proof) === (r.state === "no-implementation") &&
      (r.state !== "implementation" || r.meaningful > 0) &&
      (r.state !== "implementation" ||
        (!!r.path &&
          !!r.head &&
          !!r.tree &&
          r.objects.some(
            ([p, h, , , k]) => p === r.path && h === r.oid && (k === "logic" || !!r.exampleHead),
          ))) &&
      (!r.meaningful || !!r.oid) &&
      (!r.oid || r.objects.some(([p, h]) => p === r.path && h === r.oid)) &&
      (r.state !== "no-implementation" ||
        (r.complete &&
          !r.meaningful &&
          !!r.read &&
          r.proof!.canonical === r.canonical &&
          r.proof!.head === r.head &&
          r.proof!.tree === r.tree &&
          r.stamp === r.proof!.stamp &&
          r.objects.every((o) => !["logic", "unreadable", "missing", "snippet", "material"].includes(o[4])) &&
          (r.proof!.scope === "reviewed"
            ? r.proof!.links.length > 0
            : r.objects.every((o) => ["stub", "document", "promise"].includes(o[4])) &&
              r.objects.some((o) => ["stub", "promise"].includes(o[4]))))),
    "Inconsistent source evidence",
  );
type Receipt = z.infer<typeof sourceRecord>;
const reportUrl = (r: z.infer<typeof note>) =>
  "https://github.com/" +
  r.canonical +
  (r.head
    ? r.path
      ? "/blob/" + (r.exampleHead ?? r.head) + "/" + r.path.split("/").map(encodeURIComponent).join("/")
      : "/tree/" + r.head
    : "");
const fresh = (s: string, day: string) =>
  Date.parse(s.slice(0, 10)) <= Date.parse(day) && Date.parse(day) - Date.parse(s.slice(0, 10)) <= 86400000;
const receiptSha = (r: Receipt) => hash(JSON.stringify(r));
export function absence(row: GitHubSignal, r: Receipt, day: string): Exclusion {
  const v = sourceRecord.parse(r);
  const p = v.proof;
  assert.ok(
    p &&
      v.state === "no-implementation" &&
      row.id === "github:" + v.name &&
      row.fullName.toLowerCase() === v.name &&
      !row.releaseUrl &&
      row.publishedAt &&
      Date.parse(row.publishedAt) === Date.parse(p.createdAt) &&
      projectSignature(row) === v.sig &&
      fresh(p.stamp, day),
    "Wrong identity or expired source evidence",
  );
  return {
    id: row.id,
    title: row.title,
    kind: "github",
    score: 0,
    date: p.stamp.slice(0, 10),
    reason: "no-implementation",
    doi: "",
    pmid: "",
    fingerprint: fingerprint(row),
    sourceSha: receiptSha(v),
    evidence: [
      { family: "repro", points: 0, detail: v.detail, url: reportUrl(v) },
      {
        family: "repro",
        points: 0,
        detail:
          "Complete tree at " +
          p.head +
          ". Repository creation time matches. A separate GitHub check at " +
          p.stamp +
          " confirmed one branch, no tags and no releases. Excluded for missing implementation only.",
        url: "https://github.com/" + v.canonical + "/releases",
      },
    ],
  };
}

async function receipts(day: string, first: boolean, collect: boolean, firstVerification: boolean) {
  const manifest = await file("implementation-pass.json");
  const live = await file("implementation-live.json");
  const directory = await readFile(base + "repository-pass.json");
  assert.equal(manifest.prior, hash(directory), "Unmatched baseline");
  const original = new Map<string, unknown[]>();
  for (const [i, c] of JSON.parse(directory.toString()).shards.entries()) {
    assert.equal(c.path, String(i).padStart(2, "0") + ".json");
    const buf = await readFile(base + "repository-pass/" + c.path);
    assert.equal(hash(buf), c.sha256);
    for (const row of JSON.parse(buf.toString()))
      if (["docs", "unavailable", "indeterminate"].includes(row[2])) original.set(row[0], row);
  }
  assert.equal(manifest.total, 34506);
  assert.equal(original.size, manifest.total);
  if (first) assert.deepEqual(manifest.sourceHashes, await inputs(), "Wrong initial archive");
  const rows = new Map<string, Receipt>();
  const targets = new Map<string, boolean>();
  for (const [i, part] of manifest.shards.entries()) {
    assert.equal(part.path, String(i).padStart(2, "0") + ".json");
    const buf = await readFile(base + "implementation-pass/" + part.path);
    assert.equal(hash(buf), part.sha256, "Unverified source check part");
    const raw = JSON.parse(buf.toString());
    assert.equal(raw.length, part.count);
    for (const item of raw) {
      const v = sourceRecord.parse(item);
      const before = original.get(v.name);
      assert.ok(
        before &&
          !rows.has(v.name) &&
          before[3] === v.head &&
          before[4] === v.tree &&
          before[8] === v.sig &&
          (before[7] ?? v.name) === v.canonical,
        "Unexpected source revision for " + v.name,
      );
      if (before[2] === "unavailable")
        assert.ok(
          item.access?.graphQL === "NOT_FOUND" && item.access?.http === 404 && v.state === "unavailable",
        );
      assert.ok(
        v.stamp.slice(0, 10) <= day && (!first || fresh(v.stamp, day)),
        "Stale initial source evidence",
      );
      if (["inconclusive", "materials", "partial", "unavailable"].includes(v.state) || item.omitted > 0)
        targets.set(v.name, item.omitted > 0);
      rows.set(v.name, v);
    }
  }
  assert.equal(rows.size, manifest.total);
  const check = await file("verification-pass.json");
  assert.equal(check.prior, hash(await readFile(base + "implementation-pass.json")));
  assert.equal(check.total, 2752);
  assert.equal(targets.size, check.total);
  if (firstVerification)
    assert.deepEqual(check.sourceHashes, await inputs(), "Verification archive mismatch");
  for (const [i, part] of check.shards.entries()) {
    assert.equal(part.path, String(i).padStart(2, "0") + ".json");
    const buf = await readFile(base + "verification-pass/" + part.path);
    assert.equal(hash(buf), part.sha256, "Invalid verification digest");
    const raw = JSON.parse(buf.toString());
    assert.equal(raw.length, part.count);
    for (const item of raw) {
      const v = sourceRecord.parse(item),
        prior = rows.get(v.name),
        meta = v.verification;
      assert.ok(
        prior &&
          meta &&
          targets.has(v.name) &&
          prior.sig === v.sig &&
          prior.state === meta.previous &&
          targets.get(v.name) === meta.large &&
          prior.canonical === v.canonical &&
          prior.tree === v.tree &&
          prior.head === v.head &&
          Date.parse(v.stamp) >= Date.parse(prior.stamp) &&
          v.stamp.slice(0, 10) <= day &&
          (!firstVerification || fresh(v.stamp, day)),
        "Incorrect source receipt for " + v.name,
      );
      if (meta.large) {
        const a = item.inventory;
        assert.ok(
          a &&
            a.treeComplete === true &&
            a.dropped === 0 &&
            a.totalCandidates === a.previousCandidates + a.newCandidates &&
            /^[a-f0-9]{64}$/.test(a.candidateDigest),
        );
      }
      if (prior.state === "unavailable") {
        assert.ok(
          v.state === "unavailable" &&
            item.access?.http === 404 &&
            item.access.graphQL === "NOT_FOUND" &&
            item.access.name === v.name &&
            item.access.stamp === v.stamp,
        );
      } else {
        const ref = item.ref;
        assert.ok(
          ref?.public &&
            ref.name === v.name &&
            ref.canonical === v.canonical &&
            ((ref.head === v.head && ref.tree === v.tree) ||
              (item.updated?.head === ref.head &&
                item.updated?.tree === ref.tree &&
                item.updated?.state === "implementation" &&
                v.state === "implementation")),
        );
        if (v.proof)
          assert.ok(
            ref.nodeId === v.proof.nodeId &&
              ref.createdAt === v.proof.createdAt &&
              ref.branches === 1 &&
              ref.tags === 0 &&
              ref.releases === 0 &&
              Date.parse(ref.stamp) < Date.parse(v.proof.stamp) &&
              !meta.large &&
              !["executed", "attempted"].includes(meta.run),
            "Insufficient exclusion evidence",
          );
      }
      if (meta.runtime) {
        const rt = meta.runtime;
        assert.ok(
          v.objects.some(([path, oid, digest]) => path === rt.path && oid === rt.oid && digest === rt.sha256),
          "Unmatched runtime file",
        );
      }
      targets.delete(v.name);
      rows.set(v.name, v);
    }
  }
  assert.equal(targets.size, 0, "Missing verification records");
  assert.equal(live.version, 1);
  const linkEvidence = z.record(z.string(), z.array(note)).parse(live.papers);
  const changed = z.record(z.string(), sourceRecord).parse(live.projects);
  const held = z.record(z.string(), sourceRecord).parse(live.withheld ?? {});
  const proofs = new Map([...rows].filter(([, r]) => r.state === "no-implementation"));
  for (const [name, v] of Object.entries(held)) {
    assert.ok(v.name === name && v.state === "no-implementation" && changed[name]);
    proofs.set(name, v);
  }
  if (first || collect) {
    assert.deepEqual(live.sourceHashes, await inputs(), "Stale recursive input");
    assert.deepEqual(live.required, live.checked, "Missing recursive checks");
    const expected = process.env.MONITOR_SOURCE_PRIORITY;
    if (collect) {
      assert.ok(expected, "Missing incoming record list");
      const required = JSON.parse(await readFile(expected, "utf8"));
      assert.deepEqual([...required].sort(), [...live.checked].sort(), "Missing paper or project checks");
    }
    if (first)
      assert.equal(
        Object.keys(changed).length +
          Object.keys(held).length +
          Object.keys(linkEvidence).length +
          live.checked.length,
        0,
      );
    for (const id of live.checked) {
      if (id.startsWith("github:")) assert.ok(changed[id.slice(7)] && fresh(changed[id.slice(7)].stamp, day));
      else assert.ok(linkEvidence[id] && linkEvidence[id].every((v) => fresh(v.stamp, day)));
    }
  }
  for (const [name, r] of Object.entries(changed)) {
    assert.ok(r.name === name && r.stamp.slice(0, 10) <= day);
    rows.set(name, r);
    if (r.state === "no-implementation") proofs.set(name, r);
  }
  return { rows, linkEvidence, proofs };
}

export function keepExclusion(project: GitHubSignal, prior: Exclusion, proof: Receipt, current: Receipt) {
  return (
    prior.reason === "no-implementation" &&
    prior.id === project.id &&
    project.id === "github:" + proof.name &&
    current.name === proof.name &&
    !!proof.proof &&
    receiptSha(proof) === prior.sourceSha &&
    !project.releaseUrl &&
    !!project.publishedAt &&
    Date.parse(project.publishedAt) === Date.parse(proof.proof.createdAt) &&
    current.sig === proof.sig &&
    projectSignature(project) === current.sig &&
    (!current.head || current.head === proof.head) &&
    current.state !== "implementation"
  );
}

export async function applySources(
  papers: Paper[],
  projects: GitHubSignal[],
  result: ReturnType<typeof decide>,
  day: string,
  first = false,
  collect = false,
  old: Exclusion[] = [],
  firstVerification = false,
) {
  const { rows, linkEvidence, proofs } = await receipts(day, first, collect, firstVerification);
  const earlier = new Map(old.map((r) => [r.id, r]));
  const available = new Map(projects.map((r) => [r.id, r]));
  const ledger = new Map(result.ledger.map((r) => [r.id, r]));
  for (const [name, v] of rows) {
    const id = "github:" + name,
      project = available.get(id);
    const prior = ledger.get(id);
    assert.ok(project || prior, "Unmatched project " + id);
    if (!project || prior) continue;
    assert.equal(projectSignature(project), v.sig, "Stale project implementation record " + name);
    const saved = earlier.get(id),
      proof = proofs.get(name);
    const removal =
      v.state === "no-implementation"
        ? absence(project, v, day)
        : saved && proof && keepExclusion(project, saved, proof, v)
          ? saved
          : null;
    if (!removal) continue;
    result.removed.push(removal);
    ledger.set(id, removal);
    result.coverage.delete(id);
    result.reviews.delete(id);
    if (result.deep.has(id)) result.outcomes.set(id, "removed");
  }
  for (const item of ledger.values()) {
    if (item.reason !== "no-implementation") continue;
    const proof = proofs.get(item.id.slice(7));
    assert.ok(
      proof && proof.state === "no-implementation" && item.sourceSha === receiptSha(proof),
      "Missing implementation proof " + item.id,
    );
  }
  result.ledger = ledgerSchema.parse([...ledger.values()]);
  const activePapers = new Set(papers.map((p) => p.id));
  for (const [id, notes] of Object.entries(linkEvidence)) {
    if (!activePapers.has(id) || ledger.has(id) || !notes.length) continue;
    const entry = result.reviews.get(id) ?? { score: 0, remove: false, evidence: [] };
    for (const note of notes)
      entry.evidence.push({
        family: "repro",
        points: 0,
        url: reportUrl(note),
        detail:
          note.name +
          " · " +
          note.detail +
          " A repository observation does not establish the validity of a paper.",
      });
    result.reviews.set(id, {
      ...entry,
      identityChanged: !!entry.identityChanged || notes.some((v) => v.state !== "implementation"),
    });
  }
  return rows;
}
export function mergeImplementationFlags(
  rows: Map<string, Receipt>,
  flags: Awaited<ReturnType<typeof expandedAudits>>["flags"],
  ledger: Exclusion[],
) {
  const removed = new Set(ledger.map((v) => v.id));
  for (const [slug, v] of rows) {
    const id = "github:" + slug;
    if (removed.has(id)) continue;
    const items = (flags.get(id) ?? []).filter(
      (f) => !["code-unavailable", "code-placeholder"].includes(f.family),
    );
    if (v.concern || v.state !== "implementation" || (v.exampleHead && v.exampleHead !== v.head)) {
      const family = v.state === "unavailable" ? "code-unavailable" : "code-undisclosed";
      items.push({ family, points: 0, detail: v.detail, url: reportUrl(v) });
    }
    if (items.length) flags.set(id, items);
    else flags.delete(id);
  }
}

export function implementationPublication(
  rows: Map<string, Receipt>,
  records: { id: string; state: string }[],
  active: Set<string>,
) {
  const states = new Map(records.map((r) => [r.id, r.state]));
  const stats = {
    original: 34506,
    total: rows.size,
    checked: 0,
    complete: 0,
    files: 0,
    verified: 0,
    unavailable: 0,
    review: 0,
    removed: 0,
    from: "",
    to: "",
  };
  const verified = {
    total: 0,
    large: 0,
    executed: 0,
    attempted: 0,
    "syntax-only": 0,
    "not-run": 0,
    removed: 0,
  };
  const output = [...rows.keys()].sort().map((name) => {
    const v = rows.get(name)!;
    const id = "github:" + name,
      status = states.get(id);
    const decision = status === "removed" || status === "review" ? status : "retained";
    assert.equal(active.has(id), decision !== "removed", "Conflicting source decision for " + name);
    stats.checked++;
    if (v.complete) stats.complete++;
    if (v.state === "unavailable") stats.unavailable++;
    if (v.state === "implementation") stats.verified++;
    if (decision === "review") stats.review++;
    if (decision === "removed") stats.removed++;
    if (v.verification) {
      verified.total++;
      verified[v.verification.run]++;
      if (v.verification.large) verified.large++;
      if (decision === "removed") verified.removed++;
    }
    stats.files += v.read;
    if (!stats.from || Date.parse(v.stamp) < Date.parse(stats.from)) stats.from = v.stamp;
    if (!stats.to || Date.parse(v.stamp) > Date.parse(stats.to)) stats.to = v.stamp;
    return [
      name,
      v.stamp,
      v.state,
      v.head,
      v.tree,
      v.complete,
      v.blobs,
      v.source,
      v.read,
      v.meaningful,
      v.path,
      v.oid,
      v.detail,
      v.canonical === name ? null : v.canonical,
      decision,
      v.exampleHead,
      ...(v.verification ? [v.verification] : []),
    ];
  });
  const body = Buffer.from(JSON.stringify(output) + "\n");
  assert.ok(body.length <= 32 * 1024 * 1024, "Source checks exceed the online file budget");
  return {
    body,
    summary: {
      ...stats,
      ...(verified.total ? { verification: verified } : {}),
      sha256: hash(body),
      bytes: body.length,
    },
  };
}
