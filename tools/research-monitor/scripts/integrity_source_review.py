"""Summarize verified Git trees and content evidence for the catalog.

Only positive implementation evidence can short-circuit the content search.
Automatic absence decisions require explicit project intent, current identity,
an exhaustive small inventory and independent distribution checks.
"""

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

if __package__:
    from . import integrity_implementation as analyzer, integrity_code_checks as code
    from .integrity_directory import digest, encode, need, input_hashes, fresh
    from .integrity_repository_checks import oid, repository, same_creation
else:
    import integrity_implementation as analyzer, integrity_code_checks as code
    from integrity_directory import digest, encode, need, input_hashes, fresh
    from integrity_repository_checks import oid, repository, same_creation

SOFTWARE = re.compile(
    r'\b(?:software|implementation|classifier|pipeline|detector|application|toolkit|source code|model training|[a-z]+[- ]segmentation|deep learning model|neural network|web app|python package)\b',
    re.I,
)
RESOURCES = re.compile(
    r'\b(?:paper list|tutorials?|reading list|curated|awesome|literature|slides?|bibliography|dataset collection|dataset only|survey|workshop|course|documentation|resource list|webpage|project page|website|supplementary materials?|data repository|data release|notes|challenge leaderboard|benchmark results|instructions only|teaching|redirect)\b',
    re.I,
)
VENDORED = re.compile(
    r'(^|/)(?:node_modules|\.?venv|\.?env|dist-packages|(?:[\w.-]+\.dist-info)|vendors?|third.party|site-packages|Pods|\.git|lib/python\d\.\d+)(/|$)',
    re.I,
)
AUXILIARY = re.compile(
    r'(^|/)(?:licen[cs]e|copyright|changelog|notice|citation|security|authors|requirements|contributing)(?:\.|$)|(^|/)\.(?:gitignore|gitattributes|dockerignore)$',
    re.I,
)
EMPTY_KINDS = {'stub', 'document', 'promise'}
BLOCKERS = (
    'submodules',
    'symlinks',
    'packages',
    'binaries',
    'lfsCandidates',
    'unknown',
    'dropped',
    'missing',
)


def structured(lines):
    records = {}
    for v in lines:
        name = v['name']
        need(name and repository(name) == name and name not in records, 'Repeated or invalid project')
        records[name] = v
    return records


def stream(path):
    with path.open() as f:
        for line in f:
            yield json.loads(line)


def slim(row):
    return dict(
        name=row['name'],
        stamp=row['stamp'],
        sig=row['sig'],
        head=row.get('head'),
        tree=row.get('tree'),
        canonical=row.get('canonical') or row['name'],
        complete=False,
        blobs=0,
        source=0,
        read=0,
        meaningful=0,
        path=None,
        oid=None,
        exampleHead=None,
        detail='',
        state='partial',
        objects=[],
    )


def inaccessible(row, access):
    result = slim(row)
    need(
        access['name'] == row['name']
        and access['graphQL'] == 'NOT_FOUND'
        and access['http'] == 404
        and fresh(access['stamp'])
        and fresh(access['queryAt']),
        'Access check incomplete',
    )
    result.update(
        state='unavailable',
        stamp=access['stamp'],
        access=access,
        detail='GitHub repeated NOT_FOUND on the repository query and HTTP 404 on an independent API read. Public contents could not be assessed. Kept under review.',
    )
    return result


def same_target(record, tree):
    return bool(
        record
        and record.get('head') == tree['head']
        and record.get('tree') == tree['tree']
        and record['name'] == tree['name']
        and record['canonical'] == tree['canonical']
    )


def distribution(tree, project, release):
    if (
        not same_target(release, tree)
        or not project
        or project.get('releaseUrl')
        or release.get('public') is not True
        or not release.get('nodeId')
        or not same_creation(release.get('createdAt'), project.get('publishedAt'))
        or not fresh(release['stamp'])
        or release.get('isEmpty') is not False
        or [release.get(x) for x in ('branches', 'tags', 'releases')] != [1, 0, 0]
    ):
        return None
    return {
        key: release[key]
        for key in (
            'canonical',
            'nodeId',
            'createdAt',
            'head',
            'tree',
            'stamp',
            'branches',
            'tags',
            'releases',
            'public',
        )
    }


