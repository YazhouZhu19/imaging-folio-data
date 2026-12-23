"""Freeze the live GitHub cohort and verify its identity before updating the admission inputs."""
from pathlib import Path
from datetime import datetime, timezone, timedelta
import argparse
import json
import hashlib
import re
import tempfile

if __package__:
    from . import integrity_code_checks as code
else:
    import integrity_code_checks as code


def need(condition, message):
    if not condition:
        raise ValueError(message)


def digest(body):
    return hashlib.sha256(body).hexdigest()


def encode(value):
    return (json.dumps(value, separators=(',', ':'), ensure_ascii=False, sort_keys=True)+'\n').encode()


def fresh(stamp):
    now = datetime.now(timezone.utc)
    return timedelta(0) <= now - datetime.fromisoformat(stamp.replace('Z','+00:00')) < timedelta(days=2)


def receipts(path):
    rows = {}
    with path.open() as f:
        for line in f:
            row = json.loads(line)
            name = row['name']
            need(name not in rows or rows[name] == row, 'Conflicting live observations for ' + name)
            rows[name] = row
    return rows


def validate_row(row, signature):
    name, stamp, state, head, tree, n, source, renamed, sig = row
    need(name == code.repository(name) and name and sig == signature, 'Unexpected repository or revision')
    need(fresh(stamp), 'Expired repository observation')
    need(not renamed or renamed == code.repository(renamed), 'Invalid redirect')
    if state in ('unavailable','no-commits'):
        need(head is None and tree is None and not n and not source, 'Unexpected object evidence')
    else:
        need(state in ('source','docs','indeterminate','nonempty'), 'Invalid live result')
        need(all(re.fullmatch('(?:[a-f0-9]{40}|[a-f0-9]{64})', x or '') for x in (head,tree))
             and len(head)==len(tree), 'Missing or incompatible Git objects')
        need(isinstance(source,int) and isinstance(n,int) and 0 <= source <= n and
             (source > 0) == (state=='source'), 'Invalid root counts')


def input_hashes(data):
    return {k:digest((data/(v+'.json')).read_bytes()) for k,v in [('papers','papers'),('signals','research-signals')]}


def validate_access(receipts, unavailable):
    need(set(receipts) == set(unavailable), 'Missing or unrelated access confirmations')
    for name, (sig, first) in unavailable.items():
        v = receipts[name]
        need(v['name'] == name and v['sig'] == sig and v['status'] == 'unavailable' and
             v['graphQL'] == 'NOT_FOUND' and v['http'] == 404 and fresh(v['stamp']) and
             datetime.fromisoformat(v['stamp'].replace('Z','+00:00')) >=
             datetime.fromisoformat(first.replace('Z','+00:00')), 'Unverified access result for ' + name)


def reviewed_commits(audit):
    versions = json.loads((Path(__file__).resolve().parents[1]/'eval/priority-projects.json').read_bytes())
    wanted = {key.lower(): value['commit'] for key,value in versions['versions'].items()}
    reviews = json.loads((audit/'priority-reviews.json').read_bytes())
    need(len(wanted) == 2 and set(wanted) == {entry['id'][7:] for entry in reviews
                                               if entry['id'].startswith('github:')},
         'Priority project comparison does not cover the reviewed projects')
    return wanted


def prepare(args):
    data = args.data
    audit = data/'integrity'
    before = input_hashes(data)
    old = (audit/'codechecks.json').read_bytes()
    cache = json.loads(old)['repositories']
    catalog = code.inventory(data)
    expected = {k for k in catalog if k not in cache}
    prior_empty = {k for k in catalog if k in cache and cache[k][2] in ('empty','no-commits')}
    live = receipts(args.recent)
    need(all(live.get(k,{}).get('head') == commit for k,commit in reviewed_commits(audit).items()),
         'Reviewed notebook version differs from the live default branch')
    need(set(live) == expected, f'Live pass must cover missing set exactly. Missing {len(expected-live.keys())}, unexpected {len(live.keys()-expected)}')
    need(len(expected) == 101519 and len(prior_empty) == 3061, 'Not the requested cohort')
    confirmed = json.loads(args.empty.read_bytes())
    access = json.loads(args.access.read_bytes())
    validate_access(access, {k: (v['sig'],v['stamp']) for k,v in live.items() if v['status'] == 'unavailable'})
    new_empty = {k for k in live if live[k]['status']=='no-commits'}
    need(set(confirmed) <= {'github:'+k for k in prior_empty | new_empty}, 'Unrelated exclusion')
    need(all('github:'+k in confirmed for k in prior_empty), 'Incomplete reconfirmation of earlier empty records')
    out = audit/'repository-pass'
    out.mkdir(exist_ok=True)
    chunks = []
    names = sorted(live)
    for index in range(0,len(names),14500):
        rows = []
        for name in names[index:index+14500]:
            v = live[name]
            row = [name,v['stamp'],v['status'],v['head'],v['tree'],v['files'],v['code'],
                   v['canonical'] if v['canonical'] != name else None,v['sig']]
            validate_row(row, catalog[name][0])
            rows.append(row)
        path = f'{len(chunks):02d}.json'
        raw = encode(rows)
        (out/path).write_bytes(raw)
        chunks.append(dict(path=path,sha256=digest(raw),count=len(rows)))
    need(input_hashes(data)==before, 'Incoming archive changed')
    manifest = dict(version=1,sourceHashes=before,priorCode=digest(old),shards=chunks,total=len(expected),access=access,
                    confirmed=len(confirmed),unique=len({v['nodeId'] for v in confirmed.values()}),previousEmpty=len(prior_empty))
    (audit/'confirmed-empty.json').write_bytes(encode(confirmed))
    (audit/'repository-pass.json').write_bytes(encode(manifest))
    print('Frozen',len(expected),'direct observations and',len(confirmed),'confirmed empty repositories')


