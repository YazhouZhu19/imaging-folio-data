"""Incrementally check identities in public bibliographies. Python 3.9+, stdlib only."""
import argparse
from collections import Counter
from datetime import date, datetime, timezone
from difflib import SequenceMatcher
import hashlib
import html
import http.client
import json
from pathlib import Path
from itertools import zip_longest
import re
import time
import unicodedata
from urllib import error, parse, request

if __package__:
    from .integrity_reference_batches import BatchStore, batches, pubmed_record, pubmed_work
    from .publication_updates import doi, pmid, write_cache
else:
    from integrity_reference_batches import BatchStore, batches, pubmed_record, pubmed_work
    from publication_updates import doi, pmid, write_cache


CROSSREF = 'https://api.crossref.org/works'
EUROPE = 'https://www.ebi.ac.uk/europepmc/webservices/rest'
VERSION = 1
COUNTS = ('sampled', 'verified', 'unresolved', 'mismatches', 'conflicts')


def clean(value):
    value = html.unescape(str(value or ''))
    return ' '.join(re.sub(r'<[^>]*>', ' ', value).split())[:600]


def norm(value):
    text = unicodedata.normalize('NFKD', clean(value).casefold())
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return ' '.join(re.findall(r'[^\W_]+', text))


def similarity(a, b):
    left, right = norm(a), norm(b)
    if not left or not right:
        return 0
    if left == right:
        return 1.
    x, y = set(left.split()), set(right.split())
    overlap = 2 * len(x & y) / (len(x) + len(y))
    chars = SequenceMatcher(None, left, right, autojunk=False).ratio()
    return 0.55 * overlap + 0.45 * chars


def name_parts(value):
    terms = norm(value).split()
    return {x for x in terms if len(x) >= 2 and x not in ('et', 'al', 'the')}


def author_match(claim, authors):
    # Crossref often deposits only one surname. Absence is not disagreement.
    tokens = name_parts(claim)
    candidates = [name_parts(author) for author in authors]
    if not tokens or not any(candidates):
        return None
    return any(tokens & other for other in candidates)


def year(value):
    return int(value) if re.fullmatch(r'(?:18|19|20)\d{2}', str(value)) else 0


def record(row):
    dates = row.get('issued', {}).get('date-parts') or [[]]
    return {
        'doi': doi(row.get('DOI')), 'title': clean((row.get('title') or [''])[0]),
        'year': year(dates[0][0] if dates[0] else 0),
        'authors': [clean(author.get('family')) for author in row.get('author', [])[:100]],
        'related': [doi(item['id']) for items in row.get('relation', {}).values()
                    for item in items if item.get('id-type') == 'doi'],
    }


def reference(row, i):
    return {'index': i, 'title': clean(row.get('article-title')), 'doi': doi(row.get('DOI')),
            'author': clean(row.get('author')), 'year': year(row.get('year')),
            'asserted': str(row.get('doi-asserted-by') or 'unknown').lower()}


def decode(route, payload):
    """Save only bibliographic fields. Never cache abstracts or arbitrary HTML."""
    if route == 'datacite':
        row = payload['data']['attributes']
        return dict(doi=doi(row['doi']), title=clean(row['titles'][0]['title']),
                    year=year(row.get('publicationYear')), authors=[
                        clean(v.get('familyName') or v.get('name', '').split(',')[0])
                        for v in row.get('creators', [])[:100]])
    if route == 'med-refs':
        refs = payload.get('referenceList', {}).get('reference', [])
        return {'total': int(payload['hitCount']), 'refs': [
            {'index': i, 'title': clean(r.get('title')), 'doi': '',
             'author': clean(r.get('authorString')).split(',')[0],
             'year': year(r.get('pubYear')), 'asserted': 'index'}
            for i, r in enumerate(refs, 1)]}
    if route == 'med-search':
        if 'hitCount' not in payload:
            raise ValueError('Missing Europe PMC search count')
        return [{'doi': doi(r.get('doi')), 'title': clean(r.get('title')),
                 'authors': clean(r.get('authorString')).split(','), 'year': year(r.get('pubYear'))}
                for r in payload.get('resultList', {}).get('result', [])]
    message = payload['message']
    if route == 'search':
        return [record(r) for r in message['items']]
    work = record(message)
    if not work['doi']:
        raise ValueError('No DOI in Crossref response')
    if route == 'refs':
        refs = message.get('reference', [])
        work['refs'] = [reference(r, i) for i, r in enumerate(refs, 1)]
        work['total'] = max(len(refs), int(message.get('references-count', message.get('reference-count', 0))))
    return work


class Unavailable(Exception):
    pass