def negative(tree, project, release, notes, manual):
    proof = distribution(tree, project, release)
    if not proof or not tree['complete'] or any(tree.get(k) for k in BLOCKERS if k != 'unknown'):
        return None
    if tree.get('unknown') and not manual:
        return None
    observed = {v['path']: v for v in notes}
    if not observed or any(
        v['kind'] in ('logic', 'unreadable', 'missing', 'snippet', 'material') for v in notes
    ):
        return None
    for path, ident in tree['files']:
        if path in observed:
            continue
        if AUXILIARY.search(path) and not analyzer.source(path):
            continue
        return None
    description = ' '.join([project.get(k) or '' for k in ('title', 'summary', 'readmeExcerpt')])
    if manual:
        need(
            manual['head'] == tree['head']
            and manual['tree'] == tree['tree']
            and manual['name'] == tree['name']
            and len(manual['detail']) >= 30
            and manual['links']
            and all(url.startswith('https://github.com/') for url in manual['links']),
            'Invalid pinned absence review',
        )
        proof.update(scope='reviewed', links=manual['links'])
    else:
        if (
            not SOFTWARE.search(description)
            or RESOURCES.search(description)
            or analyzer.OUTSIDE.search(description)
            or tree.get('media')
            or any(v['kind'] not in EMPTY_KINDS for v in notes)
            or not any(v['kind'] in ('stub', 'promise') for v in notes)
            or any(v['role'] == 'support' for v in notes)
        ):
            return None
        proof.update(scope='automatic', links=[])
    proof.update(exhaustive=True)
    return proof


