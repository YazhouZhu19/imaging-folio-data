# Imaging Folio Data

[Imaging Folio](https://yazhouzhu19.github.io/research-monitor/) reads the [public data release](https://yazhouzhu19.github.io/imaging-folio-data/deployment.json) from this repository. The collection, archives, deterministic analysis and Pages release run here with the repository's own Actions token. No web checkout, personal access token or language model is needed.

## Storage and provenance

- [Source archives](tools/research-monitor/data) contain paper and signal manifests, hash-addressed shards, provenance and historical research evidence. Their revisions remain in Git.
- [Published data](published) contains the last verified public generation and the preceding shards required by existing readers. Pages receives only the assembled public files. The source data and build tools stay out of the Pages artifact.
- The [immutable migration snapshot](https://github.com/YazhouZhu19/imaging-folio-data/tree/41ede585e2641db2b2667170f9e2be89478a1fa9) preserves the exact original source tree and the [legacy URL snapshot](https://github.com/YazhouZhu19/imaging-folio-data/tree/41ede585e2641db2b2667170f9e2be89478a1fa9/compatibility/research-monitor/data). The web build uses this frozen copy for old URLs. The active collector never writes to it.
- The [migration record](migration.json) identifies the upstream commit and both Git trees. The first independent build matched all 17,589 papers, 135,058 GitHub records and 3,889 news records. The content hash covers the analysis independently of build timestamps.

## Research Atlas

Each data build generates `data/atlas-index.json` from the same eligible works as the Folio catalog. The Atlas includes papers with at least one mapped author affiliation. The [matcher](tools/research-monitor/scripts/atlas-data/README.md) uses a local GeoNames dictionary and [supplementary bylines](tools/research-monitor/scripts/atlas-enrichment/README.md). The hourly collection updates supplementary metadata for unresolved publications and retains the cache in `data/atlas-enrichment.json`. Only public work and institution identifiers are queried. The web map reads the release checksums and the index without loading the cache.

## Operations

The [production workflow](.github/workflows/publish-data.yml) is scheduled at minute 23 each hour, subject to GitHub scheduling delays. Each run refreshes the current main branch, validates the archive, rebuilds analysis, verifies checksums and budgets, and publishes the same revision. Concurrent runs are serialized. The deployment metadata identifies the input commit, which precedes the automated retention commit.

To release without a new collection, dispatch **Collect and publish Imaging Folio data** on main with **Refresh the archives** unchecked. Use the checked option to collect and publish in one run. Check source status and diagnostic artifacts separately from deployment success. Partial feeds can preserve older records. Failed imports never substitute an empty archive.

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
