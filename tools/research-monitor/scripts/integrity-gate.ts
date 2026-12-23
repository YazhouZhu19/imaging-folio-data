import { execFileSync } from "node:child_process";
import { adjudicate } from "./integrity-direct";
import { applySources, mergeImplementationFlags } from "./integrity-sources";
import assert from "node:assert/strict";
import { readFile, writeFile, rename } from "node:fs/promises";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { compactArchive } from "./compact-archive";
import { randomUUID } from "node:crypto";
import { caseList, decide, ledgerSchema, evidenceSchema } from "./integrity-policy";
import {
  identityHash,
  inputs,
  requireComplete,
  saveAdmission,
  requireAdmission,
} from "./integrity-admission";
import { publicationIdentity, type PublicationIndex } from "../lib/integrity";
import type { Paper } from "../lib/types";
import type { ResearchSignalsData } from "../lib/research-signals";
import { readSnapshotFile } from "./snapshot-files";
import { writePublicSnapshotV3 } from "./public-snapshot";
import { readSignalArchiveFile, writeSignalArchiveFile, compactSignalArchive } from "./signal-archive";
import { expandedAudits, requireExpanded } from "./integrity-expanded";
import { monitorDataSchema } from "../lib/public-data-schema";

const root = "data/integrity/";
const read = async (name: string) => JSON.parse(await readFile(name, "utf8"));
const optional = async (name: string) => {
  try {
    return await read(name);
  } catch (e: any) {
    if (e.code !== "ENOENT") throw e;
  }
};
export async function evaluate(
  papers: Paper[],
  signals: ResearchSignalsData,
  first = false,
  collect = false,
  firstVerification = false,
) {
  const publication: PublicationIndex = {
    ...(await read("data/publication-updates.json")),
    reviews: await read("data/integrity-reviews.json"),
  };
  const raw = {
    pubmed: await read(root + "pubmed.json"),
    references: await read(root + "references.json"),
    images: await read(root + "images.json"),
    repro: await read(root + "repro.json"),
    localImages: await optional(root + "local-images.json"),
  };
  const evidence = evidenceSchema.parse(raw);
  const ledger = ledgerSchema.parse(await read(root + "ledger.json"));
  const result = decide(
    papers,
    signals.records,
    publication,
    evidence,
    ledger,
    new Date().toISOString().slice(0, 10),
    caseList.parse((await optional(root + "deep-reviews.json")) ?? []),
  );
  const { priority, followup, latest } = await adjudicate(
    papers,
    signals.records.filter((r) => r.kind === "github"),
    result,
    ledger,
    new Date().toISOString().slice(0, 10),
  );
  const implementations = await applySources(
    papers,
    signals.records.filter((r) => r.kind === "github"),
    result,
    new Date().toISOString().slice(0, 10),
    first,
    collect,
    ledger,
    firstVerification,
  );
  const expanded = await expandedAudits(
    new Set([
      ...papers.map((p) => p.id),
      ...signals.records.filter((r) => r.kind === "github").map((r) => r.id),
    ]),
    new Set(result.ledger.map((r) => r.id)),
    new Date().toISOString().slice(0, 10),
  );
  mergeImplementationFlags(implementations, expanded.flags, result.ledger);
  for (const id of expanded.flags.keys()) {
    if (result.outcomes.get(id) === "retained") result.outcomes.set(id, "changed");
  }
  return { publication, raw, evidence, expanded, priority, followup, latest, implementations, ...result };
}

