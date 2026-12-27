#!/usr/bin/env bash
# Run only on a disposable Actions runner. Every retry starts from the latest
# complete main branch. Never rebase archive JSON or force a push.
set -euo pipefail
if [[ "${GITHUB_ACTIONS:-}" != true || "${GITHUB_REF:-}" != refs/heads/main ||
      "$(pwd -P)" != "$(cd "${GITHUB_WORKSPACE:?}" && pwd -P)" ||
      "$(git rev-parse --show-toplevel)" != "$(pwd -P)" ]]; then
  echo 'Expected a main branch Actions checkout at the repository root.' >&2
  exit 1
fi
case "${COLLECT:?}" in true|false) ;; *) exit 1 ;; esac
token="${GH_TOKEN:-}"
unset GH_TOKEN
monitor=tools/research-monitor
diagnostics="${RUNNER_TEMP:?}/research-sync-diagnostics"
mkdir -p "$diagnostics"
stage() {
  printf '%s\n' "$attempt" > "$diagnostics/attempt"
  printf '%s\n' "$1" > "$diagnostics/stage"
  echo "$1"
}

# Store the previous generation outside the checkout. The compact encoders
# reuse its dictionaries and validate exact round trips for every record.
collect_archives() (
  cd "$monitor"
  stage 'Prepare source archive baseline'
  previous="$RUNNER_TEMP/archive-before"
  mkdir -p "$previous/papers"
  cp data/papers.json "$previous/papers.json"
  rsync -a --delete data/papers/ "$previous/papers/"
  node --import tsx scripts/snapshot-cli.ts export data/papers.json "$RUNNER_TEMP/research-before-collect.json"

  stage 'Collect and validate papers'
  python3 -c 'import time; print(time.time_ns() // 1000000)' > "$RUNNER_TEMP/research-collect-start-ms"
  papers=0
  npm run collect || papers=$?
  echo "$papers" > "$RUNNER_TEMP/research-collect-exit"
  node --import tsx scripts/snapshot-cli.ts export data/papers.json "$RUNNER_TEMP/research-after-collect.json"
  python3 "$GITHUB_WORKSPACE/scripts/validate_papers.py"

  stage 'Collect and validate research signals'
  signals="$RUNNER_TEMP/signals-before/research-signals.json"
  node --import tsx scripts/signal-archive-cli.ts copy data/research-signals.json "$signals"
  started="$(node -e 'console.log(new Date().toISOString())')"
  status=0
  GH_TOKEN="$token" npm run collect:signals || status=$?
  echo "$status" > "$RUNNER_TEMP/research-signals-exit"
  node --import tsx scripts/check-signal-collection.ts "$signals" data/research-signals.json "$started" "$status"

  stage 'Compact and verify source archives'
  node --import tsx scripts/compact-archive.ts data/papers.json "$previous/papers.json"
  node --import tsx scripts/signal-archive-cli.ts compact data/research-signals.json "$signals"
)

