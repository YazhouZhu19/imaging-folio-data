# Rechecking published figures

Run the existing image discovery step before the follow-up. It supplies verified work identifiers, available publisher file checksums, image fingerprints, and the initial panel comparisons. The follow-up reads active paper and public GitHub shards after verifying their checksums. Deleted records cannot contribute matches to the active archive.

## Full pass

Run from the research monitor directory with the same NumPy and OpenCV dependencies as the image scanner.

```sh
python3 scripts/integrity_visual.py \
  --data data \
  --previous data/integrity/visual.json \
  --output data/integrity/visual.json \
  --pixel-cache data/integrity/visual-pixels.jsonl \
  --xml /path/to/verified-pmc-jats \
  --workers 12
```

The optional XML directory holds files named by PMCID with the extension `.xml`. The script verifies shared article identifiers before using a caption. If fresh XML is unavailable, omit that option. The previous report supplies dated caption observations only for unchanged records. A missing observation remains a coverage gap.

To limit scheduled work, add `--pixel-seconds 1800`. This stops assigning new records after 30 minutes. In-flight records may finish later. Use one writer per cache. The cache is pruned and updated incrementally. Each line binds the source version and file identity to the decoded image digest, observation date, and repeated texture measurement. Interrupted or unavailable files remain eligible for a later attempt. A partial final line is ignored on recovery.

For offline replay use `--offline`. Optional read-only caches can supply `--metadata` with PMC JSON files, `--cache` with a directory per PMCID, and `--projects` with verified repository snapshots containing `meta.json`, `tree.json`, and a `checked` directory. The tool verifies corresponding Git object digests. Project code never runs. The tool only reads allowlisted network sources and stores measurements. Store only the derived measurements in the data repository.

## Interpreting evidence

- The reuse check compares every pair of active indexed fingerprints under eight approximate rotations and reflections. A Hamming distance of at most 32 bits out of 256 nominates a pair for a decoded-pixel comparison. It also replays pending matches from the first image scan. A shared file can represent a benchmark, fork or disclosed comparison.
- The copy-move check looks for at least nine identical textured 16-by-16 windows with a common diagonal displacement and a matching area spanning at least 900 square pixels. It excludes low-detail backgrounds and row- or column-aligned repeats. The scanner also looks for reflected matching panels. Recompression, rotation, resampling and small edits can hide reuse. A positive result warrants source-image review.
- Figure legends are checked for directly comparable counts and percentages. Existing result-panel reviews retain their specific explanations only while the source fingerprint matches. Some numbered figures carry the same catalog checksum despite distinct result descriptions. For supported publisher paths, matching image ETags and lengths provide an independent metadata check. Such findings explicitly identify the need to verify figure assembly.
- The coverage section groups records by evidence available and lists default reasons for unindexed papers and projects. Summary counts measure distinct records and units per method. The units differ by method. An unreadable image, missing caption, ineligible license or unavailable endpoint cannot establish a clean result.

This process examines publication images and project outputs. Raw acquisition data and training runs require separate verification. A visual discrepancy alone does not establish misconduct.

Run regressions with `python3 -m unittest scripts.test_integrity_visual`.
