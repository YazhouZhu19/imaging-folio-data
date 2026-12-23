"""Bind the data release to its source commit, analysis and visible edition."""
import argparse
import hashlib
import json
import os
import re
import time
import urllib.request
from pathlib import Path

BASE = 'https://yazhouzhu19.github.io/imaging-folio-data/'
FILES = {
    'public-papers-v3.json': 'compactPapersSha256',
    'signals-v2/manifest.json': 'signalsManifestSha256',
    'paper-overview.json': 'paperOverviewSha256',
    'analysis-manifest.json': 'analysisManifestSha256',
    'analysis-summary.json': 'analysisSnapshotSha256',
    'analysis-manifest-v2.json': 'analysisManifestV2Sha256',
    'analysis-summary-v2.json': 'analysisSnapshotV2Sha256',
    'folio-edition.json': 'folioEditionSha256',
}
CATALOGS = {'papers': 'folio-papers.json', 'repos': 'folio-github.json', 'news': 'folio-news.json'}


def verify_atlas(atlas, edition, edition_digest, catalog):
    if (atlas['folioEditionSha256'] != edition_digest
            or atlas['asOf'] != edition['asOf'] or atlas['generatedAt'] != edition['generatedAt']
            or atlas['total'] != edition['counts']['papers']):
        raise ValueError('Atlas does not match this Folio edition')

    def text(value):
        return isinstance(value, str) and value.strip()

    def coordinate(value, bound):
        return type(value) in (int, float) and -bound <= value <= bound

    def refers_to(index, records):
        return type(index) is int and 0 <= index < len(records)

    cities, institutions, papers = atlas['cities'], atlas['institutions'], atlas['papers']
    if not all(isinstance(rows, list) and rows for rows in (cities, institutions, papers)):
        raise ValueError('Empty or malformed Atlas index')
    for city in cities:
        if (not text(city['name']) or not text(city['country'])
                or not coordinate(city['lat'], 90) or not coordinate(city['lon'], 180)):
            raise ValueError('Invalid Atlas city')
    for institution in institutions:
        if not text(institution['name']) or not refers_to(institution['city'], cities):
            raise ValueError('Invalid Atlas institution or city reference')

    # A Folio work may combine several records. Its mapped bylines come from
    # the contributing records, while the displayed metadata must match Folio.
    remaining = {work['id']: work for work in catalog}
    for paper in papers:
        work = remaining.pop(paper['id'], None)
        if not work or any(paper[k] != work[k] for k in ('title', 'url', 'date', 'source', 'directions')):
            raise ValueError('Unknown, duplicate or stale Atlas paper')
        if not isinstance(paper['groups'], list) or not paper['groups']:
            raise ValueError('Missing Atlas paper groups')
        seen = set()
        for group in paper['groups']:
            index, authors = group['institution'], group['authors']
            if not refers_to(index, institutions) or index in seen:
                raise ValueError('Invalid or duplicate Atlas group reference')
            seen.add(index)
            if (not isinstance(authors, list) or not authors or not all(map(text, authors))
                    or len(set(authors)) != len(authors)):
                raise ValueError('Invalid Atlas group authors')


