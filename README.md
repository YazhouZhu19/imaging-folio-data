# Imaging Folio Data

[Imaging Folio](https://yazhouzhu19.github.io/research-monitor/) reads the [public data release](https://yazhouzhu19.github.io/imaging-folio-data/deployment.json) from this repository. The collection, archives, deterministic analysis and Pages release run here with the repository's own Actions token. No web checkout, personal access token or language model is needed.

## Storage and provenance

- [Source archives](tools/research-monitor/data) contain paper and signal manifests, hash-addressed shards, provenance and historical research evidence. Their revisions remain in Git.
- [Published data](published) contains the last verified public generation and the preceding shards required by existing readers. Pages receives only the assembled public files. The source data and build tools stay out of the Pages artifact.
- The [immutable migration snapshot](https://github.com/YazhouZhu19/imaging-folio-data/tree/41ede585e2641db2b2667170f9e2be89478a1fa9) preserves the exact original source tree and the [legacy URL snapshot](https://github.com/YazhouZhu19/imaging-folio-data/tree/41ede585e2641db2b2667170f9e2be89478a1fa9/compatibility/research-monitor/data). The web build uses this frozen copy for old URLs. The active collector never writes to it.
- The [migration record](migration.json) identifies the upstream commit and both Git trees. The first independent build matched all 17,589 papers, 135,058 GitHub records and 3,889 news records. The content hash covers the analysis independently of build timestamps.

## Research Atlas

Each data build generates `data/atlas-index.json` from the same eligible works as the Folio catalog. The Atlas includes papers with at least one mapped author affiliation. The [matcher](tools/research-monitor/scripts/atlas-data/README.md) uses a local GeoNames dictionary and [supplementary bylines](tools/research-monitor/scripts/atlas-enrichment/README.md). The hourly collection updates supplementary metadata for unresolved publications and retains the cache in `data/atlas-enrichment.json`. Only public work and institution identifiers are queried. The web map reads the release checksums and the index without loading the cache.

## Publication updates and integrity screening

Each collecting run downloads the [Crossref Retraction Watch CSV](https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/) and keeps only matching notice metadata in `tools/research-monitor/data/publication-updates.json`. The match uses an original DOI or PMID. The check skips journal DOIs attached to arXiv versions. An incomplete refresh stops admission and preserves the last verified release. The guard against truncated downloads uses the 74,876 rows in the initial complete export as a lower bound. Check for a legitimate upstream change before adjusting that limit.

The collector also verifies the NLM Retracted Publication type, screens every archived paper and GitHub project, compares available image fingerprints and resolves citation metadata in batches, and recalculates metrics from available records. Confirmed retractions and records meeting the two-category risk rule are removed from source archives before indexing. A build that finds pending exclusions fails. See the [policy, modules, thresholds, coverage and recovery procedure](tools/research-monitor/docs/integrity-policy.md) and the [minimal exclusion ledger](tools/research-monitor/data/integrity/ledger.json). Previous shards containing an excluded ID are not retained. The [separate integrity report](https://yazhouzhu19.github.io/research-monitor/integrity/) distinguishes missing, failed and outstanding evidence from completed checks. Editorial notices and related repositories remain separate. The score is a heuristic and cannot establish misconduct.

For a manual refresh, run from `tools/research-monitor` using a complete local CSV export and a temporary directory. The cache holds no author names or full abstracts.

```sh
node --import tsx scripts/snapshot-cli.ts export data/papers.json "$TMPDIR/folio-input.json"
python3 scripts/publication_updates.py --papers "$TMPDIR/folio-input.json" --csv "$TMPDIR/retraction-watch.csv" --ledger data/integrity/ledger.json --output data/publication-updates.json
```

## Operations

The [production workflow](.github/workflows/publish-data.yml) is scheduled at minute 23 each hour, subject to GitHub scheduling delays. Each run refreshes the current main branch, validates the archive, rebuilds analysis, verifies checksums and budgets, and publishes the same revision. Concurrent runs are serialized. The deployment metadata identifies the input commit, which precedes the automated retention commit.

To release without a new collection, dispatch **Collect and publish Imaging Folio data** on main with **Refresh the archives** unchecked. Use the checked option to collect and publish in one run. The deep option continues the existing image and reference queues without requiring a collection. Only previously verified compatibility shards can be evicted if the publication approaches its size limit. Check source status and diagnostic artifacts separately from deployment success. Partial feeds can preserve older records. Failed imports never substitute an empty archive.

## Local verification

Use Node 22.13 or newer and Python 3. From the repository root run

```sh
python3 -m unittest discover -s tests -p '*_test.py'
export MONITOR_PREVIOUS_DATA_DIR="$PWD/published/data"
export MONITOR_SOURCE_REVISION="$(git rev-parse HEAD)"
cd tools/research-monitor
npm ci
npm run audit:security
npm test
npm run format:check
python3 -m unittest discover -s tests -p '*_test.py'
npm run build:data
python3 ../../scripts/verify_publication.py --local dist
node --import tsx scripts/eval-classifier.ts --output dist/eval.md
```

For recovery, restore a verified source tree on a review branch, verify all shards and compare IDs with the latest main before merging. Keep any later additions. Never force-push a historical snapshot over newer collections.
