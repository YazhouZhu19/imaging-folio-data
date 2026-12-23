from contextlib import redirect_stderr
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from publication_updates import build_cache, main, write_cache


HEADER = ['Record ID', 'Title', 'RetractionDate', 'RetractionDOI', 'RetractionPubMedID',
          'OriginalPaperDOI', 'OriginalPaperPubMedID', 'RetractionNature', 'Notes', '']


def notice(record, doi='Unavailable', pmid='0', kind='Retraction', day='4/16/2026 0:00'):
    return [str(record), 'Private title, with\nline break', day, '10.1234/NOTICE', '123',
            doi, pmid, kind, 'Not for publication', '']


class PublicationUpdatesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.papers, self.csv, self.output = base / 'archive.json', base / 'rw.csv', base / 'cache.json'
        self.papers.write_text(json.dumps({'papers': [
            {'id': 'a', 'doi': 'https://dx.doi.org/10.1234/AB', 'pmid': '123'},
            {'id': 'b', 'relatedDoi': '10.1234/other', 'pmid': '0', 'abstract': '10.1234/abs'},
            {'id': 'c', 'doi': 'unavailable', 'pmid': None},
            {'id': 'arxiv:2209.10000', 'doi': '10.1234/other', 'pmid': '1234'},
        ]}))
        self.args = ['--papers', str(self.papers), '--csv', str(self.csv), '--output', str(self.output),
                     '--checked', '2026-12-23']

    def make_csv(self, *rows, header=HEADER):
        with self.csv.open('w', encoding='utf-8-sig', newline='') as output:
            csv.writer(output).writerows([header, *rows])

    def test_exact_original_identifiers_only_and_minimal_fields(self):
        self.make_csv(notice(1), notice(2, '10.1234/other'), notice(3, '10.1234/abs'),
                      notice(4, '10.1234/abc', '1234'), notice(5, 'doi: 10.1234/Ab '),
                      notice(6, '10.1234/unrelated', '123', 'Expression of concern'))
        main(self.args + ['--minimum-records', '6'])
        common = {'noticeDoi': '10.1234/notice', 'noticePmid': '123', 'date': '2026-04-16'}
        self.assertEqual(json.loads(self.output.read_text()), {
            'identityHash': '6cda1c70fc72a8aa28f1d2a05f2948710c0516769da8970f16af36c6f5293fd3',
            'checked': '2026-12-23', 'total': 6, 'events': [
                dict(common, record='5', doi='10.1234/ab', pmid='', type='retraction'),
                dict(common, record='6', doi='10.1234/unrelated', pmid='123', type='concern'),
            ]})

    def test_all_events_are_preserved_once_and_sorted_independently_of_export_order(self):
        rows = [notice(11, '10.1234/ab', '123', 'Correction'),
                notice(7, pmid='123', kind='Reinstatement', day='1/2/2027 0:00'),
                notice(2, pmid='123')]
        rows[1][3:5] = ['unavailable', '0']
        self.make_csv(*rows)
        cache = build_cache(self.papers, self.csv, '2026-12-23', 3)
        self.make_csv(*reversed(rows))
        self.assertEqual(cache, build_cache(self.papers, self.csv, '2026-12-23', 3))
        self.assertEqual([e['type'] for e in cache['events']], ['retraction', 'correction', 'reinstatement'])
        self.assertEqual(cache['events'][-1]['noticeDoi'], '')
        self.assertEqual(cache['events'][-1]['noticePmid'], '')

    def test_invalid_exports_fail_before_replacing_previous_cache(self):
        self.output.write_text('keep')
        self.make_csv(notice(1))
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main(self.args)  # Valid-looking but truncated between records.
        self.assertEqual(self.output.read_text(), 'keep')
        for rows in [[], [notice(1)[:-1]], [notice(1) + ['extra']], [notice(1), notice(1)],
                     [notice(0)], [notice(1, day='2/30/2026 0:00')], [notice(1, kind='Unknown')]]:
            with self.subTest(rows=rows):
                self.make_csv(*rows)
                with self.assertRaises(ValueError):
                    build_cache(self.papers, self.csv, '2026-12-23', 1)
        self.make_csv(notice(1), header=HEADER[:-3])
        with self.assertRaises(ValueError):
            build_cache(self.papers, self.csv, '2026-12-23', 1)
        self.make_csv(notice(1))
        with self.csv.open('a') as output:
            output.write('2,"truncated')
        with self.assertRaises(csv.Error):
            build_cache(self.papers, self.csv, '2026-12-23', 1)

    def test_invalid_archives_and_interrupted_writes(self):
        self.make_csv(notice(1))
        for archive in [{}, {'papers': []}, {'papers': [{'id': 'a'}], 'totalStored': 2},
                        {'papers': [{'id': 'a'}, {'id': 'a'}]}]:
            self.papers.write_text(json.dumps(archive))
            with self.assertRaises(ValueError):
                build_cache(self.papers, self.csv, '2026-12-23', 1)
        self.output.write_text('keep')
        before = set(self.output.parent.iterdir())
        with patch.object(Path, 'replace', side_effect=OSError('write failed')), self.assertRaises(OSError):
            write_cache(self.output, {'events': []})
        self.assertEqual(self.output.read_text(), 'keep')
        self.assertEqual(set(self.output.parent.iterdir()), before)


if __name__ == '__main__':
    unittest.main()
