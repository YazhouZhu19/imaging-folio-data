# Evidence review and admission

[Full-library checks for public data, labels, images and repository disclosure](extended-screening.md)

The [subsequent priority review](repository-review.md) covers 17 papers and two software projects. The original counts below describe the earlier decision date. The public register shows the current decision alongside dated evidence from both rounds.

[Open the case register](https://yazhouzhu19.github.io/research-monitor/integrity/#deep-all) · [Review records](../data/integrity/deep-reviews.json) · [Exclusion ledger](../data/integrity/ledger.json)

On 23 December 2026 the review covered every entry in the previous queue. Of 195 papers, 168 remained without an open flag, 26 remained with a warning and one was withheld. Of six projects, two remained without an open flag, three remained with warnings and one was withheld. The two exclusions concern the reliability of the available evidence. Neither establishes intent. Earlier publication-status exclusions remain in the ledger separately.

## What the labels mean

* **Retained** means the available evidence explained the specific screening signal. It is not a certification of the study.
* **Needs review** keeps the work discoverable with specific limitations or contradictions. Inaccessible material, restricted patient data and absent code have no risk score.
* **Removed** withholds the affected version from the active archive, analysis, search and new publications. The public register keeps the basis and links to the original source. Git history supports recovery.
* **Changed** reopens earlier evidence when the record fingerprint, source revision metadata or underlying signals change. A review cannot override a new publication-status exclusion. The earlier notes remain dated.

## When records are removed

1. The gate matches an original DOI or PMID against [Retraction Watch](https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/) and PubMed publication types. It distinguishes notices, duplicate withdrawals, reinstatements and identifier conflicts. Related software is assessed separately.
2. Automatic risk exclusion requires at least 80 points, with two or more independent categories each worth at least 35. Only the highest score per category counts. The score is capped at 100 and is an operational rule, not an estimated probability. [Image](integrity-images.md), [bibliography](integrity-references.md) and [numerical](integrity-repro.md) checks identify leads. In the skin-lesion project, verified train and test image overlap accounts for 35 points. The independent metric implementation error accounts for 45.
3. A separate, documented source review can withhold a version when the same clinical images are presented as different examinations with contradictory findings. The source, distinct figure URLs, conflicting dates and observations, and matching panel measurements are required. The recorded matches must be one to one, with at least three pairs, 100 alignment inliers per pair and correlation of at least 0.995. These guardrails validate the recorded review. An image match alone never triggers this rule. No automatic score is assigned. A correction or original dated examinations would permit reassessment.

## Coverage and limitations

The 195 papers included 184 complete PMC articles in the original image queue, one additional full PMC record and one open preprint. Eight records were conference abstracts and one publisher exposed only a preview. The review compared available publication figures, including caption context and declared controls. Publication images are not original scanner series. The review did not obtain private patient files.

The available bibliographies contained 7,446 entries. A resolved entry has a title returned for at least one DOI or PMID. Each entry counts once even when both registries resolve it. The per-paper comparison includes the less similar title when both are available. The 0.80 title similarity threshold combines word overlap and sequence similarity. A title-only candidate is kept separate. Translations, abbreviations, corrections, preprints and data citations can produce differences. Neither a mismatch nor a missing index proves fabrication. The counter excludes project READMEs. The project notes document their citations separately.

A recalculation may be a count, interval check, arithmetic bound, confusion matrix, computation on shared data or a repeated panel measurement. These are distinct from independent model training. No external repository code or serialized model was executed during this review. The report gives the inputs and limitations per record. The reviewed project versions are pinned in their evidence links.

## Recurring screening

[GitHub Actions](../../../.github/workflows/publish-data.yml) runs at minute 23 of every hour UTC. The 03:23 UTC run includes a larger reference budget and extends the figure backlog. Runs are serialized and can start late. New or changed records receive priority. All available local evidence and publication exclusions pass through the gate before admission. External downloads may remain pending. The workflow also rechecks older accessible figures and preserves unresolved reference conflicts during outages.

The archive manifests, evidence files, review register and ledger are bound to the admission receipt. The command `node --import tsx scripts/integrity-gate.ts --apply-reviewed` attaches the first review batch to unchanged, already screened inputs. It preserves the original scan date and denominators. Subsequent changes to the register require fresh admission. The normal collection path refreshes the publication indexes and runs `npm run integrity:apply` before the public build. The schedule automates screening. Adjudication that requires interpreting source claims still needs evidence review.

## Independent verification

Run commands in this directory using the pinned image dependencies. [Panel plan](../eval/deep-figure-panels.json) and [matrix calibration](../eval/deep-project-matrix.json) contain measurement coordinates and checksums. No clinical images are stored here.

```sh
python3 scripts/deep_figure_checks.py --panel-plan eval/deep-figure-panels.json --fetch
python3 scripts/deep_project_checks.py --matrix /path/to/confusion.png
python3 scripts/deep_project_checks.py --dataset /path/to/Dataset
python3 scripts/deep_reference_checks.py --help
python3 scripts/deep_result_checks.py --help
python3 -m unittest discover -s scripts -p 'test_*.py'
npm test
```

Use the unmodified [source matrix](https://arxiv.org/html/2501.05991v1/confusion.png) and the [reviewed project revision](https://github.com/akabircs/Skin-Lesions-Classification/tree/d710599bd0a220e1a04efc3eeb22bf6f9bdaa045). The matrix calculation checks all 39 row totals and derives specificity from true negatives and false positives. The overlap check compares file bytes independently of filenames. The full-text and reference scripts need local source articles and bibliographic metadata. They generate measurements for review, without supplying missing clinical inputs or replacing the documented decisions.
