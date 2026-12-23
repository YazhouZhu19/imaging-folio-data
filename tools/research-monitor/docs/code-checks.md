# Code availability screening

Run the check from `tools/research-monitor`. Supply an optional directory of verified, openly licensed PMC article files named `PMC<number>.xml`.

```sh
python3 scripts/integrity_code_checks.py --data data --xml /path/to/pmc --output /tmp/code.json --previous /tmp/code.json --max-requests 20
python3 -m unittest scripts.test_integrity_code_checks
```

The scanner verifies the two archive manifests and their shards, screens all article records for algorithm development and every GitHub record for code and release evidence, then revisits public repositories. It uses the installed GitHub CLI. Each standard request can check up to 80 public names. For a wider, shallower survey, `--availability-only` checks visibility and empty Git histories in batches of up to 120. It omits file listings and live release lookups. A nonempty history might contain documentation alone.

Pass `--priority` the JSON array of new or changed record IDs from the admission pipeline. Both modes check those GitHub projects first and request the default commit, tree and root filenames even in availability mode. Paper links follow. The wider visibility check applies only to the background queue. Use `--offline` to disable network requests. Only responses saved for the same candidate in the same run can complete the required queue during recovery. Keep the journal outside any published directory. The report retains derived article classifications and repository outcomes, without source code or raw XML.

See the [repository review protocol](repository-review.md) for independent confirmation of empty repositories, handling of redirects and the full archived cohort.

## Interpretation

- The algorithm classifier looks for method development, training, architecture or implementation cues. Surveys, reviews and case reports are excluded by title. Treat the result as a candidate set.
- Abstract-only silence is labeled separately. Full-text screening verifies article identifiers, ignores reference lists and checks for code statements, GitHub links, supplementary files and alternate hosting. A missing link cannot establish that no implementation exists.
- For eligible arXiv studies without an explicit repository URL, a separate pass looks for strong matches among active GitHub projects. The report counts inferred matches separately. These links cannot establish official authorship or reproducibility.
- The scanner checks repository visibility, emptiness, release metadata and filenames at the default branch root when available. The [recursive review](implementation-review.md) separately checks subdirectory contents and embedded code for the unresolved cohort and incoming projects or paper links. Third-party services, release contents and executability require additional verification. Missing language metadata, ambiguous folders and failed API requests alone do not create findings.
- A public documentation-only tree may indicate a placeholder. Private, missing or renamed projects require follow-up. These observations do not establish misconduct. No repository code is executed.
- Metadata changes invalidate project results. Unavailable results expire after two days, other repository observations after 30 days. A fresh XML file supersedes the stored assessment. Without XML, the previous full-text assessment is reused only for unchanged publication metadata.
- The summary distinguishes archive-wide screening, linked-paper checks and direct repository observations. Per-run requests exclude checks resumed from prior reports and journal entries.
