"""Intersect the public NLM Retracted Publication type with the local snapshot.

Search only by date/type. EFetch confirms both the type and the identifiers.
A notice, erratum, title keyword, failed request or conflicting ID cannot trigger deletion.
"""
import argparse
import json
import time
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from publication_updates import doi, pmid, write_cache, identity_hash


def request(endpoint, **parameters):
    url = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/' + endpoint + '.fcgi?'
    url += urlencode(dict(db='pubmed', **parameters))
    for i in range(3):
        time.sleep(0.4 + i * 2)
        try:
            with urlopen(Request(url, headers={'User-Agent': 'ImagingFolio/1.0 (publication-index)'}),
                         timeout=18) as response:
                body = response.read(8_000_001)
                if len(body) > 8_000_000:
                    raise ValueError('Unexpected E-utilities response size')
                return body
        except OSError:
            if i == 2:
                raise


def search(start, end, fetch):
    term = f'"retracted publication"[pt] AND {start}:{end}[pdat]'
    result = json.loads(fetch('esearch', term=term, retmode='json', retmax=9999))['esearchresult']
    if result.get('errorlist') or 'retracted publication' not in result['querytranslation'].lower():
        raise ValueError('Invalid PubMed type filter')
    count = int(result['count'])
    if count > 9999 and end > start:
        middle = (start + end) // 2
        return search(start, middle, fetch) | search(middle + 1, end, fetch)
    ids = set(result['idlist'])
    if len(ids) != count or not all(pmid(p) for p in ids):
        raise ValueError('Incomplete PubMed search')
    return ids


def confirm(body, wanted):
    if b'<!ENTITY' in body:
        raise ValueError('Unexpected XML entities')
    found = {}
    for article in ElementTree.fromstring(body).findall('PubmedArticle'):
        key = pmid(article.findtext('MedlineCitation/PMID'))
        if key not in wanted or key in found:
            raise ValueError('Unexpected PubMed article')
        types = {t.text for t in article.findall('MedlineCitation/Article/PublicationTypeList/PublicationType')}
        if 'Retracted Publication' not in types or 'Retraction of Publication' in types:
            raise ValueError('Search and XML disagree on original publication type')
        record_doi = doi(article.findtext('PubmedData/ArticleIdList/ArticleId[@IdType="doi"]'))
        notice = pmid(article.findtext('.//CommentsCorrections[@RefType="RetractionIn"]/PMID'))
        found[key] = dict(pmid=key, doi=record_doi, noticePmid=notice)
    if found.keys() != set(wanted):
        raise ValueError('Missing PubMed XML records')
    return list(found.values())


def audit(papers, previous, checked, fetch=request):
    ids = {pmid(p.get('pmid')) for p in papers if not p['id'].lower().startswith('arxiv:')}
    ids.discard('')
    if not ids:
        raise ValueError('No eligible PubMed IDs')
    # Include earlier decisions so a refreshed source can register a status change.
    ids.update(p['pmid'] for p in previous.get('events', []))
    year = date.fromisoformat(checked).year
    candidates = search(1900, year + 2, fetch)
    if len(candidates) < 10000:
        raise ValueError('Incomplete NLM index')
    hits = sorted(candidates & ids)
    events = []
    for i in range(0, len(hits), 40):
        batch = hits[i:i + 40]
        events += confirm(fetch('efetch', id=','.join(batch), retmode='xml'), batch)
    return dict(checked=checked, examined=len(ids), events=sorted(events, key=lambda e: e['pmid']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--papers', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    previous = json.loads(args.output.read_text()) if args.output.exists() else {}
    data = json.loads(args.papers.read_text())
    if data.get('totalStored') != len(data['papers']) or args.papers.resolve() == args.output.resolve():
        parser.error('Invalid snapshot or output path')
    result = audit(data['papers'], previous, datetime.now(timezone.utc).date().isoformat())
    result['identityHash'] = identity_hash(data['papers'])
    write_cache(args.output, result)
    print(f"PubMed verified {len(result['events'])} original retractions in {result['examined']} identifiers")