export async function verifiedGate(papers: Paper[], signals: ResearchSignalsData) {
  const admission = await requireAdmission();
  const gate = await evaluate(papers, signals);
  assert.equal(
    gate.removed.length,
    0,
    "Unsafe records remain in source archives. Run npm run integrity:apply before publishing.",
  );
  const { repro, images, references, pubmed } = gate.evidence;
  // Keep third-party records, fingerprints and the removal ledger out of the public edition.
  const active = new Set(papers.map((p) => p.id));
  const events = gate.publication.events.filter((e) =>
    papers.some(
      (p) =>
        !/^arxiv:/i.test(p.id) &&
        ((e.pmid && e.pmid === p.pmid) || (e.doi && e.doi === p.doi?.toLowerCase())),
    ),
  );
  // The catalog shows the strongest signal per family. Every finding remains in the report.
  const findings = Object.fromEntries(
    [...gate.reviews].map(([id, r]) => [
      id,
      [
        ...new Map([...r.evidence].sort((a, b) => a.points - b.points).map((f) => [f.family, f])).values(),
      ].map((f) => ({
        kind: f.family,
        detail: f.detail,
        url: f.url,
        review:
          !!r.identityChanged ||
          f.family === "publication" ||
          (gate.outcomes.get(id) !== "retained" && f.points > 0),
      })),
    ]),
  );
  for (const [id, outcome] of gate.outcomes) {
    if (outcome === "removed") continue;
    const record = gate.deep.get(id)!;
    // Preserve the original evidence in the report. Surface the dated assessment
    // on the existing catalog badge, including changes that require reopening.
    const first = findings[id]?.[0];
    const note =
      outcome === "changed"
        ? "The source or its screening evidence changed. Review the current version."
        : record.summary;
    const finding = {
      kind: first?.kind ?? "repro",
      detail: note,
      url: record.links[0].url,
      review: outcome !== "retained",
    };
    if (first && first.kind !== "publication") findings[id][0] = finding;
    else (findings[id] ??= []).push(finding);
  }
  for (const [id, items] of gate.expanded.flags) {
    for (const f of items) {
      const kind = f.family.startsWith("image-") ? "image" : "repro";
      const list = (findings[id] ??= []);
      if (!list.some((v) => v.kind === kind && v.detail === f.detail))
        list.push({ kind, detail: f.detail, url: f.url, review: true });
    }
  }
  for (const [id, r] of new Map([...gate.priority, ...gate.followup, ...gate.latest])) {
    if (r.outcome === "removed") continue;
    const detail = r.outcome === "changed" ? "The source has changed since the priority review." : r.summary;
    (findings[id] ??= []).push({
      kind: "repro",
      detail,
      url: r.links[0].url,
      review: r.outcome !== "retained",
    });
  }
  const screening = {
    checked: admission.checked,
    threshold: 80,
    pubmed: pubmed.checked,
    retracted: gate.ledger.filter((d) => d.reason === "retracted").length,
    withdrawn: gate.ledger.filter((d) => d.reason === "withdrawn-duplicate").length,
    riskPapers: gate.ledger.filter((d) => d.kind === "paper" && d.reason === "high-risk").length,
    riskProjects: gate.ledger.filter((d) => d.kind === "github" && d.reason === "high-risk").length,
    imagePapers: images.records.filter((r) => r.figures && active.has(r.id)).length,
    figures: images.records.reduce((sum, r) => sum + (active.has(r.id) ? r.figures : 0), 0),
    referencePapers: references.records.filter((r) => r.sampled && active.has(r.id)).length,
    references: references.records.reduce((sum, r) => sum + (active.has(r.id) ? r.sampled : 0), 0),
    projectReferences: references.records.reduce(
      (sum, r) => sum + (r.id.startsWith("github:") && gate.coverage.has(r.id) ? r.sampled : 0),
      0,
    ),
    metrics: repro.summary.fractionChecks + repro.summary.f1Checks + repro.summary.matrixChecks,
    artifacts: repro.summary.artifactChecks,
    independent: repro.summary.independentChecks,
    projects: repro.summary.projects,
    findings,
  };
  return {
    publication: { ...gate.publication, events, screening },
    excluded: gate.ledger.map((d) => d.id),
    coverage: gate.coverage,
    admission,
    gate,
  };
}

