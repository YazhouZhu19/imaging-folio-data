import { auditFiles } from "./integrity-expanded";
import { publicationIdentity } from "../lib/integrity";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFile, rename, writeFile } from "node:fs/promises";

async function digest(name: string) {
  return createHash("sha256")
    .update(await readFile("data/" + name))
    .digest("hex");
}
export async function inputs() {
  return { papers: await digest("papers.json"), signals: await digest("research-signals.json") };
}
export function identityHash(rows: { id: string; doi?: string | null; pmid?: string | null }[]) {
  const ids = rows
    .filter((p) => !/^arxiv:/i.test(p.id))
    .map((p) => {
      const { originalDoi, originalPmid } = publicationIdentity(p);
      return [p.id, originalDoi, originalPmid];
    })
    .sort((a, b) => Buffer.compare(Buffer.from(a[0]), Buffer.from(b[0])));
  return createHash("sha256").update(JSON.stringify(ids)).digest("hex");
}

const reports = ["references", "images", "repro"] as const;
const sourceFiles = ["implementation-pass", "implementation-live", "followup-reviews"].map(
  (k) => "integrity/" + k + ".json",
);
const fieldFiles = ["repository-pass", "confirmed-empty", "priority-reviews"].map(
  (k) => "integrity/" + k + ".json",
);
const verificationFiles = ["integrity/verification-pass.json", "integrity/priority-final.json"];
const files = [
  ...verificationFiles,
  ...sourceFiles,
  ...fieldFiles,
  "publication-updates.json",
  "integrity-reviews.json",
  ...["pubmed", "ledger", "runs", ...reports, ...auditFiles].map((name) => "integrity/" + name + ".json"),
];
async function binding() {
  const hashes: Record<string, string> = {};
  for (const file of files) hashes[file] = await digest(file);
  try {
    hashes.localImages = await digest("integrity/local-images.json");
  } catch (e: any) {
    if (e.code !== "ENOENT") throw e;
  }
  try {
    hashes["integrity/deep-reviews.json"] = await digest("integrity/deep-reviews.json");
  } catch (e: any) {
    if (e.code !== "ENOENT") throw e;
  }
  return { source: await inputs(), hashes };
}
const file = "data/integrity/admission.json";
export async function requireAdmission(firstReview = false) {
  const saved = JSON.parse(await readFile(file, "utf8"));
  const current = await binding();
  const firstVerification =
    firstReview && verificationFiles.every((k) => !Object.hasOwn(saved.binding.hashes, k));
  if (firstVerification) for (const k of verificationFiles) delete current.hashes[k];
  const firstImplementation =
    firstReview && sourceFiles.every((k) => !Object.hasOwn(saved.binding.hashes, k));
  if (firstImplementation) for (const k of sourceFiles) delete current.hashes[k];
  const firstDirectory = firstReview && fieldFiles.every((k) => !Object.hasOwn(saved.binding.hashes, k));
  if (firstDirectory) for (const k of fieldFiles) delete current.hashes[k];
  if (
    firstReview &&
    !saved.binding.hashes["integrity/deep-reviews.json"] &&
    current.hashes["integrity/deep-reviews.json"]
  )
    delete current.hashes["integrity/deep-reviews.json"];
  // On the first expanded run, the old admission binds every original input.
  // The gate independently requires the new files to match those exact source hashes.
  const expanded = auditFiles.map((k) => "integrity/" + k + ".json");
  const firstExpansion = firstReview && expanded.every((k) => !Object.hasOwn(saved.binding.hashes, k));
  if (firstExpansion) for (const key of expanded) delete current.hashes[key];
  assert.deepEqual(
    saved.binding,
    current,
    "Archives or evidence changed since screening. Run the full admission gate.",
  );
  return { ...saved, firstExpansion, firstDirectory, firstImplementation, firstVerification } as {
    firstVerification: boolean;
    firstImplementation: boolean;
    firstDirectory: boolean;
    firstExpansion: boolean;
    checked: string;
    scanned: { paper: number; github: number };
    publicationIds: number;
  };
}
export async function saveAdmission(
  scanned: { paper: number; github: number },
  publicationIds: number,
  checked = new Date().toISOString().slice(0, 10),
) {
  await writeFile(
    file + ".tmp",
    JSON.stringify({ checked, scanned, publicationIds, binding: await binding() }) + "\n",
  );
  await rename(file + ".tmp", file);
}
export function requireComplete(
  scanned: { paper: number; github: number },
  hashes: Awaited<ReturnType<typeof inputs>>,
  raw: Record<(typeof reports)[number], any>,
) {
  for (const name of reports) {
    const audit = raw[name];
    assert.deepEqual(audit.sourceHashes, hashes, "Outdated " + name + " evidence");
    const s = name === "references" ? audit.summary.local : audit.summary;
    const actual = name === "images" ? [s.papers.total, s.projects.total] : [s.papers, s.projects];
    assert.deepEqual(actual, [scanned.paper, scanned.github], "Partial " + name + " scan");
  }
}