def result_for(tree, content, project=None, release=None, manual=None, case=None):
    name = tree['name']
    need(
        same_target(content, tree) and oid(tree['head']) and oid(tree['tree']),
        'Content does not match pinned tree',
    )
    verified = {p: k for p, k in tree['files']}
    verified.update({p: k for p, k, _ in tree.get('archives', [])})
    # Preserve the file and its digest when a later pass identifies it as
    # installation code. It cannot prove a working implementation by itself.
    inspected = []
    for item in content['inspected']:
        role = analyzer.role(item['path'])
        if item['kind'] == 'logic' and role in ('support', 'dependency'):
            item = dict(item, role=role, kind=role)
        inspected.append(item)
    ok = [v for v in inspected if not v.get('error')]
    need(
        all(
            verified.get(v['path']) == v['oid']
            and oid(v['oid'])
            and re.fullmatch('[0-9a-f]{64}', v['sha256'])
            and v['bytes'] >= 0
            for v in ok
        )
        and len({v['path'] for v in ok}) == len(ok),
        'Unexpected or unverified blob',
    )
    strong = [
        v
        for v in ok
        if v['kind'] == 'logic'
        and analyzer.role(v['path']) not in ('dependency', 'support')
        and not VENDORED.search(v['path'])
    ]
    example = next(iter(strong or ok), None)
    row = slim(tree)
    row.update(
        stamp=content['stamp'],
        complete=tree.get('treeComplete', tree['complete']),
        blobs=tree['blobs'],
        source=max(tree['source'], sum(1 for p in ok if analyzer.source(p['path']))),
        read=len(ok),
        meaningful=len(strong),
        trees=tree['trees'],
        targeted=content['targeted'],
        omitted=tree.get('dropped', 0),
        method=tree.get('method', 'git-v2'),
        objects=[[v['path'], v['oid'], v['sha256'], v['bytes'], v['kind']] for v in ok],
    )
    if example:
        row.update(path=example['path'], oid=example['oid'])
    if case:
        need(
            same_target(case, tree)
            and fresh(case['checked'])
            and case.get('exampleHead')
            and oid(case['exampleBlob'])
            and oid(case['exampleHead'])
            and case['exampleBytes'] > 0
            and re.fullmatch('[a-f0-9]{64}', case['exampleSha256'])
            and case['state'] in ('implementation', 'no-implementation')
            and len(case['detail']) > 30,
            'Unpinned manual source check',
        )
        row.update(
            path=case['examplePath'],
            oid=case['exampleBlob'],
            exampleHead=case['exampleHead'],
            stamp=case['checked'],
        )
        if case['exampleHead'] == tree['head']:
            need(verified.get(row['path']) == row['oid'], 'Unexpected witness in default tree')
        if not any(
            v[0] == row['path'] and v[1] == row['oid'] and v[2] == case['exampleSha256']
            for v in row['objects']
        ):
            row['objects'].append(
                [row['path'], row['oid'], case['exampleSha256'], case['exampleBytes'], 'manual']
            )
            row['read'] += 1
        if case['state'] == 'implementation':
            row.update(state='implementation', meaningful=max(1, len(strong)), detail=case['detail'])
            links = case.get('links', [])
            need(all(v.startswith('https://github.com/') for v in links), 'Invalid project evidence link')
            if links:
                row['supportingLinks'] = links
            if case.get('concern') is True:
                row['concern'] = True
            return row
        manual = case
    if strong:
        row.update(
            state='implementation',
            detail=example['info']
            + '. Static evidence of executable logic. Runtime and model performance unverified.',
        )
        if not row['complete']:
            row['detail'] += ' Some directories could not be verified.'
        elif tree.get('dropped'):
            row['detail'] += ' Candidate files prioritized in a large tree.'
        return row
    proof = negative(tree, project, release, inspected, manual)
    if proof:
        row.update(
            state='no-implementation',
            proof=proof,
            stamp=proof['stamp'],
            detail=(
                manual['detail']
                if manual
                else 'The project describes software. Its complete tree contains only documentation, placeholder or empty source files. No implementation is present on the sole branch, in tags or in public releases.'
            ),
        )
        return row
    if manual:
        raise ValueError('Could not corroborate removal for ' + name)
    blocked = sorted(k for k in BLOCKERS if tree.get(k))
    errors = Counter(v['error'] for v in content['inspected'] if v.get('error'))
    roles = Counter(v['kind'] for v in ok)
    more = content['targeted'] > len(content['inspected'])
    if not row['complete'] or errors or more or tree.get('dropped'):
        row['state'] = 'partial'
        parts = []
        if not row['complete']:
            parts.append('incomplete tree')
        if errors:
            parts.append(str(sum(errors.values())) + ' file(s) unreadable or above the size limit')
        if more or tree.get('dropped'):
            parts.append('unread candidates')
        row['detail'] = 'Partial check with ' + ', '.join(parts) + '. No exclusion.'
    elif roles['support'] or roles['dependency']:
        row.update(
            state='materials',
            detail='The executable logic found is confined to setup, support files or dependencies. An independent project implementation remains unverified.',
        )
    elif not tree.get('source') and (
        tree['media'] or roles['material'] or RESOURCES.search(name.replace('-', ' '))
    ):
        row.update(
            state='materials',
            detail='Supporting materials found. A software implementation could not be established. Resource collections may intentionally omit code.',
        )
    else:
        row.update(
            state='inconclusive', detail='No conclusive implementation evidence from the inspected files.'
        )
    if ok:
        row['detail'] += ' ' + ', '.join(f'{k} {v}' for k, v in sorted(roles.items())) + '.'
    if blocked:
        row['detail'] += ' Other evidence to review includes ' + ', '.join(blocked) + '.'
    if release and same_target(release, tree) and release.get('public'):
        row[
            'detail'
        ] += f" GitHub lists {release['branches']} branch(es), {release['tags']} tag(s), {release['releases']} release(s)."
    if row.get('path') and example:
        row['detail'] += ' ' + example['info'] + '.'
    return row