class Client:
    def __init__(self, day, limit, cache=None):
        self.day, self.limit = day, limit
        self.requests = self.errors = self.hits = self.streak = 0
        self.issue_counts = {}
        self.stopped = False
        self.next_call = 0
        self.cache = {k: v for k, v in (cache or {}).items()
                      if 0 <= (day - date.fromisoformat(v['checked'])).days < 30}

    def get(self, route, url):
        key = hashlib.sha256((route + ' ' + url).encode()).hexdigest()
        if key in self.cache:
            self.hits += 1
            return self.cache[key]['data']
        if self.requests >= self.limit or self.stopped:
            raise Unavailable
        time.sleep(max(self.next_call - time.monotonic(), 0))
        self.next_call = time.monotonic() + (1.1 if 'search' in route else 0.35)
        self.requests += 1
        try:
            req = request.Request(url, headers={'User-Agent': 'ImagingFolio-ReferenceAudit/1.0',
                                               'Accept': 'application/json'})
            try:
                with request.urlopen(req, timeout=30 if 'search' in route else 10) as response:
                    raw = response.read(4_000_001)
                    if len(raw) > 4_000_000:
                        raise ValueError('Oversized metadata response')
                    data = decode(route, json.loads(raw))
            except error.HTTPError as exc:
                if exc.code in (403, 429):
                    self.stopped = True
                if exc.code != 404 or route not in ('work', 'refs', 'datacite'):
                    raise
                # Many valid DOI registrations live outside Crossref.
                data = {}
        except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError,
                TypeError, AttributeError) as exc:
            self.errors += 1
            issue = route + ':' + str(getattr(exc, 'code', type(exc).__name__))
            self.issue_counts[issue] = self.issue_counts.get(issue, 0) + 1
            self.streak += 1
            self.stopped |= self.streak >= 3
            raise Unavailable from exc
        self.streak = 0
        self.cache[key] = {'checked': self.day.isoformat(), 'data': data}
        return data

    def work(self, identifier, refs=False):
        if not refs and re.fullmatch(r'10\.48550/arxiv\.\d{4}\.\d{4,5}', identifier):
            found = self.get('datacite', 'https://api.datacite.org/dois/' + identifier)
        else:
            found = self.get('refs' if refs else 'work', CROSSREF + '/' + parse.quote(identifier, safe='/'))
        if found and found['doi'] != identifier:
            raise Unavailable
        return found

    def bibliography(self, paper):
        identifier, med = identifiers(paper)
        work = self.work(identifier, refs=True) if identifier else {}
        if work.get('title') and paper.get('title') and similarity(work['title'], paper['title']) < .6:
            return 'identity-uncertain', 0, []
        refs = work.get('refs', [])
        if med and not any(usable(r['title']) for r in refs):
            index = self.get('med-refs', f'{EUROPE}/MED/{med}/references?format=json&pageSize=100')
            if index['refs']:
                return 'europe-pmc-index', index['total'], index['refs']
        return 'crossref', work.get('total', 0), refs

    def search(self, title):
        params = {'query.bibliographic': title, 'rows': 5, 'select': 'DOI,title,author,issued,relation'}
        crossref = self.get('search', CROSSREF + '?' + parse.urlencode(params))
        params = {'query': f'TITLE:"{norm(title)}" AND SRC:MED', 'format': 'json', 'pageSize': 5}
        med = self.get('med-search', EUROPE + '/search?' + parse.urlencode(params))
        return crossref, med


def usable(title):
    text = norm(title)
    return len(text) >= 20 and len(text.split()) >= 4


def align(ref, candidate):
    return similarity(ref['title'], candidate.get('title', '')), author_match(
        ref['author'], candidate.get('authors', []))


def distinct_dois(left, right):
    # A dropped character, transposition or simple substitution can explain a typo.
    match = SequenceMatcher(None, left, right, autojunk=False)
    common = sum(block.size for block in match.get_matching_blocks())
    return match.ratio() < .90 and max(len(left), len(right)) - common >= 2


def assess(ref, client):
    identifier = ref['doi']
    arxiv = re.fullmatch(r'10\.48550/arxiv\.(\d{4}\.\d{4,5})(?:v\d+)?', identifier)
    eprint = ref.get('eprint', '')
    if arxiv and re.fullmatch(r'\d{4}\.\d{4,5}', eprint) and eprint != arxiv[1]:
        # Internal identifier contradiction. It could just be an unedited citation template.
        return 'mismatches', dict(kind='arxiv-identifier', index=ref['index'], title=ref['title'],
                                  asserted=ref['asserted'], doi=identifier, matchedTitle='',
                                  titleSimilarity=None, authorMatch=None, alternativeDoi='',
                                  url='https://arxiv.org/abs/' + arxiv[1],
                                  eprint=eprint, eprintUrl='https://arxiv.org/abs/' + eprint)
    actual = client.work(identifier) if identifier else {}
    score, author = align(ref, actual)
    if score >= .9 and author is not False:
        return 'verified', None
    return verify_reference(ref, actual, *client.search(ref['title']))


def verify_reference(ref, actual, crossref=(), med=()):
    """Check one structured citation against supplied public records without making requests."""
    identifier = ref['doi']
    if not usable(ref['title']) or (actual and (not identifier or actual['doi'] != identifier)):
        return 'unresolved', None
    score, author = align(ref, actual)
    if score >= .9 and author is not False:
        return 'verified', None
    similar = {}
    for item in (*crossref, *med):
        if item['doi'] and similarity(ref['title'], item['title']) >= .86:
            similar.setdefault(item['doi'], item)
    evidence = {key: ref[key] for key in ('index', 'title', 'doi', 'asserted')}
    evidence.update(matchedTitle=actual.get('title', ''), titleSimilarity=round(score, 3),
                    authorMatch=author, alternativeDoi='', url=(
                        'https://doi.org/' + parse.quote(identifier, safe='/') if identifier else
                        CROSSREF + '?' + parse.urlencode({'query.bibliographic': ref['title']})))
    if len(similar) > 1:
        return 'unresolved', dict(evidence, kind='ambiguous')
    candidate = next(iter(similar.values()), {})
    other = candidate.get('doi', '')
    match, credited = align(ref, candidate)
    dated = ref['year'] and candidate.get('year') and abs(ref['year'] - candidate['year']) <= 1
    if not actual:
        if match >= .94 and credited and (not identifier or identifier == other) and (
                ref['asserted'] != 'index' or candidate in crossref):
            return 'verified', None
        if not similar:
            return 'unresolved', dict(evidence, kind='unlocated')
        return 'unresolved', dict(evidence, kind='possible-match', alternativeDoi=other)
    if not actual['title'] or author is None:
        return 'unresolved', None
    if author and score >= .8:
        return 'verified', None
    if other and other != identifier:
        evidence.update(alternativeDoi=other, alternativeTitle=candidate['title'])
        if other in actual.get('related', []) or identifier in candidate.get('related', []):
            return 'unresolved', dict(evidence, kind='related-version')
    if (round(score, 3) < .35 and not author and ref['asserted'] in ('publisher', 'explicit')
            and match >= .95 and credited and dated and len(norm(ref['title']).split()) >= 6
            and other and distinct_dois(identifier, other)):
        # A second index must carry the same substitute DOI, title and author, not just a hit.
        def supports(item):
            ratio, byline = align(ref, item)
            return item['doi'] == other and ratio >= .95 and byline and item['year'] \
                and abs(item['year'] - ref['year']) <= 1
        if any(map(supports, crossref)) and any(map(supports, med)):
            return 'conflicts', dict(evidence, kind='conflict')
    if (score < .45 and not author) or (score >= .94 and not author):
        return 'mismatches', dict(evidence, kind='author' if score >= .94 else 'metadata')
    return 'unresolved', None