def install(data):
    audit = data/'integrity'
    manifest = json.loads((audit/'repository-pass.json').read_bytes())
    old = (audit/'codechecks.json').read_bytes()
    need(manifest['priorCode']==digest(old) and manifest['sourceHashes']==input_hashes(data), 'Input mismatch')
    previous = json.loads(old)
    catalog = code.inventory(data)
    cache = previous['repositories']
    missing = {k for k in catalog if k not in cache}
    inaccessible = {}
    reviewed = reviewed_commits(audit)
    need(len(missing)==manifest['total']==101519, 'Wrong live scope')
    for index,part in enumerate(manifest['shards']):
        need(part['path']==f'{index:02d}.json','Incorrect part name')
        raw = (audit/'repository-pass'/part['path']).read_bytes()
        need(digest(raw)==part['sha256'], 'Wrong part digest')
        rows = json.loads(raw)
        need(len(rows)==part['count'],'Bad part count')
        for row in rows:
            name, stamp, state, head, tree, n, sources, renamed, sig = row
            need(name in missing,'Unknown or repeated project')
            missing.remove(name)
            validate_row(row, catalog[name][0])
            if name in reviewed:
                need(not renamed and head == reviewed.pop(name), 'Priority project or commit mismatch')
            if state == 'unavailable':
                inaccessible[name] = sig, stamp
            cache[name] = [stamp[:10],sig,state,sources,n]
    need(not missing and not reviewed,'Missing projects')
    validate_access(manifest['access'], inaccessible)
    confirmed=json.loads((audit/'confirmed-empty.json').read_bytes())
    need(len(confirmed)==manifest['confirmed'], 'Confirmation count changed')
    for key,v in confirmed.items():
        name = key.removeprefix('github:')
        need(name in cache and cache[name][2] in ('empty','no-commits') and catalog[name][0]==v['sig']
             and v['name']==name and fresh(v['stamp']), 'Empty confirmation mismatch')
        cache[name] = [v['stamp'][:10],v['sig'],'empty',0,0]
    papers = list(code.archive_rows(data,'papers'))
    result = code.audit(papers, catalog, None, previous, 0, audit/'codechecks.json.journal', False, data)
    for finding in result['findings']:
        name = finding['id'].removeprefix('github:')
        if name in inaccessible and finding['rule'] == 'code-unavailable':
            at = manifest['access'][name]['stamp']
            finding['detail'] = (f'GitHub GraphQL returned NOT_FOUND. The repository API returned HTTP 404 at {at}. '
                                 'Public contents remain unknown. Kept for review.')
    result['sourceHashes'] = input_hashes(data)
    need(result['sourceHashes']==manifest['sourceHashes'], 'Archive changed')
    need(result['summary']['checks'][-1]['checked']==len(catalog), 'Incomplete repository coverage')
    # All decisions are validated again by the admission gate before publication.
    with tempfile.NamedTemporaryFile(dir=audit,delete=False) as f:
        f.write(encode(result))
    Path(f.name).replace(audit/'codechecks.json')
    print('Installed direct observations', result['summary']['status'], flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['prepare','install'])
    p.add_argument('--data',type=Path,default=Path('data'))
    p.add_argument('--recent',type=Path)
    p.add_argument('--empty',type=Path)
    p.add_argument('--access',type=Path)
    a=p.parse_args()
    if a.action=='prepare':
        prepare(a)
    else:
        install(a.data)
