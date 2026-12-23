# Code availability screening

Run the check from `tools/research-monitor`. Supply an optional directory of verified, openly licensed PMC article files named `PMC<number>.xml`.

```sh
python3 scripts/integrity_code_checks.py --data data --xml /path/to/pmc --output /tmp/code.json --previous /tmp/code.json --max-requests 20
python3 -m unittest scripts.test_integrity_code_checks
```

The scanner verifies the two archive manifests and their shards, screens all article records for algorithm development and every GitHub record for code and release evidence, then revisits public repositories. It uses the installed GitHub CLI. Each standard request can check up to 80 public names. For a wider, shallower survey, `--availability-only` checks visibility and empty Git histories in batches of up to 120. It omits file listings and live release lookups. A nonempty history might contain documentation alone.

Pass `--priority` a JSON array of new or changed record IDs from the admission pipeline. Both modes put repositories linked by papers first and changed projects second. Regular runs also request the changed projects' root listings. Use `--offline` to disable network requests. Reuse the previous report and its sibling journal after interruptions. Keep the journal outside any published directory. The report retains derived article classifications and repository outcomes, without source code or raw XML.

## Interpretation

- The algorithm classifier looks for method development, training, architecture or implementation cues. Surveys, reviews and case reports are excluded by title. Treat the result as a candidate set.
- Abstract-only silence is labeled separately. Full-text screening verifies article identifiers, ignores reference lists and checks for code statements, GitHub links, supplementary files and alternate hosting. A missing link cannot establish that no implementation exists.
- For eligible arXiv studies without an explicit repository URL, a separate pass looks for strong matches among active GitHub projects. The report counts inferred matches separately. These links cannot establish official authorship or reproducibility.
- Repository checks prioritize paper links, new and changed project IDs supplied by `--priority`, explicit future releases and projects with no recorded primary language. The scanner checks repository visibility, emptiness, release metadata and filenames at the default branch root when available. Subdirectories, embedded code, third-party services, release contents and executability remain unverified. Missing language metadata, ambiguous folders and failed API requests alone do not create findings.
- A public documentation-only tree may indicate a placeholder. Private, missing or renamed projects require follow-up. These observations do not establish misconduct. No repository code is executed.
- Metadata changes invalidate project results. Unavailable results expire after two days, other repository observations after 30 days. A fresh XML file supersedes the stored assessment. Without XML, the previous full-text assessment is reused only for unchanged publication metadata.
- The summary distinguishes archive-wide screening, linked-paper checks and direct repository observations. Per-run requests exclude checks resumed from prior reports and journal entries.
