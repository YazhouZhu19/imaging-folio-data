"""Run source checks before publication of any changed catalog project or paper.

Public, read-only lookups. Temporary query failures stop this admission.
Unavailable projects, restricted materials and uncertain code remain reviewable.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import tempfile
import time

if __package__:
    from . import integrity_recursive_trees as git, integrity_source_review as rules
else:
    import integrity_recursive_trees as git, integrity_source_review as rules

code, src = rules.code, rules.analyzer


def query(names):
    if not names:
        return {}
    fields = []
    for i, name in enumerate(names):
        rules.need(bool(name) and code.repository(name) == name, 'Invalid GitHub project')
        owner, repo = name.split('/')
        fields.append(
            f'r{i}:repository(owner:"{owner}",name:"{repo}")'
            + '{id nameWithOwner isPrivate isDisabled createdAt isEmpty '
            'defaultBranchRef{target{oid ... on Commit{tree{oid}}}} '
            'branches:refs(refPrefix:"refs/heads/",first:1){totalCount} '
            'tags:refs(refPrefix:"refs/tags/",first:1){totalCount} releases(first:1){totalCount}}'
        )
    raw = json.dumps(dict(query='query{rateLimit{remaining limit} ' + ' '.join(fields) + '}')).encode()
    reply = subprocess.run(
        ['gh', 'api', '--hostname', 'github.com', 'graphql', '--input', '-'],
        input=raw,
        capture_output=True,
        timeout=45,
    )
    response = json.loads(reply.stdout)
    errors = response.get('errors') or []
    data = response.get('data') or {}
    rules.need(
        data.get('rateLimit')
        and not any(not e.get('path') or e.get('type') == 'RATE_LIMITED' for e in errors),
        'GitHub could not finish the source lookup',
    )
    result = {}
    for i, name in enumerate(names):
        key = f'r{i}'
        failures = [e for e in errors if e['path'][0] == key]
        v = data.get(key)
        if (
            not v
            and len(failures) == 1
            and failures[0].get('type') == 'NOT_FOUND'
            and failures[0]['path'] == [key]
        ):
            result[name] = dict(
                name=name, canonical=name, head=None, tree=None, public=False, stamp=src.utc()
            )
            continue
        if not v or failures:
            continue
        if v.get('isPrivate') or v.get('isDisabled'):
            result[name] = dict(
                name=name, canonical=name, head=None, tree=None, public=False, stamp=src.utc()
            )
            continue
        if v.get('isPrivate') is not False or v.get('isDisabled') is not False:
            continue
        canonical = code.repository(v['nameWithOwner'])
        target = (v.get('defaultBranchRef') or {}).get('target') or {}
        head, tree = target.get('oid'), (target.get('tree') or {}).get('oid')
        if not canonical or type(v.get('isEmpty')) != bool:
            continue
        if not v['isEmpty'] and (not rules.oid(head) or not rules.oid(tree)):
            continue
        counts = {x: v[x]['totalCount'] for x in ('branches', 'tags', 'releases')}
        if not all(type(n) == int and n >= 0 for n in counts.values()):
            continue
        result[name] = dict(
            name=name,
            canonical=canonical,
            head=head,
            tree=tree,
            nodeId=v['id'],
            createdAt=v['createdAt'],
            isEmpty=v['isEmpty'],
            public=True,
            stamp=src.utc(),
            **counts,
        )
    return result


def lookup(names):
    results = {}
    for width in (30, 8, 1):
        todo = sorted(set(names) - results.keys())
        if not todo:
            break
        for offset in range(0, len(todo), width):
            results.update(query(todo[offset : offset + width]))
    rules.need(len(results) == len(set(names)), 'Incomplete GitHub source responses')
    return results


def paper_repositories(row, cache, xml=None):
    """Check explicit GitHub links even for papers outside the algorithm heuristic."""
    key = row['id']
    prior = cache.get('articles', {}).get(key)
    info = code.disclosure(row, xml, prior)
    names = set(info[3])
    names.update(
        code.links(
            ' '.join(
                str(row.get(k) or '') for k in ('title', 'abstract', 'originalAbstract', 'url', 'relatedUrls')
            )
        )
    )
    pmc = row.get('pmcid') or ''
    file = xml / (pmc + '.xml') if xml and code.PMCID.fullmatch(pmc) else None
    if file and file.is_file():
        try:
            _, blocks, _ = code.jats(file, row)
        except (OSError, ValueError, code.ET.ParseError):
            blocks = []
        for block in blocks:
            names.update(code.links(block))
    inferred = cache.get('inferred', {}).get(key, {}).get('repository')
    if inferred and code.repository(inferred) == inferred:
        names.add(inferred)
    return sorted(names)


def api_inventory(record):
    """Recovery for hosts that block anonymous Git transport. Verify every returned subtree."""
    slug, root = record['canonical'], record['tree']
    rules.need(slug and code.repository(slug) == slug and rules.oid(root), 'Unsafe GitHub path')
    cmd = ['gh', 'api', '--hostname', 'github.com', f'repos/{slug}/git/trees/{root}?recursive=1']
    raw = subprocess.run(cmd, capture_output=True, timeout=60, check=True).stdout
    rules.need(len(raw) < 48 * 1024 * 1024, 'Large Git tree response')
    value = json.loads(raw)
    rules.need(value['sha'] == root and value['truncated'] is False, 'Incomplete recursive Git response')
    keys = {'': root}
    children = {'': []}
    for obj in value['tree']:
        path = obj['path']
        rules.need(
            isinstance(path, str) and not path.startswith('/') and len(path) <= 4096, 'Invalid Git path'
        )
        parent, _, name = path.rpartition('/')
        rules.need(git.valid_entry_name(name), 'Invalid child name')
        children.setdefault(parent, []).append(
            dict(mode=int(obj['mode'], 8), name=name, oid=obj['sha'], size=obj.get('size'), type=obj['type'])
        )
        if obj['type'] == 'tree':
            keys[path] = obj['sha']
            children.setdefault(path, [])
    rules.need(set(keys) == set(children), 'Unlinked Git tree entries')
    cache = {}
    for path, items in children.items():
        items.sort(key=lambda v: (v['name'] + ('/' if v['type'] == 'tree' else '')).encode())
        git.validate_tree(keys[path], items)
        cache[keys[path]] = items
    result, missing = git.inventory(record, cache)
    rules.need(not missing, 'Missing subtrees')
    result['method'] = 'api-recursive'
    return result


def inspect(record, reader):
    if not record['public'] or record.get('isEmpty'):
        result = rules.slim(record)
        if not record['public']:
            result.update(
                state='unavailable', detail='No public repository access at intake. Contents unknown.'
            )
        else:
            result.update(
                state='inconclusive',
                detail='No Git history. The separate empty repository check determines eligibility.',
            )
        return record['name'], (None, None, result)
    for retry in range(3):
        tree = git.inspect_tree(record)
        if tree.get('reason') not in ('http-500', 'http-502', 'http-503', 'http-504', 'transport'):
            break
        if retry < 2:
            time.sleep(2**retry)
    if tree.get('retryAfter'):
        raise RuntimeError('GitHub requested a pause. Keep the previous edition.')
    if not tree.get('trees') or tree.get('missing'):
        tree = api_inventory(record)
    result = src.inspect_tree(tree, reader)
    if not result['found'] and any(
        r.get('error')
        in ('transport', 'content-mismatch', 'http-429', 'http-500', 'http-502', 'http-503', 'http-504')
        for r in result['inspected']
    ):
        raise RuntimeError('Unfinished source reads for ' + record['name'])
    return record['name'], (tree, result, None)


def review_batch(batch, incoming, reader, threads):
    """Keep at most one worker batch of unabridged tree manifests in memory."""
    with ThreadPoolExecutor(max_workers=threads) as pool:
        results = dict(pool.map(lambda item: inspect(item, reader), batch))
    # A second independent request is necessary before withholding a project.
    fresh = lookup(
        [
            name
            for name, (tree, content, _) in results.items()
            if name in incoming and tree and tree['complete'] and not content['found']
        ]
    )
    output = {}
    for record in batch:
        name = record['name']
        tree, content, absence = results.pop(name)
        release = fresh.get(name)
        if release and release.get('nodeId') != record.get('nodeId'):
            release = None
        output[name] = absence or rules.result_for(tree, content, incoming.get(name), release)
    return output


def run(data, priority, threads, xml=None):
    base = data / 'integrity'
    hashes = rules.input_hashes(data)
    current = json.loads((base / 'codechecks.json').read_bytes())
    rules.need(current['sourceHashes'] == hashes, 'Stale code disclosure input')
    path = base / 'implementation-live.json'
    history = json.loads(path.read_bytes())
    projects = history['projects']
    papers = history['papers']
    withheld = history.get('withheld', {})
    incoming = {
        r['id'][7:]: r
        for r in code.archive_rows(data, 'research-signals')
        if r.get('kind') == 'github' and r['id'] in priority
    }
    links = {
        r['id']: paper_repositories(r, current, xml)
        for r in code.archive_rows(data, 'papers')
        if r['id'] in priority
    }
    rules.need(
        set(priority) == {'github:' + n for n in incoming} | set(links), 'Unmatched incoming source ID'
    )
    names = set(incoming) | {name for group in links.values() for name in group}
    records = lookup(names)
    for name, record in records.items():
        record['sig'] = current['repositories'][name][1] if name in incoming else 'linked'
        record['status'] = 'direct'
    reader = src.Reader(0.09)
    output = {}
    ordered = list(records.values())
    for offset in range(0, len(ordered), threads):
        output.update(review_batch(ordered[offset : offset + threads], incoming, reader, threads))
    for name, note in output.items():
        if name in incoming:
            prior = projects.get(name)
            if prior and prior['state'] == 'no-implementation':
                withheld[name] = prior
            if note['state'] in ('no-implementation', 'implementation'):
                withheld.pop(name, None)
            projects[name] = note
    for key, targets in links.items():
        papers[key] = [
            {
                k: output[name][k]
                for k in ('name', 'state', 'head', 'canonical', 'detail', 'stamp', 'path', 'exampleHead')
            }
            for name in targets
        ]
    rules.need(rules.input_hashes(data) == hashes, 'Archive changed during source review')
    live = dict(
        version=1,
        sourceHashes=hashes,
        projects=projects,
        papers=papers,
        withheld=withheld,
        required=sorted(priority),
        checked=sorted(['github:' + key for key in incoming] + list(links)),
    )
    with tempfile.NamedTemporaryFile(dir=base, delete=False) as tmp:
        tmp.write(rules.encode(live))
    Path(tmp.name).replace(path)
    print(
        'Recursive admission checked',
        len(incoming),
        'projects and',
        len(links),
        'papers across',
        len(names),
        'addresses',
    )


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--data', type=Path, default=Path('data'))
    cli.add_argument('--priority', type=Path, required=True)
    cli.add_argument('--xml', type=Path)
    cli.add_argument('--workers', type=int, default=5, choices=range(1, 9))
    args = cli.parse_args()
    run(args.data, code.read_priority(args.priority), args.workers, args.xml)
