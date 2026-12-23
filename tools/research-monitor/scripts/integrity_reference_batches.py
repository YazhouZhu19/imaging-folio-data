"""Serial, bounded Crossref and PubMed batches. Store public bibliographic fields only."""
from datetime import timedelta
import gzip
import http.client
import json
import re
from pathlib import Path
import sqlite3
import time
from urllib import parse, request
from xml.etree import ElementTree
import zlib


def batches(identifiers, size=180):
    """Keep the encoded request target below common reverse proxy limits."""
    batch, chars = [], 0
    for identifier in dict.fromkeys(identifiers):
        length = len(parse.quote(identifier, safe='')) + 9
        if ',' in identifier or length > 6000:
            continue  # Ambiguous OR-filter delimiter. Leave queued for single resolution.
        if batch and (chars + length > 6500 or len(batch) >= min(size, 180)):
            yield batch
            batch, chars = [], 0
        batch.append(identifier)
        chars += length
    if batch:
        yield batch


class BatchStore:
    """Each successful batch commits separately. Missing works expire with the hits."""

    def __init__(self, path, day, refresh_days=30):
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path or ':memory:')
        self.db.execute('CREATE TABLE IF NOT EXISTS batch (kind TEXT, id TEXT, checked TEXT, '
                        'body BLOB, PRIMARY KEY(kind,id))')
        self.day = day.isoformat()
        self.since = (day - timedelta(days=refresh_days - 1)).isoformat()

    def close(self):
        self.db.close()

    def keys(self, kind):
        return {key for key, in self.db.execute('SELECT id FROM batch WHERE kind=? AND checked '
                                                'BETWEEN ? AND ?', (kind, self.since, self.day))}

    def get(self, kind, key):
        found = self.db.execute('SELECT body, checked FROM batch WHERE kind=? AND id=? AND checked '
                                'BETWEEN ? AND ?', (kind, key, self.since, self.day)).fetchone()
        if not found:
            return None
        row = json.loads(zlib.decompress(found[0]))
        if row:
            row['_checked'] = found[1]
        return row

    def checked(self, kind, key):
        row = self.db.execute('SELECT checked FROM batch WHERE kind=? AND id=?', (kind, key)).fetchone()
        return row[0] if row else self.day

    def add(self, kind, ids, rows):
        # An unexpected record (e.g. filter not honoured) cannot be used as a lookup miss.
        if set(rows) - set(ids):
            raise ValueError('Provider returned an unrelated identifier')
        with self.db:
            self.db.executemany('INSERT OR REPLACE INTO batch VALUES (?,?,?,?)',
                                ((kind, k, self.day, zlib.compress(json.dumps(
                                    rows.get(k, {}), separators=(',', ':')).encode(), 2)) for k in ids))

    def import_crossref(self, kind, ids, payload, decode):
        message = payload['message']
        if len(message['items']) != int(message['total-results']):
            raise ValueError('Incomplete Crossref batch')
        rows = {}
        for row in message['items']:
            work = decode(kind, {'message': row})
            rows[work['doi']] = work
        self.add(kind, ids, rows)
        return len(rows)

    def fetch(self, kind, ids, client, decode):
        if client.stopped or client.requests >= client.limit:
            return None
        fields = ('DOI,title,reference,references-count' if kind == 'refs'
                  else 'DOI,title,author,issued,relation')
        params = {'filter': ','.join('doi:' + k for k in ids), 'select': fields, 'rows': len(ids)}
        url = 'https://api.crossref.org/works?' + parse.urlencode(params)
        if kind == 'datacite':
            if not all(re.fullmatch(r'10\.48550/arxiv\.\d{4}\.\d{4,5}', k) for k in ids):
                raise ValueError('Unexpected identifier in arXiv lookup')
            params = {'query': 'doi:(' + ' OR '.join('"' + k + '"' for k in ids) + ')',
                      'page[size]': len(ids), 'fields[dois]': 'doi,titles,creators,publicationYear'}
            url = 'https://api.datacite.org/dois?' + parse.urlencode(params)
        if kind in ('pubmed', 'medwork'):
            if not all(k.isdigit() and 0 < len(k) <= 14 for k in ids):
                raise ValueError('Invalid PMID')
            url = ('https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed'
                   '&retmode=xml&tool=ImagingFolio&id=' + ','.join(ids))
            if kind == 'medwork':
                url = url.replace('efetch.fcgi', 'esummary.fcgi').replace('retmode=xml', 'retmode=json')
        req = request.Request(url, headers={'User-Agent': 'ImagingFolio-ReferenceAudit/2.0',
                                           'Accept': 'application/xml' if kind == 'pubmed' else 'application/json',
                                           'Accept-Encoding': 'gzip'})
        # Public list pool is one request per second and one in flight.
        time.sleep(max(client.next_call - time.monotonic(), 0))
        client.next_call = time.monotonic() + 1.1
        client.requests += 1
        try:
            with request.urlopen(req, timeout=60) as reply:
                stream = gzip.GzipFile(fileobj=reply) if reply.headers.get('Content-Encoding') == 'gzip' else reply
                raw = stream.read(24_000_001)
                if len(raw) > 24_000_000:
                    raise ValueError('Metadata batch too large')
                if kind == 'datacite':
                    items = json.loads(raw)
                    if len(items['data']) != int(items['meta']['total']):
                        raise ValueError('Incomplete DataCite batch')
                    rows = {v['id'].lower(): decode('datacite', {'data': v}) for v in items['data']}
                    self.add(kind, ids, rows)
                    count = len(rows)
                elif kind == 'medwork':
                    items = json.loads(raw)['result']
                    rows = {k: decode(items[k]) for k in items['uids'] if 'error' not in items[k]}
                    self.add(kind, ids, rows)
                    count = len(rows)
                elif kind == 'pubmed':
                    root = ElementTree.fromstring(raw)
                    if root.tag != 'PubmedArticleSet' or root.find('.//ERROR') is not None:
                        raise ValueError('Invalid PubMed response')
                    rows = dict(decode(row) for row in root.findall('PubmedArticle'))
                    self.add(kind, ids, rows)
                    count = len(rows)
                else:
                    count = self.import_crossref(kind, ids, json.loads(raw), decode)
        except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError,
                TypeError, AttributeError, EOFError, zlib.error, ElementTree.ParseError) as exc:
            client.errors += 1
            code = getattr(exc, 'code', type(exc).__name__)
            issue = 'batch-' + kind + ':' + str(code)
            client.issue_counts[issue] = client.issue_counts.get(issue, 0) + 1
            client.streak += 1
            if code in (403, 429) or client.streak >= 3:
                client.stopped = True
            return None
        client.streak = 0
        return count