BIB_START = re.compile(r'@(?:article|inproceedings|conference|book|incollection|misc|techreport)'
                       r'\s*\{\s*[^,{}]{1,120},', re.I)
BIB_FIELD = re.compile(r'\b(title|author|year|doi|archiveprefix|eprint|journal)\s*=\s*'
                       r'(\{(?:[^{}]|\{[^{}]*\})*\}|"[^"]+"|\d{4}\b)', re.I)


def readme_references(text):
    """Extract explicit BibTeX fields only. Never pair an arbitrary URL with nearby prose."""
    starts = list(BIB_START.finditer(text))
    refs = []
    for i, entry in enumerate(starts, 1):
        body = text[entry.end():starts[i].start() if i < len(starts) else len(text)]
        depth = 1
        for j, char in enumerate(body):
            depth += int(char == '{') - int(char == '}')
            if not depth:
                body = body[:j]
                break
        fields = {}
        for match in BIB_FIELD.finditer(body):
            key, value = match.groups()
            key = key.lower()
            if key in fields:
                fields.clear()
                break
            fields[key] = clean(value.strip('{}"').replace('{', '').replace('}', ''))
        title = fields.get('title', '')
        author = re.split(r'\s+and\s+', fields.get('author', ''), flags=re.I)[0].split(',')[0]
        if not usable(title) or not author or re.search(r'https?://|@|```', title, re.I):
            continue
        eprint = fields.get('eprint', '') if fields.get('archiveprefix', '').casefold() == 'arxiv' else ''
        match = re.search(r'\barxiv:\s*(\d{4}\.\d{4,5})\b', fields.get('journal', ''), re.I)
        eprint = re.sub(r'v\d+$', '', eprint) or (match[1] if match else '')
        stated = doi(fields.get('doi'))
        inferred = '10.48550/arxiv.' + eprint if re.fullmatch(r'\d{4}\.\d{4,5}', eprint) else ''
        refs.append(dict(index=i, title=title, author=author, year=year(fields.get('year')),
                         doi=stated or inferred, asserted='explicit' if stated and not depth else 'excerpt',
                         eprint=eprint))
    return refs


def read_projects(data, observe=None):
    """Only read local, published GitHub excerpts from shards named in the signals manifest."""
    manifest = json.loads((data / 'research-signals.json').read_text(encoding='utf-8'))
    if manifest.get('schema') != 'research-monitor-signals-source-v1':
        raise ValueError('Invalid signals manifest')
    stats = dict(publicProjects=0, readmeExcerpts=0, bibtexExcerpts=0, usableProjects=0, projectCitations=0)
    projects = {}
    count = 0
    for shard in manifest['shards']:
        path = shard['path']
        if not re.fullmatch(r'research-signals/[a-f0-9]{64}\.json', path):
            raise ValueError('Invalid signal shard name')
        contents = (data / path).read_bytes()
        if hashlib.sha256(contents).hexdigest() != shard['sha256']:
            raise ValueError('Signal shard did not pass checksum')
        rows = json.loads(contents)
        if len(rows) != shard['count']:
            raise ValueError('Incomplete signal shard')
        count += len(rows)
        for row in rows:
            if row.get('sourceId') != 'github-public' or row.get('kind') != 'github':
                continue
            key = row['id']
            full_name = str(row.get('fullName', ''))
            if (not re.fullmatch(r'[\w.-]+/[\w.-]+', full_name) or key != 'github:' + full_name.lower()
                    or row.get('url', '').lower() != 'https://github.com/' + full_name.lower()):
                continue
            stats['publicProjects'] += 1
            text = row.get('readmeExcerpt') or ''
            refs = readme_references(text) if '@' in text else []
            if observe:
                observe(row, refs)
            if not text.strip():
                continue
            stats['readmeExcerpts'] += 1
            stats['bibtexExcerpts'] += int(bool(re.search(r'@\w+\s*[{(]', text)))
            if refs:
                stats['projectCitations'] += len(refs)
                projects[key] = dict(id=key, readmeHash=hashlib.sha256(text.encode()).hexdigest(),
                                     readmeRefs=refs)
    if count != manifest['totalRecords']:
        raise ValueError('Incomplete signals manifest')
    stats['usableProjects'] = len(projects)
    return projects, stats


def identifiers(paper):
    if paper['id'].lower().startswith('arxiv:'):
        return '', ''
    return doi(paper.get('doi')), pmid(paper.get('pmid'))


