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
  if [[ "$COLLECT" == true ]]; then
    collect_archives
    if [[ "$(cat "$RUNNER_TEMP/research-collect-exit")" != 0 ||
          "$(cat "$RUNNER_TEMP/research-signals-exit")" != 0 ]]; then
      failed=true
    fi

    # Create a local source revision first so deployment.json describes the
    # exact archive used for analysis. Nothing is pushed before validation.
    stage 'Prepare source commit'
    git diff --cached --quiet
    git add -- "$monitor/data/papers.json" "$monitor/data/papers/" \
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
  if [[ "$COLLECT" == false ]] || git push origin HEAD:main; then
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
touch next/.nojekyll
echo "Source revision: $MONITOR_SOURCE_REVISION" >> "$GITHUB_STEP_SUMMARY"
du -sb next >> "$GITHUB_STEP_SUMMARY"
