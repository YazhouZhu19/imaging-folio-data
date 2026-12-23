# Repository checks and priority decisions

[Browse 101,519 repository checks](https://yazhouzhu19.github.io/research-monitor/integrity/#repositories) · [Review all 19 priority cases](https://yazhouzhu19.github.io/research-monitor/integrity/#priority-all) · [Inspect empty entries](https://yazhouzhu19.github.io/research-monitor/integrity/#empty-repositories)

## Scope on 23 December 2026 UTC

The [recursive follow-up](implementation-review.md) records source contents, access rechecks and the decisions on the remaining 17 priority records.

The starting archive had 139,788 active projects. The first pass had GitHub responses for 38,269. The second pass covered the remaining 101,519 names. Each name occurs once in the new [source manifest](../data/integrity/repository-pass.json) and its hashed parts. The cohort is fixed. Follow-up publication counts and decisions reflect the current catalog.

The scanner asks GitHub for the default branch commit, its Git tree, and names and types of root entries. For a renamed project, the browser links to the resolved name and retains the submitted name. A code filename demonstrates an artifact with a recognized extension. Nested code, execution, model quality, provenance and reproducibility require separate work. Records with documentation or an unclear layout stay distinct from empty histories. No submitted repository code runs during this check.

The browser downloads the [individual checks](https://yazhouzhu19.github.io/imaging-folio-data/data/repository-audit.json) on demand. Each row gives the original owner and repository, UTC observation time, result, commit ID, root tree ID, observed entry and source filename counts, redirect destination if any, and current decision. Missing counts are null. The integrity report authenticates the data with a SHA-256 digest. For inaccessible repositories, the manifest records the second API response and time. A GraphQL lookup failure followed by HTTP 404 leaves the content unknown.

The batch yielded 100,638 root listings with 1,108,155 entries. There were 67,013 listings with source filenames and 33,617 whose implementation was unclear. All eight [documentation or media roots](../eval/repository-releases.json) had no public GitHub releases on a separate check. The remaining 881 addresses returned HTTP 404 on the follow-up lookup and remain under review. There were no new confirmed empty histories in this cohort.

## Removal criteria

An empty project requires a matching catalog name, creation time and version, an initial empty observation and a second GitHub check. The live public repository must have no default branch, zero branches, zero tags and zero releases, including prereleases. Redirects require an independent lookup of the destination and an identical GitHub node ID. The [ledger](../data/integrity/ledger.json) retains the dated evidence for each exclusion. Three renamed repositories were also cataloged under their current names, so 3,061 empty entries represented 3,058 repositories. Removing a catalog entry has no effect on its upstream repository or on the publication status of a linked article.

The separate [priority register](../data/integrity/priority-reviews.json) covers 17 papers and two projects. Two version-specific exclusions concern the reliability of evidence. Sixteen papers and one project remain discoverable with warnings. An exclusion is a catalog decision. It does not establish intent.

* In the [perfusion study](https://www.mdpi.com/2075-4418/16/18/2979), the binary comparison of new infarction with any versus no perfusion deficit gives a crude odds ratio of (71 × 39) / (45 × 17) = 3.62. The abstract and Table 3 report 8.88. All eight possible splits of the seven exclusions give 2.70–3.80. Even allowing hypothetical imputation caps the result at 4.17. Baseline counts also conflict. This calculation addresses only the crude binary comparison. Patient-level data would be needed for the adjusted model.
* A [later segmentation repository](https://github.com/Shreeyansh00/Brain-tumor-segmentation/tree/28aa66421a1eabcc800c2c72f10906de31b1b7e9) repeats the earlier three notebooks, six PNGs and result CSV byte for byte, under changed attribution. [CC0](https://creativecommons.org/publicdomain/zero/1.0/) permits reuse. The chart and CSV report different results. The later entry supplies no independent run. It was excluded as duplicate evidence, while the earlier source retains a warning. The attention notebook's literal experiment description is distinct from its saved output. Checkpoints and validation patch identities were unavailable.

See the [figure comparisons](../eval/priority-figures.json), [numerical checks](../eval/priority-numbers.json) and [project snapshots](../eval/priority-projects.json) for the source-specific measurements. Five papers linked to empty repositories. Two promised a future release and three described code as available. All five retain their availability warnings.

## Rechecking evidence

From the monitor directory, the first command replays the published arithmetic. The optional source directory enables verification of the 15 original file digests and table extractions. Use unmodified copies of the two repository versions listed in the project evidence file for the final command. The script reads recorded metrics and hashes the files without executing notebooks.

```sh
python3 scripts/priority_number_checks.py
python3 scripts/priority_number_checks.py --sources "$ARTICLE_FILES"
python3 scripts/priority_project_checks.py "$PROJECT_A" "$PROJECT_B"
```

Scheduled collection requires current responses for new and materially changed projects, then reconfirms candidate empty histories. An incomplete direct check keeps the previous edition online. The admission gate independently checks source hashes, confirmation ages and project identities. A changed edition, a newly populated repository or conflicting publication evidence can reopen a case. The automatic screening rules continue to cover publication notices, citations, figures, numerical inconsistencies and code disclosure.