# A candidate snapshot stays on the runner until the checks, rewritten source,
# publication and resource budgets all validate. The cache is never committed.
screen_archives() (
  cd "$monitor"
  snapshot="$RUNNER_TEMP/research-integrity-input.json"
  priority="$RUNNER_TEMP/integrity-priority.json"
  stage 'Bind full-library screening to the candidate archives'
  node --import tsx scripts/snapshot-cli.ts export data/papers.json "$snapshot"
  if [[ "$COLLECT" == true ]]; then
    python3 scripts/integrity_priority.py --data data --output "$priority" \
      --papers "$RUNNER_TEMP/archive-before" --signals "$RUNNER_TEMP/signals-before"
  else
    printf '[]\n' > "$priority"
  fi
  # A first, precomputed publication audit already binds both registries to
  # this snapshot. Subsequent admissions always retrieve both indexes.
  if [[ "$COLLECT" == true || -f data/integrity/admission.json ]]; then
    stage 'Check all original identifiers against Retraction Watch and PubMed'
    curl --fail --silent --show-error --location --proto '=https' --retry 3 \
      --max-time 150 --max-filesize 209715200 --output "$RUNNER_TEMP/retraction-watch.csv" \
      'https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv'
    python3 scripts/publication_updates.py --csv "$RUNNER_TEMP/retraction-watch.csv" \
      --papers "$snapshot" --ledger data/integrity/ledger.json --output data/publication-updates.json
    timeout 300 python3 scripts/integrity_pubmed.py --papers "$snapshot" --output data/integrity/pubmed.json

  fi
  stage 'Examine all local evidence and prioritize new or changed works'
  python3 -m venv "$RUNNER_TEMP/figures"
  "$RUNNER_TEMP/figures/bin/python" -m pip install --disable-pip-version-check --only-binary=:all: -r scripts/integrity-images-requirements.txt
  cache="$RUNNER_TEMP/integrity-cache"
  mkdir -p "$cache"
  # Public PMC objects are verified against publisher checksums. Only derived
  # counts and findings enter source control or Pages.
  mkdir -p "$cache/articles" "$cache/pmc-meta"
  touch "$cache/articles/.ephemeral"
  (
    timeout 750 python3 scripts/integrity_fulltext.py --xml "$cache/articles" --metadata "$cache/pmc-meta" \
      --priority "$priority" --workers 16 || [[ "$?" == 124 ]]
  ) &
  articles_pid=$!
  budget=(--max-papers 200)
  requests=32
  if [[ "${DEEP:-false}" == true ]]; then
    budget=()
    requests=120
  fi
  # Network limits apply to older outstanding work. Every local record is
  # checked regardless of the number of available registry requests.
  (
    if [[ ! -f data/integrity/admission.json && "$COLLECT" == false ]]; then
      # Keep the externally verified full bibliography results for this
      # initial, unchanged snapshot. The gate checks their manifest hashes.
      exit 0
    fi
    args=(--papers "$snapshot" --data data --full --priority "$priority" --cache "$cache/refs.json"
          --previous data/integrity/references.json --output data/integrity/references.json)
    status=0
    timeout 900 python3 scripts/integrity_references.py "${args[@]}" --max-requests "$requests" || status=$?
    if [[ "$status" == 124 ]]; then
      python3 scripts/integrity_references.py "${args[@]}" --max-requests 0
    else
      exit "$status"
    fi
  ) &
  references_pid=$!
  args=(--papers "$snapshot" --data data --all --new-only --priority "$priority" --workers 16
        --previous data/integrity/images.json --output data/integrity/images.json)
  status=0
  timeout 1000 "$RUNNER_TEMP/figures/bin/python" scripts/integrity_images.py "${args[@]}" "${budget[@]}" || status=$?
  if [[ "$status" == 124 ]]; then
    "$RUNNER_TEMP/figures/bin/python" scripts/integrity_images.py "${args[@]}" --offline
  elif [[ "$status" != 0 ]]; then
    exit "$status"
  fi
  wait "$references_pid"
  wait "$articles_pid"
  stage 'Check public tables, annotation claims, figure results and code disclosure'
  public_args=(--data data --xml "$cache/articles")
  audit=data/integrity
  code_budget=(--max-requests 120)
  if [[ "${DEEP:-false}" == true ]]; then code_budget+=(--availability-only); fi
  (
    python3 scripts/integrity_supplements.py --data data --metadata "$cache/pmc-meta" \
      --cache "$RUNNER_TEMP/public-supplements" --workers 3 \
      --previous "$audit/supplements.json" --output "$audit/supplements.json"
    python3 scripts/integrity_data_checks.py "${public_args[@]}" --workers 2 \
      --previous "$audit/datachecks.json" --output "$audit/datachecks.json" --offline
  ) &
  tables_pid=$!
  (
    status=0
    code=(scripts/integrity_code_checks.py "${public_args[@]}" --previous "$audit/codechecks.json"
          --output "$audit/codechecks.json" --priority "$priority")
    GH_TOKEN="$token" timeout 640 python3 "${code[@]}" "${code_budget[@]}" || status=$?
    # An incomplete batch gets one bounded retry with the identical candidate
    # and journal. A provider quota stop never takes this path.
    if [[ "$status" == 75 ]]; then
      status=0
      GH_TOKEN="$token" timeout 240 python3 "${code[@]}" "${code_budget[@]}" || status=$?
    fi
    if [[ "$status" == 124 ]]; then
      python3 "${code[@]}" --offline
    elif [[ "$status" != 0 ]]; then exit "$status"; fi
  ) &
  code_pid=$!
  visual=(scripts/integrity_visual.py "${public_args[@]}" --metadata "$cache/pmc-meta"
          --pixel-cache "$audit/visual-pixels.jsonl" --pixel-seconds 370 --workers 12
          --previous "$audit/visual.json" --output "$audit/visual.json")
  status=0
  timeout 700 "$RUNNER_TEMP/figures/bin/python" "${visual[@]}" || status=$?
  if [[ "$status" == 124 ]]; then
    "$RUNNER_TEMP/figures/bin/python" "${visual[@]}" --offline
  elif [[ "$status" != 0 ]]; then exit "$status"; fi
  wait "$tables_pid"
  wait "$code_pid"
  stage 'Check pinned recursive trees and public source contents for new projects and paper links'
  GH_TOKEN="$token" timeout 960 python3 scripts/integrity_implementation_intake.py --data data --priority "$priority" --xml "$cache/articles"
  stage 'Independently verify empty Git histories, releases and repository identity'
  status=0
  confirm=(scripts/integrity_repository_checks.py confirm --data data --previous "$audit/codechecks.json"
    --output "$audit/confirmed-empty.json" --priority "$priority")
  GH_TOKEN="$token" timeout 240 python3 "${confirm[@]}" --max-requests 24 || status=$?
  if [[ "$status" == 124 ]]; then
    python3 "${confirm[@]}" --max-requests 0
  elif [[ "$status" != 0 ]]; then exit "$status"; fi
)

git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
export MONITOR_PREVIOUS_DATA_DIR="$GITHUB_WORKSPACE/published/data"
export MONITOR_SOURCE_REVISION

