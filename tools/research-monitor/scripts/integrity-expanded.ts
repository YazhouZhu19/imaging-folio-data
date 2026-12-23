import { strict as assert } from "node:assert";
import { readFile } from "node:fs/promises";
import { z } from "zod";

export const auditFiles = ["datachecks", "supplements", "visual", "codechecks"] as const;
const rules = {
  datachecks: ["annotation", "data-generation"],
  supplements: ["annotation", "data-generation"],
  visual: ["image-reuse", "image-result", "image-manipulation"],
  codechecks: ["code-missing", "code-empty", "code-placeholder", "code-unavailable", "code-undisclosed"],
};
const total = z.number().int().nonnegative();
const hex = z.string().regex(/^[0-9a-f]{64}$/);
const auditSchema = z.object({
  checked: z.iso.date(),
  sourceHashes: z.object({ papers: hex, signals: hex }),
  summary: z.object({
    papers: total,
    projects: total,
    checks: z
      .array(
        z.object({
          kind: z.enum(["paper", "github"]),
          id: z.string().min(1),
          label: z.string().min(1),
          checked: total,
          units: total,
          note: z.string(),
        }),
      )
      .min(1),
  }),
  findings: z.array(
    z.object({
      id: z.string().min(1),
      rule: z.string(),
      detail: z.string().min(1).max(4096),
      url: z.string().max(4096),
    }),
  ),
});
type Audit = z.infer<typeof auditSchema>;
type Batch = Record<(typeof auditFiles)[number], Audit>;
type Hashes = Audit["sourceHashes"];
export function validateAudit(name: keyof Batch, raw: unknown, asOf: string) {
  const batch = auditSchema.parse(raw);
  assert.ok(batch.checked <= asOf, "Future evidence " + name);
  for (const item of batch.findings) {
    assert.ok(rules[name].includes(item.rule), "Unexpected evidence rule " + item.rule);
    if (!/^https:\/\/[^\s/@]+\//i.test(item.url)) item.url = "";
  }
  for (const c of batch.summary.checks)
    assert.ok(
      c.checked <= (c.kind === "paper" ? batch.summary.papers : batch.summary.projects),
      "Coverage exceeds archive size",
    );
  return batch;
}
export function requireExpanded(
  batches: Batch,
  actual: { paper: number; github: number },
  hashes: Hashes,
  day: string,
) {
  for (const key of auditFiles) {
    const batch = batches[key];
    assert.deepEqual(batch.sourceHashes, hashes, "Stale source binding for " + key);
    assert.equal(batch.summary.papers, actual.paper, "Incomplete paper checks in " + key);
    assert.equal(batch.summary.projects, actual.github, "Incomplete project checks in " + key);
    assert.ok(
      Math.abs(Date.parse(day) - Date.parse(batch.checked)) <= 86400000,
      "Refresh " + key + " before admission",
    );
  }
}

export type ExtraFinding = { family: string; detail: string; url: string; points: number };
export async function expandedAudits(ids: Set<string>, removed: Set<string>, day: string) {
  const batches = {} as Batch;
  const flags = new Map<string, ExtraFinding[]>();
  const profiles: Record<string, string[]> = Object.create(null);
  const coverage: Audit["summary"]["checks"] = [];
  const ages = new Set<string>();
  for (const key of auditFiles) {
    const raw = JSON.parse(await readFile("data/integrity/" + key + ".json", "utf8"));
    const batch = validateAudit(key, raw, day);
    batches[key] = batch;
    ages.add(batch.checked);
    coverage.push(...batch.summary.checks);
    if (key === "datachecks") {
      for (const [id, info] of Object.entries(raw.observations ?? {}) as [string, { signals: string[] }][]) {
        if (!ids.has(id)) continue;
        const tags = info.signals.filter((t) =>
          [
            "human-labeling-mentioned",
            "machine-labeling-mentioned",
            "mixed-labeling-mentioned",
            "reader-agreement-mentioned",
            "randomized-design",
            "synthetic-or-simulated",
            "random-labels-mentioned",
          ].includes(t),
        );
        if (tags.length) profiles[id] = tags;
      }
    }
    for (const f of batch.findings) {
      if (removed.has(f.id)) continue;
      assert.ok(ids.has(f.id), "Unknown record in " + key);
      const list = flags.get(f.id) ?? [];
      if (!list.some((v) => v.family === f.rule && v.detail === f.detail && v.url === f.url)) {
        // These findings can reopen a case. None contributes points or causes a deletion.
        list.push({ family: f.rule, detail: f.detail, url: f.url, points: 0 });
        flags.set(f.id, list);
      }
    }
  }
  return { batches, flags, profiles, coverage, checked: [...ages].sort()[0] };
}