def pubmed_record(row):
    """Preserve index claims separately from publisher-provided structured titles."""
    med = row.findtext('./MedlineCitation/PMID')
    title = row.find('./MedlineCitation/Article/ArticleTitle')
    if not med:
        raise ValueError('Missing PubMed parent identifier')
    data = row.find('PubmedData')
    refs = []
    if data is not None:
        for i, entry in enumerate(data.findall('.//Reference'), 1):
            ids = {v.get('IdType'): v.text or '' for v in entry.findall('ArticleIdList/ArticleId')}
            citation = entry.find('Citation')
            text = ''.join(citation.itertext())[:600] if citation is not None else ''
            refs.append({'index': i, 'doi': ids.get('doi', '').lower(), 'pmid': ids.get('pubmed', ''),
                         'citation': text, 'title': '', 'author': '', 'year': 0, 'asserted': 'index'})
    return med, {'pmid': med, 'title': ''.join(title.itertext())[:600] if title is not None else '',
                 'refs': refs, 'total': len(refs)}


def pubmed_work(row):
    """Minimal independent title/byline for a cited PMID. Keep no abstract or text."""
    ids = {item['idtype']: item['value'] for item in row.get('articleids', [])}
    return dict(pmid=str(row['uid']), doi=ids.get('doi', '').lower(), title=row.get('title', '')[:600],
                year=int((row.get('pubdate') or '')[:4]) if (row.get('pubdate') or '')[:4].isdigit() else 0,
                authors=[item.get('name', '')[:120] for item in row.get('authors', [])[:100]])
