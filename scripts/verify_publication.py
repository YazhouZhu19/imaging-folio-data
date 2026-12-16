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
    for k, field in [('papers', 'paperCount'), ('signals', 'signalCount'),
                     ('collectedAt', 'collectedAt'), ('signalsGeneratedAt', 'signalsGeneratedAt')]:
        if archive[k] != expected[field]:
            raise ValueError(f'Stale edition archive field {k}')
    for kind, name in CATALOGS.items():
        catalog = json.loads(checked(name, edition['hashes'][kind]))
        if len(catalog) != edition['counts'][kind] or catalog[:len(edition[kind])] != edition[kind]:
            raise ValueError(f'Invalid {kind} catalog or preview')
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
