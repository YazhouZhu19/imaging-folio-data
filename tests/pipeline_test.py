import copy
import hashlib
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from validate_papers import timestamp, validate
from verify_publication import CATALOGS, FILES, verify


class PipelinePolicyTests(unittest.TestCase):
    def test_one_serialized_source_and_publication_pipeline(self):
        text = (ROOT / '.github/workflows/publish-data.yml').read_text()
        self.assertIn("cron: '23 0-2,4-23 * * *'", text)
        self.assertIn("cron: '23 3 * * *'", text)
        self.assertIn("github.event.schedule == '23 3 * * *'", text)
        self.assertIn("github.event_name == 'schedule' || inputs.collect == true", text)
        self.assertIn('  workflow_dispatch:', text)
        self.assertIn('default: false', text)
        self.assertNotIn('  push:', text)
        self.assertIn("github.ref == 'refs/heads/main'", text)
        self.assertIn('cancel-in-progress: false', text)
        self.assertNotIn('repository:', text)
        self.assertNotIn('source_ref', text)
        self.assertNotIn('continue-on-error:', text)
        self.assertEqual(text.count('uses: actions/checkout@'), 1)
        self.assertIn('ref: main', text)
        for action in re.findall(r'uses: (\S+)', text):
            self.assertRegex(action, r'^actions/[\w-]+@[a-f0-9]{40}$')
        self.assertIn('path: next', text)
        self.assertLess(text.index('actions/deploy-pages@'), text.index('scripts/verify_publication.py'))
        self.assertLess(text.index('scripts/verify_publication.py'), text.index('scripts/retain-published.sh'))
        self.assertIn('name: Summarize sync diagnostics\n        if: always()', text)
        self.assertIn('name: Retain sync diagnostics\n        if: always()', text)
        upload = text.split('      - name: Retain sync diagnostics', 1)[1]
        self.assertIn('research-sync-diagnostics/summary.json', upload)
        self.assertIn('dist/budget-report.json', upload)
        self.assertNotIn('/data/', upload)
        self.assertNotIn('**', upload)

    def test_commit_is_validated_before_push(self):
        script = ROOT / 'scripts/prepare-data.sh'
        subprocess.run(['bash', '-n', str(script)], check=True)
        text = script.read_text()
        self.assertEqual(text.count('npm run build:data'), 1)
        self.assertLess(text.index('git commit '), text.index('MONITOR_SOURCE_REVISION="$(git rev-parse HEAD)"'))
        self.assertLess(text.index('npm run build:data'), text.index('verify_publication.py --local'))
        self.assertLess(text.index('verify_publication.py --local'), text.index('git push origin HEAD:main'))
        self.assertNotIn('--force', text)
        self.assertNotIn('git rebase', text)


