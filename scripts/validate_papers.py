"""Check freshly exported paper snapshots before committing source changes."""
import json
import os
from datetime import datetime
from pathlib import Path


def require(condition, reason):
    if not condition:
        raise ValueError('Invalid paper collection: ' + reason)


def timestamp(value):
    require(isinstance(value, str), 'missing timestamp')
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(parsed.tzinfo is not None, 'timestamp has no timezone')
    return parsed.timestamp() * 1000


def records(snapshot):
    papers = snapshot.get('papers')
    require(isinstance(papers, list) and snapshot.get('totalStored') == len(papers), 'invalid paper list/count')
    require(all(isinstance(p, dict) and isinstance(p.get('id'), str) and p['id']
                and isinstance(p.get('title'), str) for p in papers), 'invalid paper records')
    by_id = {p['id']: p for p in papers}
    require(len(by_id) == len(papers), 'duplicate paper ID')
    return by_id


def validate(before, after, started_ms, exit_code):
    require(exit_code in (0, 1), 'unexpected exit code')
    completed_ms = timestamp(after.get('collectedAt'))
    require(completed_ms >= started_ms and completed_ms > timestamp(before.get('collectedAt')),
            'stale collection timestamp')
    previous, current = records(before), records(after)
    for key in previous.keys() - current.keys():
        # The existing merger can replace a provisional record ID with its
        # newly available DOI. Require all original provenance in that work.
        old = previous[key]
        evidence = old.get('provenance')
        require(exit_code == 0 and evidence and any(
            paper['id'].startswith('doi:') and all(entry in paper.get('provenance', []) for entry in evidence)
            for paper in current.values()
        ), f'removed saved paper ID {key}')
    if exit_code == 0:
        require(after.get('status') in ('ok', 'partial'), 'unexpected success status')
        return

    # The CLI intentionally returns 1 after recording failures for all three
    # sources. Publish only a genuinely new failure with the saved library.
    require(after.get('status') == 'error' and isinstance(after.get('error'), str)
            and after['error'].strip(), 'missing overall error status')
    require(after.get('lastSuccessfulSync') == before.get('lastSuccessfulSync'),
            'failed collection changed last successful sync')
    sources = {'Europe PMC', 'arXiv', 'medRxiv'}
    errors = after.get('errors')
    require(isinstance(errors, list) and len(errors) == 3, 'missing source errors')
    require(all(isinstance(e, dict) and isinstance(e.get('message'), str)
                and e['message'].strip() for e in errors), 'invalid source error')
    require({e.get('source') for e in errors} == sources, 'source errors are incomplete')
    runs = after.get('runs')
    require(isinstance(runs, list), 'missing source runs')
    previous_ids = {r.get('id') for r in before.get('runs', []) if isinstance(r, dict)}
    fresh = [r for r in runs if isinstance(r, dict) and timestamp(r.get('startedAt')) >= started_ms]
    require(len(fresh) == 3 and {r.get('source') for r in fresh} == sources, 'expected three fresh source runs')
    for run in fresh:
        require(isinstance(run.get('id'), str) and run['id'] and run['id'] not in previous_ids,
                'source run is not new')
        require(run.get('status') == 'error' and isinstance(run.get('error'), str)
                and run['error'].strip(), 'source run is not an error')
        require(started_ms <= timestamp(run['startedAt']) <= timestamp(run.get('completedAt')) <= completed_ms,
                'invalid source run timestamps')


if __name__ == '__main__':
    temp = Path(os.environ['RUNNER_TEMP'])
    exit_code = int((temp / 'research-collect-exit').read_text())
    validate(json.loads((temp / 'research-before-collect.json').read_bytes()),
             json.loads((temp / 'research-after-collect.json').read_bytes()),
             int((temp / 'research-collect-start-ms').read_text()),
             exit_code)
    if exit_code:
        print('::warning::All paper sources failed. Archiving fresh failure metadata with the original library.')
