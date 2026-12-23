# Public implementation review

[Browse the source checks](https://yazhouzhu19.github.io/research-monitor/integrity/#implementations) · [Inspect exclusions](https://yazhouzhu19.github.io/research-monitor/integrity/#no-implementation) · [Read the 17 follow-ups](https://yazhouzhu19.github.io/research-monitor/integrity/#followup-all)

## Latest verification

[Rechecked projects](https://yazhouzhu19.github.io/research-monitor/integrity/#verification) · [Large repositories](https://yazhouzhu19.github.io/research-monitor/integrity/#uncapped) · [Numeric probes](https://yazhouzhu19.github.io/research-monitor/integrity/#runtime) · [Latest priority cases](https://yazhouzhu19.github.io/research-monitor/integrity/#latest-all)

The [verification manifest](../data/integrity/verification-pass.json) covers the union of 802 inconclusive, 210 supporting-material, 80 partial, 789 large and 881 inaccessible records. Ten partial records also belonged to the large group. The gate requires the exact set of 2,752 project IDs, the archived signatures, matching revisions, original input hashes at installation and a complete digest chain. Five projects changed their default commit between observations. Their pinned results link to an additional implementation check on the newer revision.

The 789 replays enumerated 5,663,842 candidate paths including 4,047,970 beyond the previous limit. Directory and file counts measure coverage separately. A positive source witness can stop the search. Reviewers checked alternate refs, historical versions, template files, build metadata, embedded code and Git LFS pointers where applicable. A historical implementation remains visible with a warning about the current revision. A failed request, a failed test or an inaccessible repository cannot establish absence.

A manual exclusion for an absent implementation needs a complete inventory, reviewed supporting evidence and an independent current confirmation of identity, creation date, default revision, branch count, tag count and release count. For example, a configuration file named .gitattributes can be cleared as a possible LFS pointer only after inspecting its contents. A decision applies to the specific catalog record and leaves the upstream repository untouched.

The optional offline probes isolated individual functions using a deny-default macOS sandbox, synthetic numeric inputs and an allowlist. Python supplied restricted built-ins, NumPy and math. JavaScript used a restricted arithmetic evaluator. The reviewer recorded the code path and object ID, input type and returned summary where available. Python compilation, JavaScript parsing and Bash syntax checks are listed separately from function execution. Counts are per project and can include forks sharing identical functions. A response from a utility or scoring routine cannot establish that an entire application, training run or published metric is reproducible. The scheduled host never runs submitted code.

The public file keeps its original sixteen columns. A seventeenth field on rechecked rows contains the prior finding, large-tree flag, execution status, any runtime reference and evidence URLs. The integrity report binds the complete companion by digest. A newer intake check supersedes that row in the current publication. The frozen verification shards remain available for historical comparison.

The [third review](../data/integrity/priority-final.json) checks the 15 remaining priority cases. Earlier decisions are preserved. Replay the [supporting calculations](../eval/final-priority-proof.json) with the following command.

```sh
python3 scripts/final_priority_checks.py eval/final-priority-proof.json
```

## Initial scope and evidence

The [starting inventory](../data/integrity/repository-pass.json) has 33,617 records with unclear implementations, eight documentation or media roots and 881 unresolved repository addresses. Each catalog address gets its own result, including renamed or aliased entries. The archive already excluded one of these records as duplicate evidence. Its source file can still be inspected in the audit.

All 33,625 accessible records had verified recursive directory listings. They covered 2,059,425 directory paths and 17,790,981 file paths across 31,699 distinct commits. In 789 large repositories the scanner prioritized the first 2,048 eligible candidates. Each accessible project record has at least one hash-verified file observation. A second reference check covered 1,431 records, including 273 with additional branches, tags or releases.

The [review manifest](../data/integrity/implementation-pass.json) binds the inventory, catalog inputs and all parts by SHA-256. The site loads the [per-record findings](https://yazhouzhu19.github.io/imaging-folio-data/data/implementation-audit.json) on demand and checks them against the release report. The decision column reflects current catalog status. A source file can coexist with a separate warning or exclusion. The earlier root inventory remains available as historical evidence.

Each accessible address is bound to a GitHub repository, commit and root tree. The scanner traverses subdirectories and checks the hashes of Git objects. It prioritizes plausible implementation files and reads actual contents at the pinned revision. A content receipt includes its path, Git blob ID, SHA-256 digest and size. The monitor stores derived evidence only. The initial pass inspected sources statically.

* Python checks use syntax trees. Notebook checks examine code cells and ignore saved outputs and prose. Other source checks consider calls, commands, operations, control flow and inline scripts. The scanner can recognize scripts in text files, extensionless programs and code in bounded ZIP members.
* Generated files, vendored dependencies, test fixtures and build instructions cannot independently demonstrate the claimed project. Reviewers also checked alternative branches and earlier versions for documentation roots. Where a different version supplies the evidence, the report links to that exact version and keeps the default branch under review.
* A positive file can establish that logic exists. The initial primary scan stopped at such a file or after up to 12 successful reads. Supplemental passes for unresolved candidates used up to 48 reads, with a separate pass for dependencies, build files, old encodings and unusually large notebooks. Up to eight additional files were checked for remaining scripts and previously missed file types. The count in the report covers files in the selected evidence for each record. Repeated downloads of the same evidence do not increase it.
* Directory coverage and content coverage are different. The earlier scanner examined every directory while prioritizing at most 2,048 candidate paths per large tree. Limits on request size, number of entries, path length, recursion and read errors block automatic exclusion. Unavailable addresses were checked through GitHub GraphQL and a second HTTP request. Access failures leave the record under review.
* Static evidence cannot verify authorship, clinical validity, training inputs, model weights, measured accuracy or whether the entire application will run. An implementation finding alone never clears independent integrity signals.

## Decisions

A missing implementation requires a software claim, a complete inventory, a review of all potential source files, matching repository identity and creation time, and a fresh independent check of the same commit and tree. The exclusion requires one branch, no tags, no releases and no release link. Unresolved submodules, symlinks, binary distributions, archives and large file pointers prevent automatic removal. An empty Git history has a [separate rule](repository-review.md).

The conservative automatic rule requires only blank or stub files, ordinary documentation or a pending release promise, including at least one concrete stub or promise. Other cases require specific review evidence, for example a launcher calling a missing file, a print-only service or an unrelated redirect. Data collections, restricted code and plausible external distribution remain eligible for review. A missing implementation is a catalog criterion and carries zero misconduct points. No upstream repository is changed. Linked papers are reviewed independently.

The [supplementary source notes](../eval/implementation-context.json) identify examples of fixed demonstration outputs, data augmentation and disclosed simulation. Each note links to the relevant lines. These observations can prompt review but cannot independently trigger removal.

The [follow-up register](../data/integrity/followup-reviews.json) covers all 17 records that remained flagged in the original priority review. The [supporting evidence](../eval/followup-proof.json) distinguishes source comparisons, arithmetic checks and limits on replication. From this directory, run the following to verify the two reporting-risk decisions from the transcribed source tables.

```sh
python3 scripts/followup_checks.py eval/followup-proof.json
```

## Recurring admission

The scheduled workflow runs collection hourly at minute 23 UTC, including a deeper run at 03:23 UTC. New or materially changed records are compared to the last admitted archive. The publication, reference, figure, data, annotation, reproducibility and code-disclosure checks run before publication. The recursive step runs on incoming projects and identifiable public GitHub links from incoming papers, including available article code statements. Inferred links are provisional. A paper with no discoverable repository still passes through disclosure screening. Links to other providers remain subject to the existing disclosure rules.

The intake scanner has no candidate-count limit. It checks eligible files until it finds substantive logic or exhausts the candidate list. Byte, depth, path and time safeguards remain in effect. Incomplete inventories cannot authorize an automatic exclusion. A failed Git fetch can fall back to an independently hashed recursive API listing. Rate limits, incomplete required requests or an archive change stop admission. Every incoming record ID must match a fresh checked entry in the candidate batch. Checked versions, active counts, publication hashes and the exclusion ledger must agree before publication. The [live register](../data/integrity/implementation-live.json) supersedes older observations for changed projects. A failed recheck alone cannot restore the same previously excluded version. New code or a replacement project can trigger a fresh decision.