def verify(expected, read, *, local=False):
    if json.loads(read('deployment.json')) != expected:
        raise ValueError('Unexpected deployment revision or metadata')

    def checked(name, digest):
        body = read('data/' + name)
        if hashlib.sha256(body).hexdigest() != digest:
            raise ValueError(f'Checksum mismatch for {name}')
        return body

    for name, key in FILES.items():
        body = checked(name, expected[key])
        if name == 'analysis-manifest-v2.json':
            manifest = json.loads(body)
            if (manifest['contentSha256'] != expected['analysisContentSha256']
                    or manifest['snapshotSha256'] != expected['analysisSnapshotV2Sha256']
                    or manifest['sources']['papers']['manifestSha256'] != expected['compactPapersSha256']
                    or manifest['sources']['signals']['manifestSha256'] != expected['signalsManifestSha256']):
                raise ValueError('Analysis does not match this release')
        if name == 'folio-edition.json':
            edition = json.loads(body)
    archive = edition['archive']
    if 'integrityReportSha256' in expected:
        report = json.loads(checked('integrity-report.json', expected['integrityReportSha256']))
        if (edition['integrityReportSha256'] != expected['integrityReportSha256']
                or report['schemaVersion'] != 1 or report['collectedAt'] != expected['collectedAt']
                or report['counts']['paper']['retained'] != expected['paperCount']
                or report['counts']['github']['retained'] != archive['github']
                or report['signalsGeneratedAt'] != expected['signalsGeneratedAt']):
            raise ValueError('Screening report does not match the published archive')
        if 'repositoryAudit' in report:
            stats=report['repositoryAudit']
            raw=checked('repository-audit.json',stats['sha256'])
            rows=json.loads(raw)
            if (len(raw)!=stats['bytes'] or len(rows)!=stats['total'] or
                    len({r[0] for r in rows})!=len(rows) or stats['checked']!=len(rows)
                    or sum(bool(r[3] and r[4]) for r in rows)!=stats['tree']
                    or sum(r[2]=='unavailable' for r in rows)!=stats['unavailable']
                    or sum(r[8]=='removed' for r in rows)!=stats['removed']):
                raise ValueError('Incomplete or inconsistent repository audit')
        if 'implementationAudit' in report:
            stats=report['implementationAudit']
            raw=checked('implementation-audit.json',stats['sha256'])
            rows=json.loads(raw)
            if (len(raw)!=stats['bytes'] or len(rows)!=stats['total']
                    or any(len(r) not in (16,17) for r in rows)
                    or len({r[0] for r in rows})!=len(rows) or stats['checked']!=len(rows)
                    or sum(r[5] is True for r in rows)!=stats['complete']
                    or sum(r[8] for r in rows)!=stats['files']
                    or sum(r[2]=='implementation' for r in rows)!=stats['verified']
                    or sum(r[2]=='unavailable' for r in rows)!=stats['unavailable']
                    or sum(r[14]=='review' for r in rows)!=stats['review']
                    or sum(r[14]=='removed' for r in rows)!=stats['removed']
                    or any(r[9]>r[8] or (r[2]=='implementation' and not (r[9] and r[10] and r[11]))
                           or (r[2]=='no-implementation' and (r[14]!='removed' or not r[5] or r[9]))
                           for r in rows)):
                raise ValueError('Incomplete or inconsistent implementation audit')
            follow=[r for r in rows if len(r)==17]
            if follow or stats.get('verification'):
                counts={k:sum(r[16]['run']==k for r in follow) for k in ('executed','attempted','syntax-only','not-run')}
                if sum(counts.values())!=len(follow) or stats.get('verification')!=dict(
                        counts,total=len(follow),large=sum(r[16]['large'] for r in follow),
                        removed=sum(r[14]=='removed' for r in follow)):
                    raise ValueError('Inconsistent verification counts')
        for row in report['checks']:
            if sum(row[field] for field in ('checked', 'failed', 'pending', 'missing')) != row['total']:
                raise ValueError('Inconsistent integrity check coverage')
    for k, field in [('papers', 'paperCount'), ('signals', 'signalCount'),
                     ('collectedAt', 'collectedAt'), ('signalsGeneratedAt', 'signalsGeneratedAt')]:
        if archive[k] != expected[field]:
            raise ValueError(f'Stale edition archive field {k}')
    for kind, name in CATALOGS.items():
        catalog = json.loads(checked(name, edition['hashes'][kind]))
        if len(catalog) != edition['counts'][kind] or catalog[:len(edition[kind])] != edition[kind]:
            raise ValueError(f'Invalid {kind} catalog or preview')
        if kind == 'papers' and 'atlasSha256' in expected:
            atlas = json.loads(checked('atlas-index.json', expected['atlasSha256']))
            verify_atlas(atlas, edition, expected['folioEditionSha256'], catalog)
    # The data build already checks every paper and signal shard. Verify
    # each abstract bucket locally before upload to avoid 64 extra HTTP calls.
    if local:
        for name, digest in edition['abstracts'].items():
            if not re.fullmatch(r'folio-abstracts/[0-9a-f]+\.json', name):
                raise ValueError('Invalid abstract path')
            checked(name, digest)


def public_file(path):
    url = BASE + path + '?verify=' + str(time.time_ns())
    with urllib.request.urlopen(url, timeout=30) as response:
        return response.read()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--local', type=Path, help='Run before upload against a local build')
    args = parser.parse_args()
    root = args.local or Path('next')
    expected = json.loads((root / 'deployment.json').read_bytes())
    # Previous retained generations predate the atlas. Accept those locally,
    # but never publish a new generation with an unbound index.
    if 'atlasSha256' not in expected and (not args.local or (root / 'data/atlas-index.json').exists()):
        raise SystemExit('Missing Atlas checksum in deployment metadata')
    if args.local:
        if expected['sourceRevision'] != os.environ['MONITOR_SOURCE_REVISION']:
            raise SystemExit('Build used a different source revision')
        verify(expected, lambda name: (root / name).read_bytes(), local=True)
    else:
        # GitHub Pages edges may serve an older set of files during rollout.
        for attempt in range(12):
            try:
                verify(expected, public_file)
                break
            except (OSError, ValueError, KeyError, TypeError) as error:
                print(f'Publication check {attempt + 1}: {error}', flush=True)
                if attempt == 11:
                    raise
                time.sleep(10)
    print('Verified publication from', expected['sourceRevision'])


if __name__ == '__main__':
    main()