async function main() {
  const mode = process.argv[2] ?? "--preview";
  assert.ok(["--preview", "--apply", "--apply-reviewed"].includes(mode));
  const paperPath = "data/papers.json",
    signalPath = "data/research-signals.json";
  const data = await readSnapshotFile(paperPath);
  monitorDataSchema.parse(data);
  const signals = await readSignalArchiveFile(signalPath);
  const previous = mode === "--apply-reviewed" ? await requireAdmission(true) : undefined;
  if (mode === "--apply") {
    const saved = await optional(root + "admission.json");
    assert.ok(
      !saved || saved.binding.hashes["integrity/verification-pass.json"],
      "Apply the reviewed repository cohort before updating the archive.",
    );
  }
  // The upgrade can only apply to the last verified generation. The cohort
  // import checks all missing IDs, archive hashes, signatures and Git receipts.
  if (previous?.firstDirectory) {
    execFileSync("python3", ["scripts/integrity_directory.py", "install"], { stdio: "inherit" });
  }
  const gate = await evaluate(
    data.papers,
    signals,
    !!previous?.firstImplementation,
    mode === "--apply",
    !!previous?.firstVerification,
  );
  console.log(
    JSON.stringify(
      {
        mode,
        removed: gate.removed.filter((r) => !["empty-repository", "no-implementation"].includes(r.reason)),
        implementationRemoved: gate.removed.filter((r) => r.reason === "no-implementation").length,
        emptyRemoved: gate.removed.filter((r) => r.reason === "empty-repository").length,
        reviews: gate.reviews.size,
        tracked: gate.ledger.length,
      },
      null,
      2,
    ),
  );
  if (mode === "--preview") return;

  if (previous) {
    assert.ok(
      gate.deep.size > 0 && [...gate.deep.keys()].every((id) => gate.outcomes.has(id)),
      "Unmatched review entry",
    );
    assert.ok(
      gate.removed.every(
        (r) =>
          gate.deep.get(r.id)?.outcome === "removed" ||
          (previous.firstDirectory && (r.reason === "empty-repository" || !!r.reviewSha)) ||
          (previous.firstImplementation && (r.reason === "no-implementation" || !!r.reviewSha)) ||
          (previous.firstVerification &&
            ((r.reason === "no-implementation" && !!gate.implementations.get(r.id.slice(7))?.verification) ||
              (!!r.reviewSha && gate.latest.get(r.id)?.outcome === "removed"))),
      ),
      "New exclusions require a fresh screening",
    );
  }
  const scanned = {
    paper: data.papers.length,
    github: signals.records.filter((r) => r.kind === "github").length,
  };
  const publicationIds = data.papers.filter((p: Paper) => {
    const { originalDoi, originalPmid } = publicationIdentity(p);
    return originalDoi || originalPmid;
  }).length;
  if (!previous || previous.firstExpansion || previous.firstDirectory) {
    requireExpanded(gate.expanded.batches, scanned, await inputs(), new Date().toISOString().slice(0, 10));
  }
  if (!previous) {
    requireComplete(scanned, await inputs(), gate.raw);
    const snapshot = identityHash(data.papers);
    for (const notice of [gate.raw.pubmed, await read("data/publication-updates.json")]) {
      assert.equal(notice.identityHash, snapshot, "Missing publication checks on new identifiers");
      assert.ok(
        Date.now() - Date.parse(notice.checked) < 2 * 86400000,
        "Refresh publication status before admission",
      );
    }
  }
  const ids = new Set(gate.removed.map((d) => d.id));
  const papers = data.papers.filter((p: Paper) => !ids.has(p.id));
  const records = signals.records.filter((r) => !ids.has(r.id));
  assert.equal(data.papers.length - papers.length + signals.records.length - records.length, ids.size);
  assert.ok(papers.length && records.length, "Archive would be empty");
  assert.ok(
    gate.removed.filter((r) => !["empty-repository", "no-implementation"].includes(r.reason)).length <=
      Math.max(20, Math.floor((signals.records.length + data.papers.length) * 0.001)),
    "Unexpected volume of exclusions. Check the upstream evidence before publishing.",
  );
  // Empty histories have their own source- and identity-bound evidence. A
  // provider-wide failure must not be able to remove a catalog in bulk.
  const empty = gate.removed.filter((r) => r.reason === "empty-repository");
  const noSource = gate.removed.filter((r) => r.reason === "no-implementation");
  assert.ok(
    noSource.every((r) => !!r.sourceSha) &&
      noSource.length <= Math.max(20, Math.floor(scanned.github * 0.01)),
    "Unexpected missing implementation volume",
  );
  const frozen = previous?.firstDirectory ? (await read(root + "repository-pass.json")).confirmed : 0;
  assert.ok(
    empty.every((r) => !!r.emptyProof) &&
      empty.length <= Math.max(frozen, Math.floor(scanned.github * 0.05), 20),
    "Unexpected empty repository volume",
  );
  // Persist only the stable identifiers and reasons first. If interrupted, another run
  // replays the decisions before a build can succeed. Git retains the previous source.
  const pending = root + randomUUID() + ".tmp";
  await writeFile(pending, JSON.stringify(gate.ledger, null, 2) + "\n");
  await rename(pending, root + "ledger.json");
  if (data.papers.length !== papers.length) {
    const next = { ...data, papers, totalStored: papers.length };
    await writePublicSnapshotV3(paperPath, next, undefined, undefined, data.collectedAt);
    assert.deepEqual(await readSnapshotFile(paperPath), next);
    await compactArchive(paperPath);
    assert.deepEqual(await readSnapshotFile(paperPath), next);
  }
  if (records.length !== signals.records.length) {
    const sources = signals.sources.map((s) => {
      const delta = signals.records.filter((r) => ids.has(r.id) && r.sourceId === s.id).length;
      return delta ? { ...s, retained: Math.max(0, s.retained - delta) } : s;
    });
    const next = { ...signals, sources, records };
    await writeSignalArchiveFile(signalPath, next);
    assert.deepEqual(await readSignalArchiveFile(signalPath), next);
    await compactSignalArchive(signalPath);
  }
  await saveAdmission(
    previous?.scanned ?? scanned,
    previous?.publicationIds ?? publicationIds,
    previous?.checked,
  );
  console.log(`Active archive · ${papers.length} papers · ${records.length} signals`);
}
if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) await main();
