# Full-library integrity screening

The [Potential issues](https://yazhouzhu19.github.io/research-monitor/integrity/#signals) panel lists screening leads with evidence and links. A record can appear in more than one category. Total counts use unique catalog identifiers. Multiple versions of a work can have separate identifiers.

These checks run alongside the [existing rules](integrity-policy.md) and [case reviews](deep-review.md). They add zero risk points. A new discrepancy can reopen a reviewed case. A separate [repository check](repository-review.md) removes confirmed empty projects for lack of content. Publication status, high-risk evidence and project availability have separate decisions. No statistical test here measures a probability of fraud. Judging intent requires additional evidence.

## What the evidence supports

- [Public data and annotations](data-checks.md). Check numerical consistency, data origin, stated annotation methods, agreement statistics and labeling workload when the record supplies the inputs. Reader identity, expertise and actual labor cannot be inferred from a text mention. Following the reporting topics in [CLAIM 2024](https://pubs.rsna.org/doi/10.1148/ryai.240300), we separate evidence about the reference standard from potential inconsistencies. Declared simulations, automatic annotation, adjudication, randomization and human annotation are descriptive tags.
- [Published figures and results](visual.md). Check transformed matches, repeated textured regions, result descriptions, and figure identity. Shared controls, standard examples, mistakes in figure assembly and publisher duplication require consideration. Compare original acquisition files and source exports when available. The [ORI image examples](https://ori.hhs.gov/samples) illustrate why context matters.
- [Code availability](code-checks.md). Separate an empty Git history from documentation-only roots, missing disclosures, incomplete text, unverified links and inaccessible repositories. An inferred match needs confirmation. A public repository alone cannot demonstrate that the reported model can be trained or reproduced.

## Public supplementary tables

Use only eligible PMC open-access records with matching article identifiers and publisher checksums. Read CSV, TSV and XLSX attachments listed directly in the PMC catalog. Check the content digest before parsing. Never execute formulas, macros or project code. Embedded archives, patient-level source files held elsewhere, controlled-access data and unsupported tables remain outside the test.

A repeated sequence requires eight consecutive aligned rows at a separation of at least eight rows. Each row must have four distinct values with precision beyond three decimal places. Random-number formulas prompt a check of the formula's intended use. A reader-column match requires two distinct named readers and at least 50 equal aligned measurements with 40 distinct values. The test uses up to 50,000 observations per column. Shared consensus exports and repeated experimental grids may explain matches. These checks are screening heuristics, without calibrated sensitivity or specificity.

Two examples from the initial scan illustrate the need for context. A [threshold sweep](https://doi.org/10.1371/journal.pone.0354506) reused a slice grid. The explanation is bound to that exact file. In [a different study](https://pmc.ncbi.nlm.nih.gov/articles/PMC13548247/), supplementary Table 3 repeats all 144 metric entries across four algorithms for TL1 and TL2. The XGBoost rows differ. The table merits verification against predictions and feature selection. This observation concerns secondary benchmarks.

## Admission and retries

The hourly publication job starts at minute 23 UTC. The 03:23 UTC job uses a wider request budget. Scheduling can be delayed. Each candidate generation is screened before publication. The gate checks the count of all papers and GitHub projects, dates and both input-manifest digests for all four reports. It rejects absent, stale or mismatched reports. An unchanged release can reuse its bound evidence. The initial upgrade also verifies the prior admission before accepting the four additional reports.

Every metadata record participates. Some methods require additional material. New or changed works and linked repositories receive priority. External limits can leave checks pending. Subsequent runs resume outstanding work and refresh expired observations. Coverage counts refer to their own method. A successful partial assessment does not certify a record. Raw article text, downloaded spreadsheets and pixels are excluded from the public report.

New or materially changed GitHub projects require a direct response before this candidate edition can replace the published one. The same rule applies to timeout recovery. A GitHub response that identifies an inaccessible project is a review finding. Missing responses and transient errors leave the previous edition in place.

To repeat the table pass, run these commands from the research monitor directory with a dedicated local scratch directory.

```sh
python3 scripts/integrity_fulltext.py --data data --xml "$SCRATCH/articles" --metadata "$SCRATCH/meta"
python3 scripts/integrity_supplements.py --data data --metadata "$SCRATCH/meta" --cache "$SCRATCH/sheets" --output "$SCRATCH/supplements.json"
python3 -m unittest scripts.test_integrity_supplements
```
