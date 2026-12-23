import { repositoryPublication } from "./integrity-direct";
import { implementationPublication } from "./integrity-sources";
import { createAnalysisManifest, createAnalysisSnapshot } from "./analysis-snapshot";
import { encodeAnalysisTransport } from "../lib/analysis-transport";
import { createAnalysisManifestV2 } from "./analysis-transport";
import { createIntegrityReport } from "./integrity-report";
import { verifiedGate } from "./integrity-gate";
import { writeFolioEdition } from "./folio-edition";
import { writeAtlas } from "./atlas-build";
import { createPaperOverview } from "./paper-overview";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { cp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { readSnapshotFile } from "./snapshot-files";
import { monitorDataSchema } from "../lib/public-data-schema";
import { writePublicSnapshotV3 } from "./public-snapshot";
import { readSignalArchiveFile } from "./signal-archive";
import { writeSignalsSnapshot, readSignalsSnapshot } from "./signals-snapshot";
import { checkPublicationSize, prunePublishedShards, PUBLICATION_MAX_BYTES } from "./publication-retention";

// Clean only build output. The preceding generation lives outside dist and
// must remain available for shard retention and dictionary stability.
await rm("dist", { recursive: true, force: true });
await mkdir("dist/data", { recursive: true });
await cp("public/folio", "dist/folio", { recursive: true });
const previous = process.env.MONITOR_PREVIOUS_DATA_DIR ?? "../../published/data";
const data = await readSnapshotFile("data/papers.json");
monitorDataSchema.parse(data);
const signals = await readSignalArchiveFile("data/research-signals.json");
const gate = await verifiedGate(data.papers, signals);
const compact = await writePublicSnapshotV3(
  "dist/data/public-papers-v3.json",
  data,
  join(previous, "public-papers-v3.json"),
);
assert.deepEqual(await readSnapshotFile("dist/data/public-papers-v3.json"), data);
await writeFile("dist/data/paper-overview.json", JSON.stringify(createPaperOverview(data)));
await writeSignalsSnapshot(
  "dist/data/signals-v2/manifest.json",
  signals,
  join(previous, "signals-v2/manifest.json"),
);
assert.deepEqual(await readSignalsSnapshot("dist/data/signals-v2/manifest.json"), {
  ...signals,
  records: [...signals.records].sort((a, b) => a.id.localeCompare(b.id)),
});
const report = createIntegrityReport(gate, data.papers, signals, data.collectedAt);
const directory = await repositoryPublication(
  report.records,
  gate.gate.ledger,
  new Set(signals.records.map((r) => r.id)),
);
await writeFile("dist/data/repository-audit.json", directory.body);
const implementations = implementationPublication(
  gate.gate.implementations,
  report.records,
  new Set(signals.records.map((r) => r.id)),
);
await writeFile("dist/data/implementation-audit.json", implementations.body);
const integrityBody =
  JSON.stringify({
    ...report,
    repositoryAudit: directory.summary,
    implementationAudit: implementations.summary,
  }) + "\n";
assert.ok(Buffer.byteLength(integrityBody) <= 32 * 1024 * 1024, "Integrity report exceeds web limit");
await writeFile("dist/data/integrity-report.json", integrityBody);
const hash = async (path: string) =>
  createHash("sha256")
    .update(await readFile(path))
    .digest("hex");
const compactPapersSha256 = await hash("dist/data/public-papers-v3.json");
const signalsManifestSha256 = await hash("dist/data/signals-v2/manifest.json");
const analysis = createAnalysisSnapshot({
  papers: data,
  signals,
  paperManifestSha256: compactPapersSha256,
  signalsManifestSha256,
  generatedAt: new Date().toISOString(),
});
const analysisText = JSON.stringify(analysis) + "\n";
const analysisManifest = createAnalysisManifest(analysis, analysisText);
await writeFile("dist/data/analysis-summary.json", analysisText);
await writeFile("dist/data/analysis-manifest.json", JSON.stringify(analysisManifest) + "\n");
// Root-level copies check the exact fallback payloads consumed by the web build.
await writeFile("dist/analysis-bootstrap.json", analysisText);
const analysisV2Text = JSON.stringify(encodeAnalysisTransport(analysis)) + "\n";
const analysisV2Manifest = createAnalysisManifestV2(analysis, analysisV2Text);
const analysisV2ManifestText = JSON.stringify(analysisV2Manifest) + "\n";
await writeFile("dist/data/analysis-summary-v2.json", analysisV2Text);
await writeFile("dist/data/analysis-manifest-v2.json", analysisV2ManifestText);
await writeFile("dist/analysis-bootstrap-v2.json", analysisV2Text);
await writeFile("dist/analysis-bootstrap-manifest-v2.json", analysisV2ManifestText);
const folioEditionSha256 = await writeFolioEdition(
  "dist",
  analysis,
  data.papers,
  signals.records,
  gate.publication,
  gate.coverage,
  await hash("dist/data/integrity-report.json"),
);
const atlasSha256 = await writeAtlas("dist", folioEditionSha256);
assert.equal(atlasSha256, await hash("dist/data/atlas-index.json"), "Atlas index checksum mismatch");
await writeFile(
  "dist/deployment.json",
  JSON.stringify(
    {
      schemaVersion: 2,
      sourceRevision: process.env.MONITOR_SOURCE_REVISION ?? "local",
      runId: process.env.GITHUB_RUN_ID ?? "local",
      paperCount: compact.totalStored,
      signalCount: signals.records.length,
      collectedAt: data.collectedAt,
      signalsGeneratedAt: signals.generatedAt,
      integrityReportSha256: await hash("dist/data/integrity-report.json"),
      compactPapersSha256,
      folioEditionSha256,
      atlasSha256,
      paperOverviewSha256: await hash("dist/data/paper-overview.json"),
      signalsManifestSha256,
      analysisSnapshotSha256: analysisManifest.snapshotSha256,
      analysisManifestSha256: await hash("dist/data/analysis-manifest.json"),
      analysisSnapshotV2Sha256: analysisV2Manifest.snapshotSha256,
      analysisManifestV2Sha256: await hash("dist/data/analysis-manifest-v2.json"),
      analysisContentSha256: analysisV2Manifest.contentSha256,
    },
    null,
    2,
  ) + "\n",
);
const retention = await prunePublishedShards(
  "dist/data",
  previous,
  ["public-papers-v3.json"],
  gate.excluded,
  { directory: "dist", limit: PUBLICATION_MAX_BYTES - 1_000_000 },
);
const publication = await checkPublicationSize("dist");
console.log(
  `Verified modern publication: ${compact.totalStored} papers and ${signals.records.length} signals; ${publication.bytes} bytes; retained ${retention.retained} shards`,
);
