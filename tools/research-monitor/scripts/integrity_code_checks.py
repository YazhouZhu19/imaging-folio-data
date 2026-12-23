"""Audit algorithm code disclosures and public repositories. Never run repository code.

Exit 75 requests one bounded retry with the same candidate files after a
transient failure or batch cap. A rate-limit stop never requests a retry.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from xml.etree import ElementTree as ET

if __package__:
    from .integrity_repro import archive_rows
else:
    from integrity_repro import archive_rows

REPO = r'[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/[a-zA-Z0-9_.-]{1,100}'
CATALOG_ONLY = re.compile(r'\b(?:awesome|awsome|paper list|curated list|survey|bibliography|'
                          r'paper collection|data(?:set|base) (?:hub|collection)|reading list)\b', re.I)
GITHUB = re.compile(r'(?<![\w./-])(?:https?://)?(?:www\.)?github\.com/(' + REPO + r')(?![\w.-])', re.I)
CODE = re.compile(r'\.(py|ipynb|r|rmd|jl|m|cpp|cxx|cu|c|rs|go|java|cs|js|ts|scala|lua|f90|swift|kt|rb|pl|sas|stan|tsx|jsx|php)$', re.I)
FUTURE = re.compile(r'\b(?:code|implementation|scripts?|repository|repo|source)\b.{0,50}?'
                    r'\b(?:coming soon|will (?:be )?(?:open[- ]?sourced?|public|published|released|uploaded|shared|available)|'
                    r'to be (?:released|uploaded)|under construction|not yet available|placeholder)\b', re.I)
GITHUB_BASE = 'https://github.com/'
TODAY = datetime.now(timezone.utc).date().isoformat()
RATE_LIMIT = re.compile(r'rate[ _-]*limit|abuse detection|http\s+429', re.I)


class RetryableChecks(ValueError):
    """Required responses are missing and another bounded request is permissible."""


def repository(name, linked=False):
    key = name.lower().rstrip('.') if linked else name.lower()
    if linked and key.endswith('.git'):
        key = key[:-4]
    if (re.fullmatch(REPO, key) and key.split('/')[1] not in {'.', '..'}
            and key.split('/')[0] not in {'topics', 'orgs', 'search', 'users', 'features'}):
        return key
    return ''


def links(text):
    return list(dict.fromkeys(k for m in GITHUB.finditer(text) if (k := repository(m[1], True))))


def inventory(data):
    catalog = {}
    for row in archive_rows(data, 'research-signals'):
        if row.get('kind') != 'github':
            continue
        name = repository(row['fullName'])
        if not name or 'github:' + name != row['id'].lower() or name in catalog:
            raise ValueError('Invalid or duplicate project identifier')
        text = ' '.join([row.get('summary') or '', row.get('readmeExcerpt') or ''])
        signature = hashlib.sha256(json.dumps([row['pushedAt'], row.get('language'), row.get('releaseUrl'),
                                                text]).encode()).hexdigest()[:16]
        collection = bool(CATALOG_ONLY.search((name.replace('-', ' ').replace('_', ' ') + ' ' + text)))
        catalog[name] = (signature, bool(row.get('language')), bool(row.get('releaseUrl')),
                         bool(FUTURE.search(text)), row['id'], collection)
    return catalog


def classify_repo(row, tree):
    if row.get('isPrivate') or row.get('isDisabled'):
        return 'unavailable', 0, 0
    released = row.get('latestRelease') is not None
    if row.get('isEmpty'):
        return ('release' if released else 'empty'), 0, 0
    if not tree:
        return ('release' if released else 'language' if row.get('primaryLanguage') else 'unchecked'), 0, 0
    files = (row.get('object') or {}).get('entries') or []
    code = sum(f.get('type') == 'blob' and bool(CODE.search(f.get('name', ''))) for f in files)
    if code:
        status = 'source'
    elif released:
        status = 'release'
    elif not files:
        status = 'unchecked'
    elif all(f.get('type') == 'blob' and re.fullmatch(
            r'(?:readme|license|licence|contributing|citation|authors|changelog|security|notice)(?:\.[\w.-]+)?'
            r'|\.(?:gitignore|gitattributes|gitkeep)|.+\.(?:md|txt|png|jpe?g|gif|webp|svg|pdf)',
            f['name'], re.I) for f in files):
        status = 'docs'
    elif row.get('primaryLanguage'):
        status = 'language'
    else:
        status = 'indeterminate'
    return status, code, len(files)


def direct_result(row):
    """Require an explicit result for each requested branch, even an absent one."""
    if not all(type(row.get(k)) is bool for k in ('isPrivate', 'isDisabled', 'isEmpty')):
        return None
    if row['isPrivate'] or row['isDisabled']:
        return 'unavailable', 0, 0
    if 'defaultBranchRef' not in row or 'latestRelease' not in row:
        return None
    branch = row['defaultBranchRef']
    if branch is None:
        if row['isEmpty'] or row['latestRelease'] is not None:
            return classify_repo(row, True)
        return 'nonempty', 0, 0
    if row['isEmpty'] or not isinstance(branch, dict):
        return None
    target = branch.get('target')
    if not isinstance(target, dict) or not isinstance(target.get('tree'), dict):
        return None
    tree = target['tree']
    commit, root = target.get('oid'), tree.get('oid')
    if not (isinstance(commit, str) and isinstance(root, str) and len(commit) == len(root)
            and all(re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', oid) for oid in (commit, root))):
        return None
    files = tree.get('entries')
    if not isinstance(files, list) or not all(isinstance(f, dict) and isinstance(f.get('type'), str)
                                              and isinstance(f.get('name'), str) for f in files):
        return None
    if not files and row['latestRelease'] is None:
        return 'nonempty', 0, 0
    return classify_repo(dict(row, object=tree), True)


def probe(chunk, availability=False, direct=False):
    # The query contains only validated GitHub slugs. Limit data to availability
    # and root filenames. Do not fetch blobs, credentials, or contributor lists.
    fields = []
    for i, (name, _, tree) in enumerate(chunk):
        if not name or repository(name) != name:
            raise ValueError('Invalid public repository identifier')
        owner, repo = name.split('/')
        extra = '' if availability and not direct else ' primaryLanguage{name} latestRelease{tagName}'
        if direct:
            # Unlike a HEAD: lookup, an empty repository returns a valid null branch.
            extra += ' defaultBranchRef{target{oid ... on Commit{tree{oid entries{name type}}}}}'
        elif tree and not availability:
            extra += ' object(expression:"HEAD:"){... on Tree{entries{name type}}}'
        fields.append(f'r{i}:repository(owner:"{owner}",name:"{repo}")'
                      '{isPrivate isDisabled isEmpty' + extra + '}')
    payload = json.dumps({'query': 'query{rateLimit{remaining limit} ' + '\n'.join(fields) + '}'})
    try:
        reply = subprocess.run(['gh', 'api', '--hostname', 'github.com', 'graphql', '--input', '-'],
                               input=payload.encode(), capture_output=True, timeout=32)
    except (FileNotFoundError, PermissionError):
        return {}, 'invalid'
    except (OSError, subprocess.TimeoutExpired):
        return {}, 'unavailable'
    try:
        response = json.loads(reply.stdout)
    except ValueError:
        diagnostic = str(getattr(reply, 'stderr', '')) + str(reply.stdout)
        if RATE_LIMIT.search(diagnostic):
            return {}, 'budget'
        if re.search(r'bad credentials|http\s+40[13]|gh auth login', diagnostic, re.I):
            return {}, 'invalid'
        return {}, 'unavailable'
    if not isinstance(response, dict):
        return {}, 'invalid'
    data = response.get('data') or {}
    errors = response.get('errors') or []
    if not isinstance(data, dict) or not isinstance(errors, list) or any(not isinstance(e, dict) for e in errors):
        return {}, 'invalid'
    quota = data.get('rateLimit') or {}
    low = quota.get('remaining', 0) <= max(50, quota.get('limit', 5000) // 5)
    if direct:
        if (RATE_LIMIT.search(str(response.get('message', ''))) or
                any(e.get('type') in ('RATE_LIMITED', 'ABUSE_DETECTED') or
                    RATE_LIMIT.search(str(e.get('message', ''))) for e in errors)):
            return {}, 'budget'
        if re.search(r'(?:bad gateway|gateway timeout|internal server error|service unavailable)',
                     str(response.get('message', '')), re.I):
            return {}, 'unavailable'
        if 'message' in response or any(e.get('type') in ('UNAUTHORIZED', 'VALIDATION_FAILED')
                                        for e in errors):
            return {}, 'invalid'
        if any(not e.get('path') for e in errors):
            return {}, 'budget' if quota and low else 'partial'
    missing = {e['path'][0] for e in errors if e.get('type') == 'NOT_FOUND' and len(e.get('path') or []) == 1}
    failed = {e['path'][0] for e in errors if e.get('path')}
    out = {}
    for i, (name, signature, tree) in enumerate(chunk):
        key = f'r{i}'
        if key in missing and key in data and data[key] is None:
            result = ('unavailable', 0, 0)
        elif direct:
            if key in failed or not isinstance(data.get(key), dict):
                continue
            result = direct_result(data[key])
            if result is None:
                continue
        elif key not in failed and data.get(key) and isinstance(data[key].get('isEmpty'), bool):
            result = classify_repo(data[key], tree and not availability)
            # The server confirmed isEmpty=false, even if no usable tree was returned.
            if result[0] == 'unchecked':
                result = ('nonempty', 0, 0)
            elif availability and result[0] == 'empty':
                result = ('no-commits', 0, 0)
        else:
            continue
        out[name] = [TODAY, signature, *result]
    if direct and any(e.get('type') == 'FORBIDDEN' for e in errors):
        return out, 'invalid'
    return out, ('budget' if low else 'partial' if len(out) < len(chunk) else '')


def read_priority(path):
    if path is None:
        return set()
    values = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
        raise ValueError('Expected a JSON array of changed record IDs')
    return set(values)


def priority_binding(path, hashes, priority):
    """Only a retry with the same generated priority file and input manifests can resume."""
    if path is None:
        return None
    stat = path.stat()
    identity = [os.getenv('GITHUB_RUN_ID'), os.getenv('GITHUB_RUN_ATTEMPT'),
                stat.st_ino, stat.st_mtime_ns, hashes, sorted(priority)]
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def required_projects(data, priority):
    required = {}
    for key in priority:
        if key.lower().startswith('github:'):
            name = key[7:].lower()
            if name not in data or data[name][4] != key:
                raise ValueError('Unknown priority project ' + key)
            required[name] = data[name][0]
    return required


def fresh_direct(entry, signature):
    if not isinstance(entry, list) or len(entry) != 5 or entry[:2] != [TODAY, signature]:
        return False
    status, code, count = entry[2:]
    if type(code) is not int or type(count) is not int or not 0 <= code <= count:
        return False
    if status == 'source':
        return code > 0
    if code:
        return False
    if status in ('language', 'docs', 'indeterminate'):
        return count > 0
    return status == 'release' or (status in ('empty', 'unavailable', 'nonempty') and count == 0)


def refresh_required(required, recovered, cache, maximum, journal, binding):
    """Check new versions before spending any requests on the background queue."""
    pending = set(required)
    for name, signature in required.items():
        # A same-day cache hit may still predate this collection.
        if fresh_direct(recovered.get(name), signature):
            cache[name] = recovered[name]
            pending.remove(name)
    calls, stop, transient = 0, False, False
    if pending and maximum:
        with ThreadPoolExecutor(max_workers=2) as pool, journal.open('a', encoding='utf-8') as file:
            # Separate new records from an interrupted final line.
            if file.tell():
                file.write('\n')
            # Retry only unresolved aliases. A single oversized tree must not
            # invalidate its neighbors or consume an unlimited query budget.
            for width in (80, 16, 1):
                names = sorted(pending)
                for start in range(0, len(names), 2 * width):
                    if stop or calls >= maximum:
                        break
                    chunks = [[(k, required[k], True) for k in names[i:i + width]]
                              for i in range(start, min(len(names), start + 2 * width), width)]
                    chunks = chunks[:maximum - calls]
                    # Drain both in-flight requests before honoring a quota stop.
                    for chunk, (records, error) in zip(chunks, pool.map(probe, chunks, [False]*2, [True]*2)):
                        calls += 1
                        stop |= error in ('budget', 'invalid')
                        transient |= error in ('partial', 'unavailable')
                        valid = {k: records[k] for k, sig, _ in chunk if fresh_direct(records.get(k), sig)}
                        if len(valid) != len(records):
                            raise ValueError('Invalid direct repository response')
                        if valid:
                            cache.update(valid)
                            pending.difference_update(valid)
                            file.write(json.dumps({'run': binding, 'direct': valid}, separators=(',', ':')) + '\n')
                            file.flush()
                if not pending or stop or calls >= maximum:
                    break
    if pending:
        sample = ', '.join(sorted(pending)[:4])
        retry = maximum and not stop and (calls >= maximum or transient)
        exception = RetryableChecks if retry else ValueError
        raise exception(f'Missing fresh repository checks for {len(pending)} of {len(required)} '
                        f'new or changed projects after {calls} requests. {sample}')
    return calls, stop


def scan_remote(data, linked, cache, maximum, journal, availability=False, priority=(), binding=None):
    required = required_projects(data, priority)
    recovered = restore_journal(journal, cache, binding)
    calls, stop = refresh_required(required, recovered, cache, maximum, journal, binding)
    if stop or calls >= maximum:
        return calls
    jobs = []
    for name in linked | set(data):
        if name in required:
            continue
        signature, language, _, future, _, _ = data.get(name, ('linked', False, False, False, '', False))
        tree = name in linked or future or not language
        old = cache.get(name)
        if old and old[1] == signature and old[0] <= TODAY and (
                date.fromisoformat(TODAY) - date.fromisoformat(old[0])).days < (2 if old[2] == 'unavailable' else 30):
            if availability or not (tree and old[2] in ('language', 'nonempty', 'no-commits') and not old[4]):
                continue
        rank = 0 if name in linked else 1 if future else 2 if not language else 3
        jobs.append((rank, name, signature, tree))
    jobs = sorted(jobs)
    failures = 0
    batch = 120 if availability else 80
    with ThreadPoolExecutor(max_workers=2) as pool, journal.open('a', encoding='utf-8') as file:
        for start in range(0, len(jobs), 2*batch):
            if calls >= maximum:
                break
            chunks = [[r[1:] for r in jobs[k:k+batch]] for k in range(start, min(start+2*batch, len(jobs)), batch)]
            for records, error in pool.map(probe, chunks[:maximum-calls], [availability]*2):
                calls += 1
                failures = 0 if records else failures + 1
                if records:
                    cache.update(records)
                    file.write(json.dumps(records, separators=(',', ':')) + '\n')
                    file.flush()
                if error or calls % 10 == 0:
                    print('Public repository requests', calls, 'records', len(cache), error, flush=True)
                if error in ('budget', 'invalid') or failures >= 2:
                    return calls
    return calls


def restore_journal(path, cache, binding=None):
    direct = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            try:
                batch = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(batch, dict):
                continue
            if 'direct' in batch:
                if binding and batch.get('run') == binding and isinstance(batch['direct'], dict):
                    direct.update(batch['direct'])
                continue
            for name, entry in batch.items():
                old = cache.get(name)
                # An interrupted visibility-only sweep may overlap a more recent file check.
                if old and old[1] == entry[1] and (old[0] > entry[0] or
                        (old[0] == entry[0] and entry[2] in ('nonempty', 'no-commits') and
                         old[2] not in ('unchecked', 'nonempty', 'no-commits'))):
                    continue
                cache[name] = entry
    return direct

STUDY = re.compile(r'\b(?:algorithms?|classifiers?|artificial intelligence|AI[- ](?:based|model)|'
                   r'vision[- ]language|supervised (?:learning|segmentation)|(?:image|MRI|CT) (?:reconstruction|registration)|'
                   r'semantic segmentation|image synthesis|generative models?|report generation|'
                   r'neural representations?|contrastive learning|domain adaptation|'
                   r'computer vision|(?:deep|machine|federated|transfer|self[- ]supervised|reinforcement) learning|'
                   r'(?:neural|convolutional|adversarial|segmentation|transformer|deep) networks?|'
                   r'radiomics? (?:models?|signatures?)|large language models?|CNNs?|transformers?|'
                   r'U[- ]?Net|nnU-?Net|YOLO\w*|foundation models?|diffusion models?|'
                   r'automat(?:ic|ed) (?:segmentation|classification|registration|detection|diagnosis)|'
                   r'(?:predictive|prediction|classification|segmentation|diagnostic) models?)\b', re.I)
OWN = re.compile(r'\b(?:we (?:propose|introduce|present|design|develop|construct|build|train|fine[- ]?tune)|'
                 r'propos(?:e[ds]?|ing)|introduc(?:e[ds]?|ing)|develop(?:ed|ing|ment|s)?|'
                 r'novel|framework|architecture|custom|trained|training set|fine[- ]?tun(?:ed|ing)|'
                 r'implementation|designed|built|constructed|our (?:method|model|network|approach))\b', re.I)
REVIEW = re.compile(r'\b(?:(?:systematic|scoping|narrative|literature|umbrella) review|meta[- ]analysis|'
                    r'(?:a|an) (?:review|survey|overview) of|editorial|corrigendum|erratum|'
                    r'case report|bibliometric|commentary|protocol for)\b', re.I)
SPECIFIC = re.compile(r'\b(?:we (?:propose|present|introduce)|our (?:model|method|network)|novel|framework)\b'
                      r'.{0,160}\b(?:segmentation|registration|classification|detection|prediction model|'
                      r'neural|network|model|algorithm|architecture|framework|representation learning)\b', re.I)
DISCLOSURE = re.compile(r'\b(?:source codes?|codes?|scripts?|implementations?|software|repository|'
                        r'github|gitlab|computational resources?|notebooks?|reproducibility)\b', re.I)
RESTRICTED = re.compile(r'\b(?:source codes?|codes?|scripts?|implementations?)\b.{0,95}?\b(?:'
                        r'not (?:publicly )?(?:accessible|available|shared|released)|upon (?:reasonable )?request|'
                        r'(?:on|by) (?:reasonable )?request|proprietary|cannot be (?:released|shared))\b', re.I)
# A supplement describing implementation settings may contain no source files.
# Also avoid treating the anatomical appendix or clinical billing codes as software.
SUPPLEMENT = re.compile(
    r'\b(?:scripts?|notebooks?|code(?! availability))\b.{0,65}?\b'
    r'(?:available|provided|included|supplied|attached|shared)\b.{0,24}?\b'
    r'(?:suppl(?:ement\w*)?|additional file|(?:multimedia )?appendix)\b|'
    r'\b(?:supplement\w*|additional file|multimedia appendix)\b.{0,48}?\b'
    r'(?:source codes?|scripts?|notebooks?|R code|Python code)\b|'
    r'\bsupplementary (?:source )?code\b', re.I)
METHOD_NOTE = re.compile(r'\bimplementation (?:details|settings)\b.{0,75}\bsupplement\w*', re.I)
PUBLIC = re.compile(r'\b(?:codes?|scripts?|implementation|software|notebooks?)\b.{0,120}?\b(?:available|accessible|'
                    r'publicly released|shared|deposited|provided|found|open[- ]source|released)\b', re.I)
EXTERNAL = re.compile(r'(?:https?://)?(?:www\.)?(?:gitlab\.com|huggingface\.co|bitbucket\.org|'
                      r'codeberg\.org|zenodo\.org|figshare\.com|osf\.io|codeocean\.com|github\.io)/[^\s<>]+'
                      r'|\b10\.(?:5281/zenodo|6084/m9.figshare)\.', re.I)
PMCID = re.compile(r'PMC[1-9]\d{0,9}')
SUPPL_CODE = re.compile(r'\.(?:py|ipynb|r|rmd|jl|m|cpp|java|sas|stan)$', re.I)
XLINK = '{http://www.w3.org/1999/xlink}href'


def jats(path, row):
    if path.stat().st_size > 12_000_000:
        raise ValueError('oversize')
    raw = path.read_bytes()
    if b'<!entity' in raw.lower():
        raise ValueError('entity')
    root = ET.fromstring(raw)
    ids = {x.get('pub-id-type'): (x.text or '').strip().lower() for x in
           root.findall('./front/article-meta/article-id')}
    if (ids.get('pmcid') != row['pmcid'].lower() or
            any(ids.get(k) and row.get(k) and ids[k] != row[k].lower() for k in ('pmid', 'doi'))):
        raise ValueError('identifier mismatch')
    body = root.find('body')
    full = body is not None and sum(len(x) for x in body.itertext()) > 800
    blocks = []
    supplemental = False
    for x in root.iter():
        if x.tag in ('ref-list', 'table-wrap', 'fn-group'):
            x.clear()
        elif x.tag in ('supplementary-material', 'media'):
            supplemental |= bool(SUPPL_CODE.search(x.get(XLINK, '')))
    for sec in [*root.iter('sec'), *root.iter('notes')]:
        if re.search(r'\b(?:code|software|availability|sharing)\b', sec.findtext('title') or '', re.I):
            for p in sec.findall('p'):
                # Section headings can carry the only indication of what a link supplies.
                if DISCLOSURE.search(sec.findtext('title') or '') and re.search(
                        r'\b(?:code|scripts?|software)\b', sec.findtext('title') or '', re.I):
                    blocks.append('Code availability ' + ' '.join(p.itertext()) + ' ' +
                                  ' '.join(y.get(XLINK, '') for y in p.iter('ext-link')))
    for x in root.iter('p'):
        text = ' '.join(''.join(x.itertext()).split())
        urls = [y.get(XLINK) for y in x.iter('ext-link') if y.get(XLINK)]
        if urls:
            text += ' ' + ' '.join(urls)
        if DISCLOSURE.search(text) and len(text) < 15000:
            blocks.append(text)
    return full, blocks, supplemental


def disclosure(row, xml, prior):
    abstract = row.get('originalAbstract') or row.get('abstract') or ''
    title = row.get('title') or ''
    stamp = hashlib.sha256(json.dumps([title, abstract, row.get('version'), row.get('pmcid'),
                                       row.get('pmid'), row.get('doi')]).encode()).hexdigest()[:16]
    pmc = row.get('pmcid') or ''
    file = xml / (pmc + '.xml') if xml and PMCID.fullmatch(pmc) else None
    if (not file or not file.is_file()) and prior and prior[0] == stamp and prior[1] == 'full':
        return prior
    text = title + ' ' + abstract
    names = set(links(abstract))
    algorithm = bool((STUDY.search(text) and OWN.search(text) or SPECIFIC.search(text)
                      or names and (OWN.search(text) or DISCLOSURE.search(text))) and not REVIEW.search(title))
    if not algorithm:
        return [stamp, 'other', '', []]
    full, blocks, supplemental = False, [], False
    if file and file.is_file():
        try:
            full, blocks, supplemental = jats(file, row)
        except (ValueError, OSError, ET.ParseError):
            pass
    future = restricted = external = declared = other_links = False
    for paragraph in [abstract, *blocks]:
        if not DISCLOSURE.search(paragraph):
            continue
        other_links |= bool(links(paragraph))
        if (PUBLIC.search(paragraph) or re.search(
                r'\b(?:our (?:code|implementation|repo)|source code|availability of code|'
                r'code availability|code and data|codes? (?:for|that|and)|we release|'
                r'provided at|code is|github repository|scripts? (?:associated|used|provided)|'
                r'codes? (?:are|were|can be))\b', paragraph, re.I)):
            names.update(links(paragraph))
            external |= bool(EXTERNAL.search(paragraph))
        future |= bool(FUTURE.search(paragraph))
        restricted |= bool(RESTRICTED.search(paragraph))
        declared |= bool(PUBLIC.search(paragraph) or METHOD_NOTE.search(paragraph))
        supplemental |= bool(SUPPLEMENT.search(paragraph))
    disclosure_kind = ('supplement' if supplemental else 'external' if external else 'linked' if names else
                       'future' if future else 'restricted' if restricted else 'declared' if declared else
                       'ambiguous' if other_links else 'none')
    return [stamp, 'full' if full else 'abstract' if abstract else 'title', disclosure_kind, sorted(names)]


def paper_source(row, full):
    if full and PMCID.fullmatch(row.get('pmcid') or ''):
        return 'https://pmc.ncbi.nlm.nih.gov/articles/' + row['pmcid'] + '/'
    url = row.get('url') or ''
    if re.match(r'^https://(?:arxiv\.org|pubmed\.ncbi\.nlm\.nih\.gov|doi\.org|europepmc\.org)/', url):
        return url
    if re.fullmatch(r'[1-9]\d{0,9}', row.get('pmid') or ''):
        return 'https://pubmed.ncbi.nlm.nih.gov/' + row['pmid'] + '/'
    if PMCID.fullmatch(row.get('pmcid') or ''):
        return 'https://pmc.ncbi.nlm.nih.gov/articles/' + row['pmcid'] + '/'
    doi = row.get('doi') or ''
    if re.fullmatch(r'10\.\d{4,9}/\S+', doi):
        return 'https://doi.org/' + doi
    return ''


def paper_finding(row, disclosure_info, observed, match=None, releases=()):
    _, scope, claim, names = disclosure_info
    if scope == 'other' or claim in ('supplement', 'external'):
        return None
    if match:
        slug = match['repository']
        status = observed.get(slug, ['', '', 'unchecked'])[2]
        if status in ('source', 'release') or (status == 'no-commits' and slug in releases):
            return None
        rule, detail = REPO_FINDINGS.get(status, ('code-undisclosed',
            'The linked implementation has not been verified.'))
        return rule, match['evidence'] + ' ' + detail, GITHUB_BASE + slug
    if names:
        status = [observed.get(k, ['', '', 'unchecked'])[2] for k in names]
        if not all(s in REPO_FINDINGS for s in status) or any(
                s == 'no-commits' and name in releases for name, s in zip(names, status)):
            return None
        code = next(c for c in ('unavailable', 'docs', 'no-commits', 'empty') if c in status)
        return REPO_FINDINGS[code] + (GITHUB_BASE + names[status.index(code)],)
    url = paper_source(row, scope == 'full')
    if claim == 'restricted':
        return 'code-missing', 'The text describes restricted or request-only access to code.', url
    if claim == 'future':
        return 'code-placeholder', 'The text describes a future code release. No implementation link was identified.', url
    if claim == 'declared':
        return 'code-undisclosed', 'The text discusses code or implementation details. No distribution location was verified.', url
    if claim == 'ambiguous':
        return 'code-undisclosed', 'Repository links may identify datasets or dependencies. Study implementation unconfirmed.', url
    if scope == 'full':
        return 'code-missing', 'No study code link or supplement identified in the accessible article. Check external releases.', url
    return ('code-undisclosed',
            'No implementation link in the ' + ('title' if scope == 'title' else 'abstract')
            + '. Full text and external releases remain unverified.', url)


REPO_FINDINGS = {
    'empty': ('code-empty', 'GitHub reports an empty repository with no listed release.'),
    'no-commits': ('code-empty', 'GitHub reports an empty Git history. External distribution remains unverified.'),
    'docs': ('code-placeholder', 'Only documentation or media appear at the repository root. Embedded code and external links remain unverified.'),
    'unavailable': ('code-unavailable', 'The repository was not publicly accessible at the last check. It may be private, renamed or deleted.'),
}


def infer_links(papers, projects, seen, data):
    candidates = [p for p in papers if p['id'].startswith('arxiv:') and
                  seen[p['id']][2] in ('none', 'declared') and not seen[p['id']][3]]
    if not data or not candidates:
        return {}
    if __package__:
        from .integrity_linked_code import match_links
    else:
        from integrity_linked_code import match_links
    found = match_links(candidates, archive_rows(data, 'research-signals'))
    ids = {p['id'] for p in candidates}
    return {k: v for k, v in found.items() if k in ids and v.get('repository') and
            repository(v['repository']) == v['repository'] and
            (v['repository'] in projects or v['url'] == GITHUB_BASE + v['repository'])}


def audit(papers, projects, xml, previous, maximum, journal, availability=False, data=None, priority=(),
          binding=None):
    cache = dict(previous.get('repositories', {}))
    seen, linked = {}, set()
    for row in papers:
        key = row['id']
        if key in seen:
            raise ValueError('Duplicate paper identifier')
        old = previous.get('articles', {}).get(key)
        info = disclosure(row, xml, old)
        seen[key] = info
        linked.update(info[3])
    matches = infer_links(papers, projects, seen, data)
    inferred = {entry['repository'] for entry in matches.values()}
    requests = scan_remote(projects, linked | inferred, cache, maximum, journal, availability, priority, binding)
    # Never reuse a stale response for changed catalog material.
    observed = {name: cache[name] for name in linked | inferred | set(projects)
                if name in cache and cache[name][1] == (projects[name][0] if name in projects else 'linked')
                and 0 <= (date.fromisoformat(TODAY) - date.fromisoformat(cache[name][0])).days < (
                    2 if cache[name][2] == 'unavailable' else 30)}
    findings = []
    releases = {name for name, metadata in projects.items() if metadata[2]}
    for row in papers:
        item = paper_finding(row, seen[row['id']], observed, matches.get(row['id']), releases)
        if item:
            rule, detail, url = item
            findings.append(dict(id=row['id'], rule=rule, detail=detail, url=url))
    statuses = Counter()
    for name, (_, language, release, future, key, collection) in projects.items():
        status = observed[name][2] if name in observed else 'unknown'
        statuses[status] += 1
        if collection and status == 'docs':
            continue
        if status == 'no-commits' and release:
            continue
        if status in REPO_FINDINGS:
            rule, detail = REPO_FINDINGS[status]
        elif future and status not in ('release', 'language', 'source') and not (language or release):
            rule, detail = 'code-placeholder', 'Project text announces a future release. No source file or release has been confirmed.'
        else:
            continue
        findings.append(dict(id=key, rule=rule, detail=detail, url=GITHUB_BASE + name))
    algorithm = [r for r in seen.values() if r[1] != 'other']
    full = sum(r[1] == 'full' for r in algorithm)
    claims = Counter(r[2] for r in algorithm)
    with_links = [r[3] for r in algorithm if r[3]]
    checked_links = sum(all(k in observed and observed[k][2] != 'unchecked' for k in row) for row in with_links)
    checks = []
    def check(kind, key, label, count, units, note):
        checks.append(dict(kind=kind, id=key, label=label, checked=count, units=units, note=note))
    check('paper', 'code-screen', 'Algorithm and disclosure screening', len(papers), len(algorithm),
          f'{len(algorithm):,} likely algorithm studies. {full:,} had accessible article bodies. '
          'A missing link in an abstract does not establish that code is absent.')
    check('paper', 'code-links', 'Linked implementation repositories', checked_links, len(linked & observed.keys()),
          f'{len(with_links):,} algorithm studies linked GitHub. {claims["supplement"]:,} pointed to supplementary material '
          f'and {claims["external"]:,} to another provider. The project catalog suggested {len(matches):,} additional '
          'paper links. These links are provisional. External packages were not executed.')
    check('github', 'code-screen', 'Project metadata screening', len(projects), sum(bool(x[1]) for x in projects.values()),
          'Checked descriptions, README excerpts, releases and primary languages. Missing language metadata is inconclusive.')
    check('github', 'code-repo', 'Public repository checks',
          len(projects) - statuses['unknown'] - statuses['unchecked'], statuses['source'],
          f'{sum(bool(observed[k][4]) for k in projects if k in observed):,} project root listings checked. '
          f'{statuses["source"]:,} contained source filenames. {statuses["nonempty"]:,} additional projects '
          'had nonempty Git histories. Their file contents and implementations remain unverified. '
          'Private and missing repositories remain unresolved.')
    summary = dict(papers=len(papers), projects=len(projects), checks=checks, algorithmPapers=len(algorithm),
                   fullTexts=full, linked=len(linked), linkedPapers=len(with_links), checkedLinkedPapers=checked_links,
                   repositoryChecks=len(observed), disclosures=dict(claims), status=dict(statuses),
                   inferredLinks=len(matches), checkedInferred=sum(
                       v['repository'] in observed and observed[v['repository']][2] not in
                       ('unchecked', 'nonempty', 'no-commits') for v in matches.values()),
                   requests=requests, issues=dict(Counter(r['rule'] for r in findings)))
    required = required_projects(projects, priority)
    if required:
        summary['priorityProjects'] = len(required)
        summary['priorityUnavailable'] = sum(observed[k][2] == 'unavailable' for k in required)
    return dict(version=1, checked=TODAY, summary=summary, findings=findings, inferred=matches,
                articles={k:v for k,v in seen.items() if v[1]=='full'}, repositories=observed)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=Path('data'))
    parser.add_argument('--xml', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--previous', type=Path)
    parser.add_argument('--priority', type=Path, help='JSON array of changed IDs. GitHub entries require live checks.')
    parser.add_argument('--offline', action='store_true', help='Resume required checks only from this run’s journal')
    parser.add_argument('--availability-only', action='store_true',
                        help='Skip root filenames only for background checks')
    parser.add_argument('--max-requests', type=int, default=20)
    args = parser.parse_args(argv)
    if not 0 <= args.max_requests <= 2000:
        parser.error('Expected 0 to 2000 public queries')
    labels = {'papers':'papers', 'signals':'research-signals'}
    def hashes():
        return {k:hashlib.sha256((args.data/(v + '.json')).read_bytes()).hexdigest() for k,v in labels.items()}
    original = hashes()
    if args.output.resolve() in [(args.data/(v+'.json')).resolve() for v in labels.values()]:
        parser.error('Output cannot replace a source archive')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    journal = args.output.with_suffix(args.output.suffix+'.journal')
    previous = json.loads(args.previous.read_bytes()) if args.previous and args.previous.is_file() else {}
    if previous and previous.get('version') != 1:
        parser.error('Unsupported code review cache')
    projects = inventory(args.data)
    papers = list(archive_rows(args.data, 'papers'))
    priority = read_priority(args.priority)
    binding = priority_binding(args.priority, original, priority)
    try:
        result = audit(papers, projects, args.xml, previous, 0 if args.offline else args.max_requests, journal,
                       args.availability_only, args.data, priority, binding)
    except RetryableChecks as exc:
        parser.exit(75, f'{exc}\n')
    if hashes() != original or binding != priority_binding(args.priority, original, read_priority(args.priority)):
        raise ValueError('Changed input during audit')
    result['sourceHashes'] = original
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=args.output.parent, delete=False) as target:
        json.dump(result,target,sort_keys=True,ensure_ascii=False,separators=(',',':'))
        target.write('\n')
    Path(target.name).replace(args.output)
    journal.unlink(missing_ok=True)
    print(json.dumps(result['summary']))


if __name__ == '__main__':
    main()