def supplement(tree, witness, extras):
    """Bind additional reviewed files to their tree. Empty Git blobs are verifiable locally."""
    if not extras and not tree.get('unknown'):
        return witness
    inspected = {x['path']: x for x in witness['inspected']}
    blank = {analyzer.git_hash(b, '0' * 40): b for b in (b'', b'\n', b'\r\n')}
    for path, ident in tree['files']:
        if ident in blank and path not in inspected:
            inspected[path] = dict(
                path=path,
                oid=ident,
                bytes=len(blank[ident]),
                role=analyzer.role(path),
                kind='stub',
                sha256=hashlib.sha256(blank[ident]).hexdigest(),
                info='Verified blank Git blob',
            )
    for note in extras:
        need(
            same_target(note, tree) and note['exampleHead'] == tree['head'] and fresh(note['checked']),
            'Supplement does not match the default revision',
        )
        path = note['examplePath']
        if path in inspected and not inspected[path].get('error'):
            need(inspected[path]['sha256'] == note['exampleSha256'], 'Conflicting source observations')
            continue
        inspected[path] = dict(
            path=path,
            oid=note['exampleBlob'],
            bytes=note['exampleBytes'],
            sha256=note['exampleSha256'],
            role=analyzer.role(path),
            kind=note['kind'],
            info=note['info'],
        )
    return dict(witness, inspected=list(inspected.values()))


def add_context(tree, notes, context):
    """Bind independent, line-specific reviews. These cannot independently remove an entry."""
    need(
        context['name'] == tree['name'] and context['head'] == tree['head'] and context['verifiedObjects'],
        'Unmatched source context',
    )
    paths = dict(tree['files'])
    links = []
    for v in context['verifiedObjects']:
        need(
            paths.get(v['path']) == v['oid']
            and re.fullmatch('[a-f0-9]{64}', v['sha256'])
            and v['links']
            and all(
                link.startswith('https://github.com/') and '/blob/' + tree['head'] + '/' in link
                for link in v['links']
            ),
            'Invalid source review citation',
        )
        links.extend(v['links'])
        if not any(o[0] == v['path'] and o[1] == v['oid'] and o[2] == v['sha256'] for o in notes['objects']):
            need(notes['state'] != 'no-implementation', 'Unreviewed file affected a removal')
            notes['objects'].append([v['path'], v['oid'], v['sha256'], v['bytes'], 'context'])
            notes['read'] += 1
    notes['supportingLinks'] = list(dict.fromkeys(notes.get('supportingLinks', []) + links))
    notes['detail'] += ' ' + context['finding']
    if context.get('concern') is True:
        notes['concern'] = True


