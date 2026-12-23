"""Validate source-bound observations and independently confirm empty GitHub repositories.

Run "scan" with --jobs WORKLIST.json --output RECEIPTS.jsonl in a scratch directory.
Repeat the command with the same files to resume the queue. Store only derived evidence.
Run "merge" with --jobs WORKLIST.json --recent RECEIPTS.jsonl to produce an
input cache for integrity_code_checks.py --previous.
Run "confirm" only with a fresh codechecks report for the exact candidate manifests.
No user-supplied URL is fetched. Only a public repository with corroborating
GitHub ref, release and identity results can enter the confirmation map.
"""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

if __package__:
    from .integrity_code_checks import classify_repo, inventory, read_priority, repository
    from .integrity_repro import archive_rows
else:
    from integrity_code_checks import classify_repo, inventory, read_priority, repository
    from integrity_repro import archive_rows


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as handle:
        json.dump(value, handle, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        handle.write('\n')
    Path(handle.name).replace(path)


def hashes(data):
    return {
        key: hashlib.sha256((data / (name + '.json')).read_bytes()).hexdigest()
        for key, name in [('papers', 'papers'), ('signals', 'research-signals')]
    }


def utc_stamp(value):
    t = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if t.utcoffset() is None:
        raise ValueError('Missing UTC offset')
    return t.astimezone(timezone.utc)


def same_creation(actual, archived):
    try:
        return utc_stamp(actual) == utc_stamp(archived)
    except (ValueError, TypeError, AttributeError):
        return False


def proves_empty(raw, created):
    if (
        not isinstance(raw, dict)
        or not isinstance(raw.get('id'), str)
        or not raw['id']
        or not isinstance(raw.get('nameWithOwner'), str)
        or not repository(raw['nameWithOwner'])
        or not same_creation(raw.get('createdAt'), created)
        or raw.get('isPrivate') is not False
        or raw.get('isDisabled') is not False
        or raw.get('isEmpty') is not True
        or raw.get('defaultBranchRef', False) is not None
        or raw.get('latestRelease', False) is not None
    ):
        return False
    for key in ('branches', 'tags', 'releases'):
        count = (raw.get(key) or {}).get('totalCount')
        if type(count) is not int or count != 0:
            return False
    return True


def request(names, mode="confirm"):
    """Allow individual NOT_FOUND failures without interpreting them as empty."""
    fields = []
    for index, name in enumerate(names):
        if not name or repository(name) != name:
            raise ValueError('Invalid repository slug')
        owner, repo = name.split('/')
        if mode == 'confirm':
            body = (
                '{id nameWithOwner createdAt isPrivate isDisabled isEmpty '
                'defaultBranchRef{target{oid}} latestRelease{tagName} releases(first:1){totalCount} '
                'branches:refs(refPrefix:"refs/heads/",first:1){totalCount} '
                'tags:refs(refPrefix:"refs/tags/",first:1){totalCount}}'
            )
        else:
            listing = ' entries{name type}' if mode == 'tree' else ''
            body = (
                '{nameWithOwner isPrivate isDisabled isEmpty '
                'defaultBranchRef{target{oid ... on Commit{tree{oid' + listing + '}}}}}'
            )
        fields.append(f'r{index}:repository(owner:"{owner}",name:"{repo}")' + body)
    query = 'query{rateLimit{remaining limit}' + '\n'.join(fields) + '}'
    stamp = datetime.now(timezone.utc).isoformat(timespec='seconds')
    try:
        res = subprocess.run(
            ['gh', 'api', '--hostname', 'github.com', 'graphql', '--input', '-'],
            input=json.dumps({'query': query}).encode(),
            capture_output=True,
            timeout=35,
        )
        response = json.loads(res.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}, True
    errors = response.get('errors') or []
    data = response.get('data') or {}
    budget = data.get('rateLimit') or {}
    if not budget or any(not e.get('path') or e.get('type') == 'RATE_LIMITED' for e in errors):
        return {}, True
    invalid = {e['path'][0] for e in errors}
    valid = {
        name: (stamp, data[key])
        for i, name in enumerate(names)
        if (key := 'r' + str(i)) not in invalid and isinstance(data.get(key), dict)
    }
    if mode != 'confirm':
        # Only a root lookup failure indicates an unavailable repository.
        # Missing ref/entry data cannot be used to infer that project code is absent.
        missing = {e['path'][0] for e in errors if e.get('type') == 'NOT_FOUND' and len(e['path']) == 1}
        for i, name in enumerate(names):
            alias = 'r' + str(i)
            if alias in missing and not data.get(alias):
                valid[name] = (stamp, None)
    low = budget['remaining'] <= max(50, budget['limit'] // 5)
    return valid, low


def batches(names, size, workers, max_requests):
    result = {}
    calls = 0
    with ThreadPoolExecutor(workers) as pool:
        for base in range(0, min(len(names), max_requests * size), size * workers):
            chunks = [names[i : i + size] for i in range(base, min(len(names), base + size * workers), size)]
            stop = False
            for rows, low in pool.map(request, chunks[: max_requests - calls]):
                calls += 1
                stop |= low
                result.update(rows)
            if calls % 10 == 0 or stop:
                print('Confirmation queries', calls, 'responses', len(result), flush=True)
            if stop:
                return result, 0
    return result, max_requests - calls


def select_empty(catalog, previous, today):
    names = []
    for name, meta in catalog.items():
        obs = previous.get('repositories', {}).get(name)
        if (
            obs
            and obs[1] == meta[0]
            and obs[2] in ('empty', 'no-commits')
            and not meta[2]
            and 0 <= (today - date.fromisoformat(obs[0])).days < 30
        ):
            names.append(name)
    return sorted(names)


def confirmed(catalog, created, raw, aliases):
    results = {}
    for name, (stamp, value) in raw.items():
        if name not in catalog or catalog[name][2] or not proves_empty(value, created.get(name)):
            continue
        canonical = repository(value['nameWithOwner'])
        if canonical != name:
            # GitHub redirects renamed repositories. Verify the destination separately.
            other = aliases.get(canonical)
            if not other or not proves_empty(other[1], created[name]):
                continue
            if repository(other[1]['nameWithOwner']) != canonical or other[1]['id'] != value['id']:
                continue
            stamp = other[0]
        results[catalog[name][4]] = dict(
            name=name,
            stamp=stamp,
            sig=catalog[name][0],
            status='empty',
            isEmpty=True,
            head=None,
            release=False,
            canonical=canonical,
            createdAt=value['createdAt'],
            nodeId=value['id'],
            defaultBranch=None,
            branches=0,
            tags=0,
            releases=0,
        )
    return results


def rotate(names, count, hour):
    if count <= 0:
        return []
    if len(names) <= count:
        return names
    start = (hour * count) % len(names)
    return (names[start:] + names[:start])[:count]


def confirmation_queue(names, catalog, priority, size, requests, hour):
    # Leave capacity for independent canonical-name checks, including prereleases.
    # Limiting the worklist keeps the shared request counter authoritative on API failures.
    reserve = min(max(requests - 1, 0), (requests + 9) // 10)
    capacity = (requests - reserve) * size
    if not capacity:
        return []
    selected = [k for k in names if catalog[k][4] in priority]
    waiting = [k for k in names if catalog[k][4] not in priority]
    # Bound priority work when it would starve the previous backlog.
    minimum = (capacity + 9) // 10 if capacity > 1 else int(hour % 10 == 9)
    first = min(len(selected), capacity - min(minimum, len(waiting)))
    return rotate(selected, first, hour) + rotate(waiting, capacity - first, hour)


def confirm(args, previous, catalog):
    now = datetime.now(timezone.utc)
    today = now.date()
    hour = int(now.timestamp() // 3600)
    if (
        previous.get('sourceHashes') != hashes(args.data)
        or not 0 <= (today - date.fromisoformat(previous['checked'])).days <= 1
    ):
        raise ValueError('Refresh code checks before confirming empty repositories')
    candidates = select_empty(catalog, previous, today)
    names = confirmation_queue(
        candidates, catalog, read_priority(args.priority), args.batch, args.max_requests, hour
    )
    wanted = set(names)
    created = {
        k: r.get('publishedAt')
        for r in archive_rows(args.data, 'research-signals')
        if r.get('kind') == 'github' and (k := repository(r['fullName'])) in wanted
    }
    print('Candidates', len(created), flush=True)
    raw, budget = batches(names, args.batch, args.workers, args.max_requests)
    redirects = sorted(
        {
            k
            for name, (_, r) in raw.items()
            if proves_empty(r, created.get(name)) and (k := repository(r['nameWithOwner'])) != name
        }
    )
    aliases, _ = batches(rotate(redirects, budget * args.batch, hour), args.batch, args.workers, budget)
    results = confirmed(catalog, created, raw, aliases)
    print('Verified empty', len(results), 'of', len(candidates), 'including', len(aliases), 'redirect checks')
    return results


def oid(value):
    # The Git object format is per repository. Preserve the full object name.
    return (
        isinstance(value, str)
        and len(value) in (40, 64)
        and bool(re.fullmatch(r'[a-f0-9]+', value))
        and bool(value.strip('0'))
    )


def validate_receipt(row, task, now):
    """Read a compact Git receipt. Only complete affirmative signals can count as content."""
    name = row['name']
    if (
        not name
        or repository(name) != name
        or task['key'].lower() != 'github:' + name
        or row.get('sig') != task.get('sig')
        or not re.fullmatch('[0-9a-f]{16}', row['sig'])
    ):
        raise ValueError('Observation does not belong to the project version')
    stamp = utc_stamp(row['stamp'])
    if stamp > now:
        raise ValueError('Invalid future observation')
    day = stamp.date().isoformat()
    canonical = row.get('canonical')
    status = row.get('status')
    head, tree = row.get('head'), row.get('tree')
    files, code = row.get('files', 0), row.get('code', 0)

    if type(files) is not int or type(code) is not int or not 0 <= code <= files:
        raise ValueError('Invalid file counts')
    if status == 'unavailable':
        if row.get('cause') not in ('not-found', 'restricted') or files or head or tree:
            raise ValueError('Invalid unavailable observation')
    elif not canonical or canonical != repository(canonical):
        raise ValueError('Missing canonical GitHub slug')
    elif status == 'empty':
        if (
            task['release']
            or row.get('isEmpty') is not True
            or row.get('head', False) is not None
            or row.get('release') is not False
            or tree is not None
            or files
        ):
            raise ValueError('Conflicting empty repository observation')
        # A basic original receipt (metadata and branch) can inform the code cache.
        # Actual removals require a separate fresh confirmation.
        if 'nodeId' not in row:
            status = 'no-commits'
        elif not (
            row['nodeId']
            and row.get('defaultBranch', False) is None
            and all(type(row.get(k)) is int and row[k] == 0 for k in ['branches', 'tags', 'releases'])
            and utc_stamp(row['createdAt']) <= stamp
        ):
            raise ValueError('Invalid empty history proof')
    elif status == 'retain':
        if row.get('release') is True:
            status = 'release'
        elif row.get('isEmpty') is False and oid(head):
            status = 'nonempty'
        else:
            raise ValueError('Missing positive repository evidence')
    elif status == 'no-commits':
        if head is not None or tree is not None or files:
            raise ValueError('Contradictory Git evidence')
    elif status in ('source', 'indeterminate', 'docs', 'nonempty'):
        if (
            not oid(head)
            or not oid(tree)
            or len(head) != len(tree)
            or bool(files) != (status != 'nonempty')
            or bool(code) != (status == 'source')
        ):
            raise ValueError('Missing commit, tree or filename evidence')
    else:
        raise ValueError('Unknown observation status')
    return [day, row['sig'], status, code, files]


def observations(path):
    if path.suffix == '.json':
        for key, row in json.loads(path.read_bytes()).items():
            if key.lower() != 'github:' + row['name']:
                raise ValueError('Incorrect observation ID')
            yield row
    else:
        with path.open(encoding='utf-8') as source:
            for line in source:
                yield json.loads(line)


def import_observations(jobs, recent, empty, additional, previous, catalog, now):
    """Merge just this pass. Omit observations that no longer match current inputs."""
    current = {}
    for name, prior in previous['repositories'].items():
        if name not in catalog and prior[1] == 'linked':
            current[name] = prior
        elif name in catalog and prior[1] == catalog[name][0]:
            current[name] = prior
    counts = Counter()
    seen = set()
    new_empty = set()
    for kind, rows in [('recent', recent), ('empty', empty), ('additional', additional)]:
        for row in rows:
            name = row['name']
            task = jobs.get(name)
            if not task:
                raise ValueError('Receipt outside frozen worklist')
            if kind == 'additional':
                if name not in new_empty or row['status'] != 'empty':
                    raise ValueError('Unexpected supplementary confirmation')
                new_empty.remove(name)
            elif task['kind'] != kind or name in seen:
                raise ValueError('Duplicate receipt or wrong queue')
            seen.add(name)
            receipt = validate_receipt(row, task, now)
            if kind == 'recent' and receipt[2] == 'no-commits':
                new_empty.add(name)
            latest = catalog.get(name)
            if (
                not latest
                or latest[0] != task['sig']
                or latest[4] != task['key']
                or bool(latest[2]) != task['release']
            ):
                counts['staleOrRemoved'] += 1
                continue
            if name in current and current[name][0] > receipt[0]:
                counts['newerInCache'] += 1
                continue
            current[name] = receipt
            counts[kind] += 1
    if len(seen) != len(jobs):
        raise ValueError(f'Incomplete queue. {len(jobs)-len(seen)} missing responses')
    counts['additionalPending'] = len(new_empty)
    # Exclude all derived decisions, summaries and source bindings from this cache.
    # integrity_code_checks.py recomputes those against the active manifests.
    return (
        dict(version=1, cacheOnly=True, articles=previous.get('articles', {}), repositories=current),
        counts,
    )


def merge(args, previous, catalog):
    jobs = json.loads(args.jobs.read_bytes())
    result, stats = import_observations(
        jobs,
        observations(args.recent),
        observations(args.empty) if args.empty else (),
        observations(args.recent_empty) if args.recent_empty else (),
        previous,
        catalog,
        datetime.now(timezone.utc),
    )
    print('Repository cache', dict(stats))
    return result


def scan_jobs(catalog, previous, today, scope):
    """Freeze the exact worklist before issuing any live query."""
    jobs = {}
    for name, meta in sorted(catalog.items()):
        old = previous.get('repositories', {}).get(name)
        if old and old[1] == meta[0]:
            age = (today - date.fromisoformat(old[0])).days
            fresh = 0 <= age < (2 if old[2] == 'unavailable' else 30)
            if fresh and old[2] != 'unchecked':
                if scope == 'pending' or (scope == 'trees' and old[2] not in ('language', 'nonempty')):
                    continue
        jobs[name] = dict(sig=meta[0], kind='recent', release=meta[2], key=meta[4])
    return jobs


def tree_observation(name, sig, stamp, value):
    """Strip raw file listings, retaining immutable Git object IDs and aggregate counts."""
    row = dict(
        name=name,
        stamp=stamp,
        sig=sig,
        status='unavailable',
        canonical=None,
        head=None,
        tree=None,
        files=0,
        code=0,
    )
    if value is None:
        return dict(row, cause='not-found')
    if value.get('isPrivate') is not False or value.get('isDisabled') is not False:
        return dict(row, cause='restricted')
    if not isinstance(value.get('nameWithOwner'), str):
        return None
    row['canonical'] = repository(value['nameWithOwner'])
    if not row['canonical']:
        return None
    branch = value.get('defaultBranchRef')
    if value.get('isEmpty') is True and 'defaultBranchRef' in value and branch is None:
        return dict(row, status='no-commits')
    target = (branch or {}).get('target') or {}
    tree = target.get('tree') or {}
    ids = [target.get('oid'), tree.get('oid')]
    if value.get('isEmpty') is not False or not all(map(oid, ids)) or len(ids[0]) != len(ids[1]):
        return None
    row.update(head=ids[0], tree=ids[1], status='nonempty')
    entries = tree.get('entries')
    if isinstance(entries, list) and entries:
        status, code, count = classify_repo({'object': tree}, True)
        row.update(status=status, code=code, files=count)
    return row


def scan_batch(names, jobs, listing=True):
    valid, low = request(names, 'tree' if listing else 'ids')
    rows = []
    for name, (stamp, value) in valid.items():
        row = tree_observation(name, jobs[name]['sig'], stamp, value)
        if row:
            validate_receipt(row, jobs[name], datetime.now(timezone.utc))
            rows.append(row)
    return rows, low


def resume(path, jobs):
    """A malformed or incomplete line is rejected unless interrupted mid-write at EOF."""
    done = set()
    if not path.exists():
        return done
    with path.open('rb+') as handle:
        while True:
            offset = handle.tell()
            line = handle.readline()
            if not line:
                break
            if not line.endswith(b'\n'):
                if not done and not line.startswith(b'{"name":"'):
                    raise ValueError('Refusing to truncate an unrecognized journal')
                handle.truncate(offset)
                break
            row = json.loads(line)
            name = row['name']
            if name in done or name not in jobs or jobs[name]['kind'] != 'recent':
                raise ValueError('Duplicate or unscheduled receipt')
            validate_receipt(row, jobs[name], datetime.now(timezone.utc))
            done.add(name)
    return done


def scan(args, previous, catalog):
    """Resume public tree queries. Only merge can promote a completed worklist to a cache."""
    if args.jobs.exists():
        jobs = json.loads(args.jobs.read_bytes())
    else:
        if args.output.exists():
            raise ValueError('A preexisting journal requires its frozen worklist')
        jobs = scan_jobs(catalog, previous, datetime.now(timezone.utc).date(), args.scope)
        write_json(args.jobs, jobs)
    target = {k for k, v in jobs.items() if v['kind'] == 'recent'}
    done = resume(args.output, jobs)
    eligible = {
        name
        for name in target
        if name in catalog and catalog[name][0] == jobs[name]['sig'] and catalog[name][4] == jobs[name]['key']
    }
    if target - (eligible | done):
        raise ValueError('Unobserved projects changed. Use a fresh worklist.')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    calls = 0
    low = False
    print('Tree queue', len(target), 'resumed', len(done), flush=True)
    with args.output.open('a', encoding='utf-8') as out, ThreadPoolExecutor(args.workers) as pool:
        # Retry isolated failures in smaller batches. A ref-only fallback is labeled nonempty.
        for size, listing in [(args.batch, True), (min(args.batch, 16), True), (min(args.batch, 8), False)]:
            if low or calls >= args.max_requests:
                break
            todo = sorted(target - done)[: size * (args.max_requests - calls)]
            for base in range(0, len(todo), size * args.workers):
                futures = [
                    pool.submit(scan_batch, todo[i : i + size], jobs, listing)
                    for i in range(base, min(base + size * args.workers, len(todo)), size)
                ]
                for task in futures:
                    calls += 1
                    rows, stop = task.result()
                    low |= stop
                    for row in rows:
                        done.add(row['name'])
                        out.write(json.dumps(row, separators=(',', ':')) + '\n')
                    out.flush()
                if calls % 10 == 0 or low:
                    print('Git requests', calls, 'project responses', len(done), flush=True)
                if low:
                    break
    print('Tree queue complete', len(done), 'of', len(target), 'remaining', len(target - done))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=['confirm', 'merge', 'scan'])
    p.add_argument('--data', type=Path, default=Path('data'))
    p.add_argument('--previous', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument(
        '--scope',
        choices=['pending', 'trees', 'all'],
        default='pending',
        help='scan only, defaults to stale/unchecked reports. trees also refreshes nonempty and '
        'language-only records and all includes every catalog repository',
    )
    p.add_argument('--priority', type=Path, help='JSON list of new or changed record IDs to confirm first')
    p.add_argument('--batch', type=int, default=32)
    p.add_argument('--workers', type=int, default=2)
    p.add_argument('--max-requests', type=int, default=120)
    for name in ['jobs', 'recent', 'empty', 'recent-empty']:
        p.add_argument('--' + name, type=Path)
    a = p.parse_args()
    if not 1 <= a.batch <= 64 or not 1 <= a.workers <= 8 or not 0 <= a.max_requests <= 2500:
        p.error('Invalid GitHub request budget')
    if a.mode == 'merge' and not (a.jobs and a.recent):
        p.error('Required for merge: --jobs, --recent')
    if a.mode == 'scan' and (
        not a.jobs
        or a.output.suffix != '.jsonl'
        or a.jobs.suffix != '.json'
        or a.jobs.resolve().is_relative_to(a.data.resolve())
        or a.jobs.resolve() == a.previous.resolve()
    ):
        p.error('Provide a separate --jobs WORKLIST.json and --output RECEIPTS.jsonl outside data')
    dest = a.output.resolve()
    if any(
        f and dest == f.resolve() for f in (a.previous, a.jobs, a.recent, a.empty, a.recent_empty, a.priority)
    ) or (
        dest.is_relative_to(a.data.resolve())
        and (a.mode != 'confirm' or dest != (a.data / 'integrity/confirmed-empty.json').resolve())
    ):
        p.error('Will not replace source data or the prior report')
    before = hashes(a.data)
    previous = json.loads(a.previous.read_bytes())
    if previous.get('version') != 1:
        raise ValueError('Expected codechecks v1')
    catalog = inventory(a.data)
    if a.mode == 'scan':
        scan(a, previous, catalog)
        if hashes(a.data) != before:
            raise ValueError('Archive changed during scan. Check individual source bindings before merge.')
        return
    result = confirm(a, previous, catalog) if a.mode == 'confirm' else merge(a, previous, catalog)
    if before != hashes(a.data):
        raise ValueError('Catalog changed during checks')
    write_json(a.output, result)


if __name__ == '__main__':
    main()