for attempt in 1 2 3; do
  if (( attempt > 1 )); then
    stage 'Refresh latest main after rejected push'
    git fetch --depth=1 origin main
    git switch --detach FETCH_HEAD
    rm -f "$RUNNER_TEMP/research-collect-exit" "$RUNNER_TEMP/research-signals-exit" "$diagnostics/signal-limits.json"
    rm -f "$monitor/dist/budget-report.json" "$monitor/dist/deployment.json"
  fi
  stage 'Install locked dependencies'
  (
    cd "$monitor"
    npm ci
    node --import tsx --input-type=module -e '
      import { SIGNALS_MAX_RECORDS, SIGNALS_ARCHIVE_MAX_BYTES, SIGNALS_MAX_BYTES } from "./lib/research-signals.ts";
      console.log(JSON.stringify({maxRecords: SIGNALS_MAX_RECORDS, maxBytes: SIGNALS_ARCHIVE_MAX_BYTES, legacyMaxBytes: SIGNALS_MAX_BYTES}));
    ' > "$diagnostics/signal-limits.json"
  )
  failed=false
  if [[ ( "$COLLECT" == true || "${DEEP:-false}" == true ) && -f "$monitor/data/integrity/verification-pass.json" ]] &&
    ! grep -q '"integrity/verification-pass.json"' "$monitor/data/integrity/admission.json"; then
    stage 'Install the verified repository cohort before collecting a new generation'
    (cd "$monitor" && node --import tsx scripts/integrity-gate.ts --apply-reviewed)
  fi
  if [[ "$COLLECT" == true ]]; then
    collect_archives
    if [[ "$(cat "$RUNNER_TEMP/research-collect-exit")" != 0 ||
          "$(cat "$RUNNER_TEMP/research-signals-exit")" != 0 ]]; then
      failed=true
    fi

  fi
  if [[ "$COLLECT" == true || "${DEEP:-false}" == true ]]; then
    screen_archives
  fi
  if [[ "$COLLECT" == false && "${DEEP:-false}" == false && -f "$monitor/data/integrity/admission.json" && -f "$monitor/data/integrity/deep-reviews.json" ]]; then
    stage 'Apply version-bound adjudications to the verified archives'
    (cd "$monitor" && node --import tsx scripts/integrity-gate.ts --apply-reviewed)
  elif [[ "$COLLECT" == true || "${DEEP:-false}" == true || ! -f "$monitor/data/integrity/admission.json" ]]; then
    # On first deployment a complete precomputed scan can be admitted only
    # when every source digest matches this checkout.
    stage 'Recompute results and reject ineligible records before admission'
    (cd "$monitor" && MONITOR_SOURCE_PRIORITY="$RUNNER_TEMP/integrity-priority.json" npm run integrity:apply)
  fi
  if [[ -f "$monitor/data/integrity/admission.json" ]]; then
    # Create a local source revision first so deployment.json describes the
    # exact archive used for analysis. Nothing is pushed before validation.
    stage 'Prepare source commit'
    git diff --cached --quiet
    git add -- "$monitor/data/papers.json" "$monitor/data/papers/" "$monitor/data/publication-updates.json" "$monitor/data/integrity/" \
               "$monitor/data/research-signals.json" "$monitor/data/research-signals/"
    node "$monitor/scripts/check-file-sizes.mjs"
    if ! git diff --cached --quiet; then
      git commit -m 'chore: refresh verified research source archives'
    fi
  fi

  MONITOR_SOURCE_REVISION="$(git rev-parse HEAD)"
  stage 'Build and verify analysis, catalogs, research atlas and resource budgets'
  (cd "$monitor" && npm run build:data)
  git diff --exit-code --quiet HEAD -- "$monitor/data"
  test -s "$monitor/dist/data/atlas-index.json"
  python3 scripts/verify_publication.py --local "$monitor/dist"
  if git push origin HEAD:main; then
    echo "collector_failed=$failed" >> "$GITHUB_OUTPUT"
    break
  fi
  if (( attempt == 3 )); then
    echo '::error::Could not push verified archives in three attempts.'
    exit 1
  fi
done

stage 'Stage verified public files'
if [[ "$(git ls-remote --exit-code origin refs/heads/main | cut -f1)" != "$MONITOR_SOURCE_REVISION" ]]; then
  echo '::error::The source revision changed. Run publication again from the latest main.'
  exit 1
fi
mkdir next
cp -a "$monitor/dist/data" next/data
cp "$monitor/dist/deployment.json" index.html next/
# Derive the read-only search index from the exact verified release. Its
# manifest pins deployment.json. No credentials or private searches enter it.
stage 'Build the verified topic search index'
(cd "$monitor" && python3 -m private_analysis.cloud_catalog --published ../../next --output ../../next/topic-index)
touch next/.nojekyll
echo "Source revision: $MONITOR_SOURCE_REVISION" >> "$GITHUB_STEP_SUMMARY"
du -sb next >> "$GITHUB_STEP_SUMMARY"
