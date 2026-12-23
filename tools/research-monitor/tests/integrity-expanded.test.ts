import { strict as assert } from "node:assert";
import { test } from "node:test";
import { auditFiles, validateAudit, requireExpanded } from "../scripts/integrity-expanded";

const day = "2026-12-23";
const hashes = { papers: "1".repeat(64), signals: "2".repeat(64) };
const actual = { paper: 1, github: 2 };
const check = { id: "test", kind: "paper", label: "Test", checked: 1, units: 50, note: "" };
const sample = {
  checked: day,
  sourceHashes: hashes,
  summary: { papers: 1, projects: 2, checks: [check] },
  findings: [],
};
test("expanded admission verifies every source and the entire candidate inventory", () => {
  const receipt = validateAudit("visual", sample, day);
  const batches = { datachecks: receipt, visual: receipt, codechecks: receipt, supplements: receipt };
  requireExpanded(batches, actual, hashes, day);
  for (const key of auditFiles) {
    for (const mismatch of [
      { sourceHashes: { ...hashes, signals: hashes.papers } },
      { checked: "2026-12-20" },
      { summary: { ...receipt.summary, projects: 1 } },
    ]) {
      assert.throws(() =>
        requireExpanded({ ...batches, [key]: { ...receipt, ...mismatch } }, actual, hashes, day),
      );
    }
  }
});
test("coverage, evidence sources and dates fail closed", () => {
  const data = {
    ...sample,
    findings: [{ id: "paper1", rule: "annotation", detail: "Verify counts", url: "javascript:alert(1)" }],
  };
  assert.equal(validateAudit("datachecks", data, day).findings[0].url, "");
  assert.throws(() => validateAudit("visual", data, day), /Unexpected evidence/);
  assert.throws(() => validateAudit("visual", sample, "2026-12-22"), /Future/);
  assert.throws(
    () =>
      validateAudit(
        "datachecks",
        { ...data, summary: { ...sample.summary, checks: [{ ...check, checked: 2 }] } },
        day,
      ),
    /Coverage/,
  );
});