def audit(paper, client, limit):
    if 'readmeRefs' in paper:
        refs = paper['readmeRefs']
        source, total = 'github-readme', len(refs)
    else:
        source, total, refs = client.bibliography(paper)
    claimed, titles = set(), set()
    unique = []
    for ref in refs:
        title = norm(ref['title'])
        if not usable(title) or title in titles or ref['doi'] in claimed:
            continue
        titles.add(title)
        if ref['doi']:
            claimed.add(ref['doi'])
        unique.append(ref)
    # Spread a bounded sample across the list instead of always testing its first entries.
    count = min(limit, len(unique))
    sample = [unique[(2 * i + 1) * len(unique) // (2 * count)] for i in range(count)]
    identifier, med = identifiers(paper)
    result = dict(id=paper['id'], checked=client.day.isoformat(), doi=identifier, pmid=med,
                  source=source, total=total, usableTitles=len(unique), evidence=[],
                  **{key: 0 for key in COUNTS})
    if 'readmeHash' in paper:
        result['readmeHash'] = paper['readmeHash']
    used = set()
    for ref in sample:
        category, evidence = assess(ref, client)
        if category == 'conflicts':
            pair = {ref['doi'], evidence['alternativeDoi']}
            if pair & used:
                category = 'mismatches'
                evidence['kind'] = 'shared-identifier'
            used.update(pair)
        result['sampled'] += 1
        result[category] += 1
        if evidence:
            result['evidence'].append(evidence)
    return result


def run(papers, previous, client, max_papers, per_paper, refresh_days=90, data=None, max_projects=2):
    today = client.day.isoformat()
    eligible = {}
    for paper in papers:
        key = paper['id']
        if not isinstance(key, str) or not key or key in eligible:
            raise ValueError('Missing or duplicate paper ID')
        if any(identifiers(paper)) and str(paper.get('publishedAt') or '')[:10] <= today:
            eligible[key] = paper
    projects, stats = read_projects(data) if data else ({}, {})
    eligible.update(projects)
    previous = previous or {'version': VERSION, 'records': []}
    if previous.get('version') != VERSION:
        raise ValueError('Incompatible previous reference report')
    records = {}
    for item in previous['records']:
        key = item['id']
        if (key in eligible and (item['doi'], item['pmid']) == identifiers(eligible[key])
                and item.get('readmeHash') == eligible[key].get('readmeHash')):
            if item['checked'] > today or key in records:
                raise ValueError('Future-dated or duplicate previous result')
            records[key] = item
    # Keep both new papers and older work moving, even with high daily intake.
    unseen = [paper for key, paper in eligible.items() if key not in records and key not in projects]
    stale = sorted((eligible[key] for key, item in records.items()
                    if key not in projects and
                    (client.day - date.fromisoformat(item['checked'])).days >= refresh_days),
                   key=lambda p: records[p['id']]['checked'])
    unseen.sort(key=lambda p: str(p.get('publishedAt') or '')[:10])
    unseen.sort(key=lambda p: p.get('scope') != 'core')
    queue = unseen[:max_papers // 2]
    queued = {p['id'] for p in queue}
    queue.extend(sorted((p for p in unseen if p['id'] not in queued),
                        key=lambda p: str(p.get('publishedAt') or '')[:10], reverse=True))
    if stale:
        n = min(len(stale), max(1, max_papers // 5))
        queue = stale[:n] + queue + stale[n:]
    # A handful of persistent upstream errors must not monopolise a daily batch.
    deferred = {k: d for k, d in previous.get('deferred', {}).items()
                if k in eligible and 0 <= (client.day - date.fromisoformat(d)).days < 3}
    queue.sort(key=lambda p: deferred.get(p['id'], ''))
    project_queue = [p for k, p in projects.items() if k not in records or
                     (client.day - date.fromisoformat(records[k]['checked'])).days >= refresh_days]
    project_queue.sort(key=lambda p: (deferred.get(p['id'], ''),
                                      records.get(p['id'], {}).get('checked', ''), p['id']))
    completed = attempts = 0
    for paper in project_queue[:max_projects] + queue[:max_papers]:
        if client.stopped or client.requests >= client.limit:
            break
        attempts += 1
        try:
            item = audit(paper, client, per_paper)
        except Unavailable:
            deferred[paper['id']] = today
            continue  # Do not discard a previous check when the provider or budget fails.
        deferred.pop(paper['id'], None)
        records[item['id']] = item
        completed += 1
    entries = sorted(records.values(), key=lambda r: r['id'])
    project_results = [r for r in entries if r['id'] in projects]
    stats.update(projectRecords=len(project_results),
                 projectSampled=sum(r['sampled'] for r in project_results))
    summary = dict(eligible=len(eligible), records=len(entries), attempted=attempts, completed=completed,
                   noUsableTitles=sum(not r['usableTitles'] for r in entries),
                   requests=client.requests, errors=client.errors, issues=client.issue_counts,
                   cacheHits=client.hits, **stats,
                   unlocated=sum(e['kind'] == 'unlocated' for r in entries for e in r['evidence']),
                   **{k: sum(r[k] for r in entries) for k in COUNTS})
    return dict(version=VERSION, checked=today, summary=summary, records=entries, deferred=deferred)


DOI_TEXT = re.compile(r'(?<![\w.])10\.\d{4,9}/[-\w.()/:;+#%]+', re.I)
ARXIV_TEXT = re.compile(r'\barxiv(?:\.org/(?:abs|pdf|html)/|\s*[:.]\s*)'
                        r'(\d{4}\.\d{4,5})(?:v\d+)?\b', re.I)
ARXIV_DOI = re.compile(r'10\.48550/arxiv\.(\d{4}\.\d{4,5})(?:v\d+)?', re.I)


def arxiv_doi(value):
    found = re.fullmatch(r'(?:arxiv:)?(\d{4}\.\d{4,5})(?:v\d+)?', str(value or ''), re.I)
    return '10.48550/arxiv.' + found[1] if found else ''


def clean_id(identifier):
    key = doi(identifier)
    match = ARXIV_DOI.fullmatch(key)
    return arxiv_doi(match[1]) if match else key


def links(text):
    """Pointers in prose are leads. Do not associate them with adjacent titles."""
    for match in DOI_TEXT.finditer(text):
        item = match.group().rstrip('.,:;')
        while item.endswith(')') and item.count(')') > item.count('('):
            item = item[:-1]
        if key := clean_id(item):
            yield key
    for match in ARXIV_TEXT.finditer(text):
        yield arxiv_doi(match[1])


def put_unique(index, key, row):
    if not key:
        return
    if key not in index:
        index[key] = row
    elif index[key] is not row:
        index[key] = None  # An ambiguous identifier never resolves to the first match.


class LocalIndex:
    def __init__(self, papers):
        self.by_id, self.by_title, self.by_med = {}, {}, {}
        self.local = Counter({k: 0 for k in ('papers', 'projects', 'noMaterials', 'identifiers',
                                             'indexedMatches', 'ambiguous', 'notInIndex', 'bibtexEntries')})
        self.bib, self.pointers = {}, {}
        for paper in papers:
            identifier, med = identifiers(paper)
            preprint = arxiv_doi(paper.get('arxivId') or paper['id'])
            title = clean(paper.get('title'))
            row = dict(doi=identifier or preprint, title=title,
                       authors=[v.get('name', '') for v in (paper.get('authors') or [])
                                if isinstance(v, dict)], year=year((paper.get('publishedAt') or '')[:4]),
                       pmid=med)
            put_unique(self.by_id, identifier or preprint, row)
            put_unique(self.by_med, med, row)
            put_unique(self.by_title, norm(title), row)
        for paper in papers:
            text = '\n'.join(dict.fromkeys(v for v in (
                paper.get('abstract'), paper.get('originalAbstract')) if isinstance(v, str)))
            refs = readme_references(text) if '@' in text else []
            if refs:
                self.bib[paper['id']] = refs
            own = {clean_id(paper.get('doi')), arxiv_doi(paper.get('arxivId') or paper['id'])}
            self.observe('paper', paper['id'], text, refs, own)

    def project(self, row, refs):
        text = '\n'.join(str(v or '') for v in (
            row.get('summary'), row.get('readmeExcerpt'), *(row.get('relatedUrls') or [])))
        self.observe('project', row['id'], text, refs, set())

    def observe(self, kind, item, text, refs, own):
        keys = {k for k in links(text) if k} | {clean_id(r['doi']) for r in refs if r['doi']}
        keys.difference_update(own)
        if keys:
            self.pointers[item] = (kind, sorted(keys))
        values = self.local
        values[kind + 's'] += 1
        materials = bool(text.strip())
        values[kind + 'RecordsWithMaterials'] += int(materials)
        values[kind + 'RecordsWithLinks'] += int(bool(keys))
        values[kind + 'Identifiers'] += len(keys)
        values[kind + 'BibtexEntries'] += len(refs)
        values['bibtexEntries'] += len(refs)
        values['identifiers'] += len(keys)
        values['noMaterials'] += int(not materials)
        for key in keys:
            result = ('notInIndex' if key not in self.by_id else
                      'indexedMatches' if self.by_id[key] else 'ambiguous')
            values[result] += 1
            values[kind + result[0].upper() + result[1:]] += 1


def pointer_stats(local, known, store):
    for suffix in ('RegistryQueries', 'RegistryMatches'):
        for source in ('paper', 'project'):
            local.local[source + suffix] = 0
    for source, keys in local.pointers.values():
        for key in keys:
            kind = 'datacite' if ARXIV_DOI.fullmatch(key) else 'work'
            if key in known[kind]:
                row = store.get(kind, key)
                local.local[source + 'RegistryQueries'] += 1
                if row and clean_id(row['doi']) == key and usable(row['title']):
                    local.local[source + 'RegistryMatches'] += 1


def cached(client, route, url):
    key = hashlib.sha256((route + ' ' + url).encode()).hexdigest()
    if key in client.cache:
        client.hits += 1
        value = client.cache[key]['data']
        if value and isinstance(value, dict):
            return dict(value, _checked=client.cache[key]['checked'])
        return value
    return None


def batches_by_source(queue, known, priority):
    """Give new IDs the first slot, then alternate Crossref and NCBI retrieval."""
    for urgent in (True, False):
        items = [item for item in queue if (item['id'] in priority) == urgent]
        pairs = [identifiers(item) for item in items]
        by_doi = batches(i for i, _ in pairs if i and i not in known['refs'])
        by_med = batches(i for _, i in pairs if i and i not in known['pubmed'])
        for doi_ids, pmids in zip_longest(by_doi, by_med):
            if doi_ids:
                yield 'refs', doi_ids
            if pmids:
                yield 'pubmed', pmids


def registry_sources(paper, client, store, known, local):
    """Fetch cached reference lists, rejecting a different parent work."""
    key = paper['id']
    if 'readmeRefs' in paper:
        yield 'github-readme', len(paper['readmeRefs']), paper['readmeRefs']
        return
    if key in local.bib:
        yield 'abstract-bibtex', len(local.bib[key]), local.bib[key]
    identifier, med = identifiers(paper)
    if identifier:
        item = store.get('refs', identifier) if identifier in known['refs'] else None
        if item is None:
            item = cached(client, 'refs', CROSSREF + '/' + parse.quote(identifier, safe='/'))
        if item is not None:
            if item.get('title') and paper.get('title') and similarity(item['title'], paper['title']) < .6:
                yield 'identity-uncertain', 0, []
            elif item:
                yield 'crossref', item['total'], item['refs']
            else:
                yield 'not-indexed', 0, []
    if med:
        if med in known['pubmed']:
            item = store.get('pubmed', med)
            if item.get('title') and paper.get('title') and similarity(item['title'], paper['title']) < .6:
                yield 'identity-uncertain', 0, []
            elif item:
                yield 'pubmed-index', item['total'], item['refs']
            else:
                yield 'not-indexed', 0, []
        found = cached(client, 'med-refs', f'{EUROPE}/MED/{med}/references?format=json&pageSize=100')
        if found is not None:
            yield 'europe-pmc-index', found['total'], found['refs']


def active_work_queue(queue, client, store, known, local, priority):
    """Deduplicate by target and favour newly added works, then shared references."""
    todo = {kind: Counter() for kind in ('work', 'medwork', 'datacite')}
    for item, (_, keys) in local.pointers.items():
        for key in keys:
            kind = 'datacite' if ARXIV_DOI.fullmatch(key) else 'work'
            if key not in known[kind]:
                todo[kind][key] += 2_000_000 if item in priority else 1_000
    for item in queue:
        weight = 1_000_000 if item['id'] in priority else 1
        for _, _, refs in registry_sources(item, client, store, known, local):
            for ref in refs:
                med = pmid(ref.get('pmid'))
                if med and med not in known['medwork'] and not local.by_med.get(med):
                    todo['medwork'][med] += weight
                key = clean_id(ref['doi'])
                if key and not ARXIV_DOI.fullmatch(key) and key not in known['work'] and not local.by_id.get(key):
                    todo['work'][key] += weight if ref.get('title') else .01 * weight
    pairs = (batches((k for k, _ in todo[kind].most_common()),
                     80 if kind == 'datacite' else 180) for kind in todo)
    for groups in zip_longest(*pairs):
        for kind, ids in zip(todo, groups):
            if ids:
                yield kind, ids


def replenish(queue, client, store, known, local, priority, deferred, previous):
    today = client.day.isoformat()
    tasks = 0
    if not client.limit:
        return tasks
    handlers = {'refs': decode, 'pubmed': pubmed_record, 'work': decode, 'medwork': pubmed_work,
                'datacite': decode}
    # If an ephemeral runner lost its cache, visit uncrawled sources first.
    pending = sorted(queue, key=lambda p: (deferred.get(p['id'], ''), p['id'] in previous))
    by_identifier = {v: p['id'] for p in pending for v in identifiers(p) if v}

    def execute(kind, ids):
        count = store.fetch(kind, ids, client, handlers[kind])
        if count is None:
            if kind in ('refs', 'pubmed'):
                for v in ids:
                    deferred[by_identifier[v]] = today
            return
        known[kind].update(ids)
        if kind in ('refs', 'pubmed'):
            for v in ids:
                deferred.pop(by_identifier[v], None)

    # Reserve part of each run to check targets and advance alternate lookups.
    allowance = max(1, (client.limit * 2) // 3)
    for kind, ids in batches_by_source(pending, known, priority):
        if client.stopped or client.requests >= allowance:
            break
        tasks += len(ids)
        execute(kind, ids)
    if client.stopped or client.requests >= client.limit:
        return tasks
    work_budget = client.limit if client.limit < 6 else client.limit - min(4, client.limit // 6)
    for kind, ids in active_work_queue(queue, client, store, known, local, priority):
        if client.stopped or client.requests >= work_budget:
            break
        execute(kind, ids)
    return tasks


def link_indexes(store, known):
    """Make PMID metadata useful to DOI citations without fetching it twice."""
    mapped = {}
    for med in sorted(known['medwork']):
        row = store.get('medwork', med)
        if row and row['pmid'] == med and row['title']:
            put_unique(mapped, clean_id(row.get('doi')), row)
    return mapped


def uncertain_byline(ref, actual):
    # A large consortium may credit the collective in one index and named members in another.
    group = r'\b(collaborators?|consortium|group|committee|network|society|association|team|study|collaboration|council|investigators)\b'
    if ref['asserted'] not in ('publisher', 'explicit') or actual.get('pmid'):
        # PubMed bylines can list a consortium instead of its named members.
        # Seek the DOI registration before elevating a byline-only difference.
        return True
    authors = actual.get('authors', [])
    if any(re.search(group, author, re.I) for author in [ref['author'], *authors]):
        return True
    # Initials, minor misspellings and inverted forename/surname are not independent evidence.
    left = name_parts(ref['author'])
    right = name_parts(authors[0]) if authors else set()
    return (not left or not right or any(
        min(len(x), len(y)) >= 4 and (
            x.startswith(y) or y.startswith(x) or SequenceMatcher(None, x, y).ratio() >= .85)
        for x in left for y in right))


def source_result(paper, source, total, refs, client, store, known, local, mapped, allow_search=False,
                  confirmed=None):
    identifier, med = identifiers(paper)
    result = dict(id=paper['id'], checked=client.day.isoformat(), doi=identifier, pmid=med, source=source,
                  total=total, usableTitles=0, evidence=[], localChecks=0, identifierMatches=0,
                  **{k: 0 for k in COUNTS})
    if 'readmeHash' in paper:
        result['readmeHash'] = paper['readmeHash']
    if source in ('crossref', 'pubmed-index'):
        kind, key = ('refs', identifier) if source == 'crossref' else ('pubmed', med)
        if key in known[kind]:
            result['checked'] = store.checked(kind, key)
    used, seen, titles = set(), set(), set()
    for ref in refs:
        key = clean_id(ref['doi'])
        cited_med = pmid(ref.get('pmid'))
        actual = local.by_id.get(key) if key else local.by_med.get(cited_med)
        in_index = bool(actual)
        if not actual and key:
            actual = mapped.get(key)
            if key in known['work']:
                actual = store.get('work', key) or actual
            if key in known['datacite']:
                actual = store.get('datacite', key) or actual
        if not actual and cited_med in known['medwork']:
            actual = store.get('medwork', cited_med)
        if not actual and key and key not in known['work']:
            if ARXIV_DOI.fullmatch(key):
                actual = cached(client, 'datacite', 'https://api.datacite.org/dois/' + key)
            else:
                actual = cached(client, 'work', CROSSREF + '/' + parse.quote(key, safe='/'))
        if actual and ((key and clean_id(actual['doi']) != key) or
                       (cited_med and actual.get('pmid') and actual['pmid'] != cited_med)):
            actual = None
        result['identifierMatches'] += bool(actual)
        if actual and actual.get('_checked'):
            result['checked'] = min(result['checked'], actual['_checked'])
        if 'citation' in ref:
            # PubMed's Citation is free text. Never infer contradictions from parsing prose.
            # Require a complete registered title in the original citation and a matching
            # surname before counting it as a verified citation.
            if not actual or not usable(actual.get('title')):
                continue
            title = norm(actual['title'])
            if (key and key in seen) or title in titles:
                continue
            before, found, _ = (' ' + norm(ref['citation']) + ' ').partition(' ' + title + ' ')
            category = ('verified' if found and author_match(before, actual.get('authors', []))
                        else 'unresolved')
            evidence = None
        else:
            if not usable(ref['title']):
                continue
            title = norm(ref['title'])
            if (key and key in seen) or title in titles:
                continue
            contradiction = (ARXIV_DOI.fullmatch(key) and ref.get('eprint') and
                             arxiv_doi(ref['eprint']) and arxiv_doi(ref['eprint']) != key)
            if contradiction:
                category, evidence = assess(ref, None)
            elif actual:
                category, evidence = verify_reference(ref, actual)
                if category == 'mismatches' and uncertain_byline(ref, actual) and (
                        evidence['kind'] == 'author' or evidence['titleSimilarity'] >= .35):
                    category, evidence = 'unresolved', None
                if allow_search and category == 'mismatches' and ref['asserted'] in ('publisher', 'explicit'):
                    try:
                        category, evidence = verify_reference(ref, actual, *client.search(ref['title']))
                    except Unavailable:
                        pass
            else:
                candidate = local.by_title.get(title)
                if candidate and candidate['doi'] and ref['asserted'] != 'index' and not key:
                    category, evidence = verify_reference(ref, {}, [candidate])
                    in_index = True
                else:
                    try:
                        if not allow_search:
                            raise Unavailable
                        category, evidence = assess(ref, client)
                    except Unavailable:
                        result['usableTitles'] += 1
                        titles.add(title)
                        if key:
                            seen.add(key)
                        continue
        result['usableTitles'] += 1
        titles.add(title)
        if key:
            seen.add(key)
        if category == 'conflicts':
            pair = {ref['doi'], evidence['alternativeDoi']}
            if pair & used:
                category, evidence['kind'] = 'mismatches', 'shared-identifier'
            used.update(pair)
        if (confirmed is not None and category == 'verified' and actual and key
                and actual.get('_checked') and not in_index
                and author_match(ref['author'], actual.get('authors', []))):
            confirmed[ref['index']] = (key, title)
        result[category] += 1
        result['sampled'] += 1
        result['localChecks'] += int(in_index)
        if evidence:
            if evidence['kind'] == 'author' and actual:
                evidence.update(claimedAuthor=ref['author'][:120],
                                registeredAuthors=', '.join(actual.get('authors', [])[:3])[:240])
            result['evidence'].append(evidence)
    return result


def current_evidence(item):
    # Older scans predate the group-byline guard. Keep their counts and independent
    # findings, but do not let an undocumented byline discrepancy override fresh data.
    dropped = [e for e in item['evidence'] if e['kind'] == 'author' and
               (not e.get('claimedAuthor') or not e.get('registeredAuthors'))]
    if not dropped:
        return item
    n = min(len(dropped), item['mismatches'])
    return dict(item, mismatches=item['mismatches'] - n, unresolved=item['unresolved'] + n,
                evidence=[e for e in item['evidence'] if e not in dropped])


def publisher_correction(old, new, confirmed):
    """Require a newer registry match for each disappearing publisher discrepancy."""
    if (not confirmed or old['source'] != 'crossref' or new['source'] != 'crossref'
            or new['checked'] <= old['checked'] or new['total'] < old['total']
            or new['sampled'] < old['sampled'] or new['verified'] <= old['verified']):
        return False
    def disputed(row):
        return {(e.get('index'), clean_id(e['doi']), norm(e['title']), e['kind'])
                for e in row['evidence'] if e['kind'] in
                ('conflict', 'metadata', 'author', 'shared-identifier', 'arxiv-identifier')}
    prior = disputed(old)
    if len(prior) != old['mismatches'] + old['conflicts']:
        return False
    cleared = prior - disputed(new)
    # Reordering, a different bibliography, or a failed lookup is insufficient.
    return bool(cleared) and all(
        i in confirmed and (confirmed[i][0] == key or confirmed[i][1] == title)
        for i, key, title, _ in cleared)


def reference_status(rows, eligible, deferred):
    stats = Counter({k: 0 for k in ('complete', 'pending', 'failed', 'noBibliography', 'noUsableTitles',
                                    'partial', 'retrieved', 'withBibliography', 'withChecks', 'identified',
                                    'checked', 'verified', 'unresolved', 'mismatches', 'conflicts',
                                    'usableTitles', 'identifierMatches', 'localChecks', 'identityUncertain',
                                    'notIndexed', 'crossref', 'pubmed', 'europePmc')})
    stats['eligible'] = len(eligible)
    for key in eligible:
        item = rows.get(key)
        if item is None:
            stats['failed' if key in deferred else 'pending'] += 1
            continue
        stats['retrieved'] += 1
        stats['identityUncertain'] += item['source'] == 'identity-uncertain'
        stats['notIndexed'] += item['source'] == 'not-indexed'
        stats['withBibliography'] += item['total'] > 0
        stats['withChecks'] += item['sampled'] > 0
        stats['identified'] += item['total']
        stats['checked'] += item['sampled']
        for source, name in [('crossref', 'crossref'), ('pubmed-index', 'pubmed'),
                             ('europe-pmc-index', 'europePmc')]:
            stats[name] += int(source in item.get('sources', [item['source']]))
        for field in (*COUNTS[1:], 'usableTitles', 'identifierMatches', 'localChecks'):
            stats[field] += item.get(field, 0)
        if not item['total']:
            stats['noBibliography'] += 1
        elif not item['usableTitles']:
            stats['noUsableTitles'] += 1
        elif item['sampled'] < item['total']:
            stats['partial'] += 1
        else:
            stats['complete'] += 1
    return dict(stats)


def run_full(papers, previous, client, store, data=None, priority=()):
    """Scan all input material. Never mistake a missing bibliography for a passed check."""
    today = client.day.isoformat()
    ids = {p['id'] for p in papers if isinstance(p['id'], str) and p['id'].strip()}
    if len(ids) != len(papers):
        raise ValueError('Missing or duplicate paper ID')
    local = LocalIndex(papers)
    projects, stats = read_projects(data, local.project) if data else ({}, {})
    eligible = {p['id']: p for p in papers if any(identifiers(p)) or p['id'] in local.bib}
    if set(eligible) & set(projects):
        raise ValueError('Duplicate project and paper ID')
    active = {**projects, **eligible}
    previous = previous or {'version': VERSION, 'records': []}
    if previous.get('version') != VERSION:
        raise ValueError('Incompatible previous reference report')
    prior = {}
    for item in previous['records']:
        key = item['id']
        if (key in active and identifiers(active[key]) == (item['doi'], item['pmid'])
                and item.get('readmeHash') == active[key].get('readmeHash')):
            if item['checked'] > today or key in prior:
                raise ValueError('Future-dated or duplicate previous result')
            prior[key] = current_evidence(item)
    deferred = {k: d for k, d in previous.get('deferred', {}).items()
                if k in active and 0 <= (client.day - date.fromisoformat(d)).days < 3}
    priority = set(priority)
    queue = sorted(active.values(), key=lambda p: (p['id'] not in priority, p['id'] not in projects,
                                                    p['id'] in prior, p['id']))
    known = {kind: store.keys(kind) for kind in ('refs', 'pubmed', 'work', 'medwork', 'datacite')}
    tasks = replenish(queue, client, store, known, local, priority, deferred, prior)
    pointer_stats(local, known, store)
    mapped = link_indexes(store, known)
    results = {}
    count_sources = Counter()
    for paper in queue:
        key = paper['id']
        old = prior.get(key)
        available = list(registry_sources(paper, client, store, known, local))
        # Use Europe PMC for missing bibliographies and title-only rescue. Never label
        # an index-generated DOI as an assertion by the paper's authors.
        identifier, med = identifiers(paper)
        if (med and not any(r[2] for r in available) and not client.stopped and
                client.requests < client.limit and not any(r[0] == 'identity-uncertain' for r in available)):
            try:
                found = client.get('med-refs', f'{EUROPE}/MED/{med}/references?format=json&pageSize=100')
                available.append(('europe-pmc-index', found['total'], found['refs']))
            except Unavailable:
                deferred[key] = today
        options = []
        confirmed = {} if old and (old['conflicts'] or old['mismatches']) else None
        for source, total, refs in available:
            count_sources[source] += len(refs)
            row = source_result(paper, source, total, refs, client, store, known, local, mapped,
                                confirmed=confirmed if source == 'crossref' and identifier in known['refs'] else None,
                                allow_search=(key in projects or key in priority or
                                              not client.stopped and client.requests < client.limit))
            options.append(row)
        if not options:
            if old:
                results[key] = old
            continue
        # Publisher and index lists can overlap almost completely. Use ONE list per work
        # for report totals and preserve stronger earlier evidence when lookups fail.
        def quality(item):
            return (item['conflicts'], item['mismatches'], item['sampled'], item['usableTitles'],
                    item['total'], item['source'] != 'not-indexed')
        best = max(options, key=quality)
        if (old and quality(old) > quality(best)
                and not any(r['source'] == 'identity-uncertain' or publisher_correction(old, r, confirmed)
                            for r in options)):
            best = dict(old)
        best['sources'] = sorted(set([best['source']] + [r['source'] for r in options]))
        results[key] = best
    entries = sorted(results.values(), key=lambda r: r['id'])
    online = reference_status(results, eligible, deferred)
    projects_online = reference_status(results, projects, deferred)
    stats.update(projectRecords=projects_online['retrieved'], projectSampled=projects_online['checked'])
    online.update(crossrefEntries=count_sources['crossref'], pubmedEntries=count_sources['pubmed-index'],
                  europePmcEntries=count_sources['europe-pmc-index'],
                  withoutIdentifiers=len(papers) - len(eligible),
                  crossrefQueries=sum(identifiers(p)[0] in known['refs'] for p in papers),
                  pubmedQueries=sum(identifiers(p)[1] in known['pubmed'] for p in papers))
    summary = dict(eligible=len(active), records=len(entries), attempted=tasks,
                   completed=len(entries), noUsableTitles=sum(not r['usableTitles'] for r in entries),
                   requests=client.requests, errors=client.errors, issues=client.issue_counts,
                   cacheHits=client.hits, **stats, local=dict(local.local), online=online,
                   projectOnline=projects_online, priority=len(priority & (ids | set(projects))),
                   unlocated=sum(e['kind'] == 'unlocated' for r in entries for e in r['evidence']),
                   **{k: sum(r[k] for r in entries) for k in COUNTS})
    report = dict(version=VERSION, checked=today, summary=summary, records=entries, deferred=deferred)
    if data:
        manifest = {'papers': data / 'papers.json', 'signals': data / 'research-signals.json'}
        if all(path.is_file() for path in manifest.values()):
            report['sourceHashes'] = {k: hashlib.sha256(path.read_bytes()).hexdigest()
                                      for k, path in manifest.items()}
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--papers', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--data', type=Path, help='Optional data directory with public GitHub signal shards')
    parser.add_argument('--max-projects', type=int, default=2)
    parser.add_argument('--previous', type=Path)
    parser.add_argument('--cache', type=Path)
    parser.add_argument('--checked', type=date.fromisoformat, default=datetime.now(timezone.utc).date())
    parser.add_argument('--max-papers', type=int, default=12)
    parser.add_argument('--max-requests', type=int, default=42)
    parser.add_argument('--per-paper', type=int, default=6)
    parser.add_argument('--refresh-days', type=int, default=90)
    parser.add_argument('--full', action='store_true', help='Scan the complete local corpus and resume all queues')
    parser.add_argument('--priority', type=Path, help='JSON array of new or changed IDs')
    args = parser.parse_args(argv)
    protected = {p.resolve() for p in (args.papers, args.previous, args.output) if p}
    if args.papers.resolve() == args.output.resolve() or (args.cache and args.cache.resolve() in protected):
        parser.error('Keep the source, cache and report separate')
    if not (0 < args.max_papers <= 1000 and 0 <= args.max_projects <= 100 and int(not args.full) <= args.max_requests <= 5000
            and 0 < args.per_paper <= 200 and args.refresh_days > 0):
        parser.error('Invalid reference audit limits')

    def load(path):
        if path and path.exists():
            with path.open(encoding='utf-8') as source:
                return json.load(source)
        return None

    try:
        archive = load(args.papers)
        if not archive or not archive.get('papers') or (
                archive.get('totalStored', len(archive['papers'])) != len(archive['papers'])):
            raise ValueError('Expected a complete snapshot-cli export')
        client = Client(args.checked, args.max_requests, load(args.cache))
        if args.full:
            # A full snapshot also contains query history and affiliation graphs. Drop
            # those before opening large bibliography and signal caches.
            fields = ('id', 'doi', 'pmid', 'arxivId', 'title', 'authors', 'abstract',
                      'originalAbstract', 'publishedAt')
            papers = [{k: row[k] for k in fields if k in row} for row in archive['papers']]
            del archive
            priority = load(args.priority) if args.priority else []
            if not isinstance(priority, list) or not all(isinstance(v, str) and v for v in priority):
                raise ValueError('Expected a JSON array of priority IDs')
            store = BatchStore(str(args.cache) + '.sqlite3' if args.cache else None,
                               args.checked, args.refresh_days)
            try:
                report = run_full(papers, load(args.previous), client, store, args.data, priority)
            finally:
                store.close()
        else:
            report = run(archive['papers'], load(args.previous), client, args.max_papers,
                         args.per_paper, args.refresh_days, args.data, args.max_projects)
        if args.cache:
            write_cache(args.cache, client.cache)
        write_cache(args.output, report)
        print(json.dumps(report['summary']))
    except (KeyError, AttributeError, TypeError, OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
