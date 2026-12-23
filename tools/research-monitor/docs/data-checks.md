# Data and annotation screening

Run from `tools/research-monitor` against the current archive. A directory of local PMC JATS files named `PMC123.xml` enables full-text checks. Both modes are local and leave the input archives untouched.

```sh
python3 scripts/integrity_data_checks.py --data data --xml /path/to/jats \
  --output /tmp/data-checks.json --previous /path/to/previous.json --offline
python3 -m unittest scripts.test_integrity_data_checks
```

Omit `--previous` for a first run. Omit `--xml` if no local full texts are available. The report states how many records had full text, tables, abstract or description text, and stored README excerpts. It verifies archive shard hashes and cross-checks article identifiers before reading JATS. Project source files and model weights are outside this check.

## What triggers review

- **Reported totals.** Use a stated overall sample size and subgroup sizes summing to it. Compare explicit count and percentage cells only when their percentages fit their own column sizes within one percentage point. Require two inconsistent rows across at least three eligible rows. Skip tables indicating weighting, overlapping categories, missing data or imputation.
- **Published ratios.** Require two distinct numerator and denominator pairs each differing from its parenthesized percentage by over three percentage points in the same text field. Exclude small denominators and nearby weighting or adjustment language.
- **Score variation.** For sample scores in [0, 1] the sample variance cannot exceed twice the mean times one minus the mean. Check explicitly identified standard deviations, allowing for rounding. Require two distinct incompatible pairs in a table. Different units or definitions can explain a mismatch.
- **Data origin.** Review nearby universal collection claims that conflict with an explicit statement of randomly generated records. A synthetic benchmark, a simulation, random patient assignment or a negative control can be entirely legitimate.
- **Annotation.** Look for incompatible claims of human creation and random or fully automatic labels, an explicitly labeled subset larger than its parent group, or an out-of-range reader agreement estimate. Only compare labeling time when the record itself supplies the number of readers, item count, elapsed time and per-item time in matching units. Require demand over 120% of the total team budget, even allowing every reader to work for the whole interval.

The observations distinguish mentions of human and machine labels, adjudication, simulation and randomized design. Identical vectors of at least six three-decimal values with five distinct entries are informational. Rounding, identical model decisions and repeated baseline results can all produce shared vectors.

## Interpreting results

A finding is a request to reconcile public claims. The screen cannot determine whether underlying patient data were fabricated, establish the labor used to create annotations, or validate unshared source records. Mentions can concern background work or previous experiments. Missing material and the absence of findings give no assurance of authenticity. The screen does not remove entries.

Each coverage row reports records checked and a measure such as text fields, tables, claims or records with a matching mention. An item can appear in multiple checks. The observations contain signals and counts. They omit source patient rows.

The UTC check date applies to the current run. Prior XML findings may be kept only when the paper is still active, its content fingerprint is unchanged, and the current run lacks usable source coverage. The observation marks prior evidence and its date. Changed records, newly checked tables, mismatched identifiers and malformed files invalidate those carried findings. Archived text is always checked again.
