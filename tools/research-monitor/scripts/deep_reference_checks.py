"""Reconcile full JATS reference lists with the screened public registry cache.

This runs on a selected review queue. Never infer a fabricated reference from
an absent ID, a failed lookup, a translation, or a fuzzy title match.
"""
import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path

try:
    from .integrity_references import BatchStore, date, doi, pmid, similarity
except ImportError:
    from integrity_references import BatchStore, date, doi, pmid, similarity


def bibliography(path):
    article = ET.parse(path)
    refs = []
    for i, ref in enumerate(article.findall('.//ref-list/ref'), 1):
        element = ref.find('.//article-title')
        title = ''.join(element.itertext()) if element is not None else ''
        ids = {el.get('pub-id-type'): el.text for el in ref.findall('.//pub-id')}
        refs.append(dict(index=i, title=title, doi=doi(ids.get('doi')), pmid=pmid(ids.get('pmid'))))
    return refs


def reconcile(refs, store, by_title=None):
    resolved = matched = comparisons = candidates = 0
    differences = []
    for r in refs:
        title = r.get('title', '')
        d, p = r.get('doi'), r.get('pmid')
        route = 'datacite' if d and d.startswith(('10.48550/', '10.6084/')) else 'work'
        cross = store.get(route, d) if d else None
        pub = store.get('medwork', p) if p else None
        results = [row for row in (cross, pub) if row and row.get('title')]
        if not results:
            if title and by_title and any(similarity(title, w['title']) >= .93
                                          for w in by_title.get(title, [])):
                candidates += 1
            continue
        resolved += 1
        scores = [similarity(title, w['title']) for w in results] if title else []
        if scores:
            comparisons += 1
            matched += min(scores) >= .80
        if (scores and min(scores) < .55) or (d and pub and pub.get('doi') and d != pub['doi'].lower()):
            differences.append(dict(index=r['index'], doi=d, pmid=p, title=title,
                                    targets=[(w['title'], w.get('doi')) for w in results]))
    n = len(refs)
    note = (f'Of {n} entries, {resolved} resolved by DOI or PMID. '
            f'{matched} of {comparisons} comparable titles matched at ≥0.80 similarity.')
    if candidates:
        note += f' Another {candidates} had close title candidates only.'
    if n > resolved + candidates:
        note += f' {n - resolved - candidates} lacked a registry match or usable identifier.'
    if not n:
        note = 'No bibliography was available in the indexed record. Citations remain unverified.'
    return dict(referenceCount=n, resolved=resolved, comparisons=comparisons, matched=matched,
                candidates=candidates, citations=note, differences=differences)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--queue', type=Path, required=True)
    ap.add_argument('--cache', type=Path, required=True)
    ap.add_argument('--xml', type=Path, required=True)
    ap.add_argument('--additional', type=Path)
    ap.add_argument('--output', type=Path, required=True)
    args = ap.parse_args()
    extra = json.loads(args.additional.read_text()) if args.additional else {}
    store = BatchStore(str(args.cache), date.today(), 90)
    out = {}
    for r in json.loads(args.queue.read_text()):
        if r['kind'] != 'paper':
            continue
        key = r['id']
        pmc = r.get('pmcid') or extra.get('pmc', {}).get(key, '')
        if pmc and not pmc.removeprefix('PMC').isdigit():
            raise ValueError('Unexpected PMC accession')
        if pmc:
            refs = bibliography(args.xml / (pmc + '.xml'))
        else:
            refs = extra.get('refs', {}).get(key) or (store.get('refs', r['doi']) or {}).get('refs', [])
        out[key] = reconcile(refs, store, extra.get('titles'))
    store.close()
    args.output.write_text(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