def prepare(
    data, trees, blobs, more, access, releases, manual, docs, quality, positives, extras, visibility, context
):
    root = data / 'integrity'
    before = input_hashes(data)
    bound = json.loads((root / 'admission.json').read_bytes())['binding']
    need(before == bound['source'], 'Preserve the previously admitted cohort')
    original = (root / 'repository-pass.json').read_bytes()
    need(
        digest(original) == bound['hashes']['integrity/repository-pass.json'],
        'Prior repository manifest mismatch',
    )
    baseline = {}
    for chunk in json.loads(original)['shards']:
        raw = (root / 'repository-pass' / chunk['path']).read_bytes()
        need(digest(raw) == chunk['sha256'], 'Prior repository slice mismatch')
        for name, stamp, state, head, tree, _, _, redirect, sig in json.loads(raw):
            if state in ('indeterminate', 'docs', 'unavailable'):
                baseline[name] = dict(
                    name=name,
                    stamp=stamp,
                    state=state,
                    head=head,
                    tree=tree,
                    canonical=redirect or name,
                    sig=sig,
                )
    need(
        Counter(r['state'] for r in baseline.values())
        == {'indeterminate': 33617, 'docs': 8, 'unavailable': 881},
        'Unexpected prior scope',
    )
    direct = structured(stream(access))
    visible = structured(stream(visibility))
    secondary = json.loads(context.read_bytes())
    need(fresh(secondary['checked']), 'Expired secondary checks')
    contexts = structured(secondary['cases'])
    seen = structured(stream(blobs))
    further = structured(stream(more))
    further.update(structured(stream(quality)))
    extras_by_name = {}
    for item in stream(extras):
        extras_by_name.setdefault(item['name'], []).append(item)
    distribution_checks = structured(stream(releases))
    reviewed = structured(stream(manual)) if manual and manual.is_file() else {}
    special = structured(json.loads(docs.read_bytes()))
    need(set(special) == {k for k, r in baseline.items() if r['state'] == 'docs'}, 'Unmatched document cases')
    additional = structured(stream(positives))
    need(
        not special.keys() & additional.keys()
        and all(r['state'] == 'implementation' for r in additional.values()),
        'Conflicting document checks',
    )
    special.update(additional)
    names = {k for k, r in baseline.items() if r['state'] != 'unavailable'}
    need(
        set(seen) == names == set(visible)
        and set(direct) == set(baseline) - names
        and further.keys() <= names
        and reviewed.keys() <= names
        and distribution_checks.keys() <= names
        and special.keys() <= names
        and extras_by_name.keys() <= names
        and contexts.keys() <= names
        and not reviewed.keys() & special.keys(),
        'Exact source inventory required',
    )
    projects = {
        x['id'][7:]: x
        for x in code.archive_rows(data, 'research-signals')
        if x.get('kind') == 'github' and x['id'][7:] in names
    }
    results = {k: inaccessible(baseline[k], v) for k, v in direct.items()}
    for r in stream(trees):
        key = r['name']
        need(
            key in names
            and key not in results
            and same_target(baseline[key], r)
            and same_target(visible[key], r)
            and r['sig'] == baseline[key]['sig'] == visible[key]['sig']
            and fresh(visible[key]['stamp'])
            and fresh(r['stamp']),
            'Incorrect pinned commit for ' + key,
        )
        witness = further.get(key, seen[key])
        if key in reviewed or key in extras_by_name:
            witness = supplement(r, witness, extras_by_name.get(key, []))
        notes = result_for(
            r, witness, projects.get(key), distribution_checks.get(key), reviewed.get(key), special.get(key)
        )
        notes.update(visibility={k: visible[key][k] for k in ('method', 'stamp')})
        if key in contexts:
            add_context(r, notes, contexts[key])
        need(fresh(notes['stamp']), 'Expired inspection')
        if key in reviewed or key in special:
            need(
                notes['state'] == (special[key]['state'] if key in special else 'no-implementation'),
                'Conflicting final source review for ' + key,
            )
        results[key] = notes
    need(set(results) == set(baseline) and before == input_hashes(data), 'Incomplete or changed archive')
    target = root / 'implementation-pass'
    target.mkdir(exist_ok=True)
    chunks = []
    ordered = [results[key] for key in sorted(results)]
    for i in range(0, len(ordered), 1500):
        part = ordered[i : i + 1500]
        raw = encode(part)
        name = f'{len(chunks):02d}.json'
        (target / name).write_bytes(raw)
        chunks.append(dict(path=name, count=len(part), sha256=digest(raw)))
    manifest = dict(
        version=1,
        sourceHashes=before,
        prior=digest(original),
        total=len(results),
        counts=dict(Counter(v['state'] for v in ordered)),
        shards=chunks,
    )
    (root / 'implementation-pass.json').write_bytes(encode(manifest))
    live = dict(version=1, sourceHashes=before, projects={}, papers={}, checked=[], required=[])
    (root / 'implementation-live.json').write_bytes(encode(live))
    print('Frozen', manifest['total'], manifest['counts'], 'blobs', sum(v['read'] for v in ordered))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=Path('data'))
    for item in (
        'trees',
        'blobs',
        'more',
        'access',
        'releases',
        'manual',
        'docs',
        'quality',
        'positives',
        'extras',
        'visibility',
        'context',
    ):
        parser.add_argument('--' + item, type=Path, required=item != 'manual')
    prepare(**vars(parser.parse_args()))