class PaperGuardTests(unittest.TestCase):
    def setUp(self):
        self.start = timestamp('2026-12-16T17:00:01.000Z')
        self.before = {
            'collectedAt': '2026-12-16T16:00:00.000Z',
            'papers': [{'id': 'epmc:123', 'title': 'Work', 'provenance': [{'sourceRecordId': '123'}]}],
            'totalStored': 1, 'status': 'ok',
        }
        self.after = copy.deepcopy(self.before)
        self.after['collectedAt'] = '2026-12-16T17:00:03.000Z'

    def test_success_preserves_records_including_provisional_to_doi_merges(self):
        self.after['papers'][0]['id'] = 'doi:10.1234/example'
        validate(self.before, self.after, self.start, 0)
        self.after['papers'][0]['provenance'] = []
        with self.assertRaisesRegex(ValueError, 'removed saved'):
            validate(self.before, self.after, self.start, 0)

    def test_stale_or_incomplete_collection_never_publishes(self):
        with self.assertRaisesRegex(ValueError, 'stale'):
            validate(self.before, self.before, self.start, 0)
        self.after.update(papers=[], totalStored=0)
        with self.assertRaisesRegex(ValueError, 'removed saved'):
            validate(self.before, self.after, self.start, 0)

    def test_complete_failure_requires_fresh_errors_and_preserved_history(self):
        sources = ['arXiv', 'Europe PMC', 'medRxiv']
        self.after.update(
            status='error', error='Unavailable',
            errors=[{'source': s, 'message': 'error'} for s in sources],
            runs=[dict(source=s, id=s, startedAt='2026-12-16T17:00:02Z',
                       completedAt=self.after['collectedAt'], status='error', error='error') for s in sources],
        )
        validate(self.before, self.after, self.start, 1)
        self.after['runs'].pop()
        with self.assertRaisesRegex(ValueError, 'fresh source runs'):
            validate(self.before, self.after, self.start, 1)


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.files = {}
        self.expected = dict(paperCount=1, signalCount=2, collectedAt='now', signalsGeneratedAt='now',
                             analysisContentSha256='c' * 64)

        def put(name, value):
            body = json.dumps(value).encode()
            self.files['data/' + name] = body
            return hashlib.sha256(body).hexdigest()

        for name, key in FILES.items():
            self.expected[key] = put(name, {'file': name})
        self.expected['analysisManifestV2Sha256'] = put('analysis-manifest-v2.json', {
            'contentSha256': self.expected['analysisContentSha256'],
            'snapshotSha256': self.expected['analysisSnapshotV2Sha256'],
            'sources': {
                'papers': {'manifestSha256': self.expected['compactPapersSha256']},
                'signals': {'manifestSha256': self.expected['signalsManifestSha256']},
            },
        })
        paper = dict(id='paper:one', title='Example', url='https://example.org/paper',
                     date='2026-12-15', source='Europe PMC', directions=['segmentation'])
        catalogs = {'papers': [paper], 'repos': ['repos'], 'news': ['news']}
        self.expected['folioEditionSha256'] = put('folio-edition.json', {
            'asOf': '2026-12-16', 'generatedAt': '2026-12-16T17:00:00Z',
            'archive': dict(papers=1, signals=2, collectedAt='now', signalsGeneratedAt='now'),
            'hashes': {k: put(name, catalogs[k]) for k, name in CATALOGS.items()},
            'counts': {k: 1 for k in CATALOGS},
            'abstracts': {'folio-abstracts/aa.json': put('folio-abstracts/aa.json', {'key': 'abstract'})},
            **catalogs,
        })
        self.atlas = {
            'asOf': '2026-12-16', 'generatedAt': '2026-12-16T17:00:00Z', 'total': 1,
            'folioEditionSha256': self.expected['folioEditionSha256'],
            'cities': [dict(name='London', country='United Kingdom', lat=51.51, lon=-0.13)],
            'institutions': [dict(name='Example Hospital', city=0)],
            'papers': [dict(paper, groups=[dict(institution=0, authors=['Alex Smith'])])],
        }
        self.expected['atlasSha256'] = put('atlas-index.json', self.atlas)
        self.files['deployment.json'] = json.dumps(self.expected).encode()

    def test_prior_generation_before_atlas_is_readable(self):
        del self.expected['atlasSha256']
        del self.files['data/atlas-index.json']
        self.files['deployment.json'] = json.dumps(self.expected).encode()
        verify(self.expected, self.files.__getitem__, local=True)

    def test_reject_mixed_edition_or_broken_atlas_even_with_fresh_checksum(self):
        paper = self.atlas['papers'][0]
        for changes in [
            dict(folioEditionSha256='e' * 64), dict(asOf='2026-12-15'), dict(generatedAt='stale'),
            dict(total=2), dict(cities=[dict(self.atlas['cities'][0], lon=181)]),
            dict(institutions=[dict(name='Unknown', city=-1)]), dict(papers=[]),
            dict(papers=[paper, paper]), dict(papers=[dict(paper, id='unknown')]),
            dict(papers=[dict(paper, title='Wrong title')]), dict(papers=[dict(paper, groups=[])]),
            dict(papers=[dict(paper, groups=[dict(institution=1, authors=['Alex Smith'])])]),
            dict(papers=[dict(paper, groups=[dict(institution=0, authors=[])])]),
        ]:
            body = json.dumps(dict(self.atlas, **changes)).encode()
            self.files['data/atlas-index.json'] = body
            self.expected['atlasSha256'] = hashlib.sha256(body).hexdigest()
            self.files['deployment.json'] = json.dumps(self.expected).encode()
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'Atlas'):
                verify(self.expected, self.files.__getitem__)

    def test_release_requires_every_digest(self):
        verify(self.expected, self.files.__getitem__, local=True)
        for path in self.files:
            bad = {**self.files, path: b'{}'}
            with self.subTest(path=path), self.assertRaises(ValueError):
                verify(self.expected, bad.__getitem__, local=True)

    def test_reject_mixed_analysis_and_edition(self):
        for field in ['analysisContentSha256', 'collectedAt', 'paperCount']:
            expected = {**self.expected, field: 'mismatch'}
            self.files['deployment.json'] = json.dumps(expected).encode()
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify(expected, self.files.__getitem__)


if __name__ == '__main__':
    unittest.main()
