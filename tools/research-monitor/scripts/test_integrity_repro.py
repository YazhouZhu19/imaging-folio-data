import hashlib
import json
from pathlib import Path
import tempfile
import unittest

if __package__:
    from .integrity_repro import archive_rows, audit_repro, extract, recompute, unique_matrix
else:
    from integrity_repro import archive_rows, audit_repro, extract, recompute, unique_matrix


def paper(text):
    return {'id': 'doi:10.1234/article', 'doi': '10.1234/article', 'abstract': text,
            'url': 'https://doi.org/10.1234/article'}


def project(text):
    return {'id': 'github:demo/check', 'kind': 'github', 'summary': text,
            'url': 'https://github.com/demo/check'}


def run_record(mode='independent'):
    protocol = dict(dataset='benchmark', model='Demo', revision='a' * 40, aggregation='binary',
                    split='test', splitSha256='b' * 64, unit='patient', positiveClass='case', threshold=.5)
    return dict(id=paper('')['id'], mode=mode, claim='accuracy 91%', source='https://example.org/results',
                operator='independent group', tolerance=.01, claimProtocol=protocol,
                runProtocol=protocol.copy(), counts=dict(tp=45, tn=45, fp=6, fn=4))


class TestReproduction(unittest.TestCase):
    def test_rounding_and_direction(self):
        data = audit_repro([paper('Sensitivity 97% (60/62). Accuracy was 130/140 (92.86%).')], [])
        self.assertEqual(data['summary']['fractionChecks'], 2)
        self.assertEqual(data['findings'], [])

    def test_material_gap_and_insufficient_denominator(self):
        data = audit_repro([paper('Specificity 90.1% (40/100).')], [project('Recall 72% (2/7).')])
        self.assertEqual(data['summary']['strong'], 1)
        self.assertEqual(data['summary']['review'], 1)
        by_kind = {f['kind']: f for f in data['findings']}
        self.assertEqual(by_kind['paper']['severity'], 'strong')
        self.assertEqual(by_kind['github']['severity'], 'review')

    def test_exclusions_and_missing_text(self):
        for text in (None, '', 'AUC 90% (1/20)', 'weighted precision 94% (40/100)',
                     'accuracy 80% (9/2025)', 'precision 9% (1/0)', 'sensitivity 100% (9/20, 95% CI)'):
            with self.subTest(text=text):
                self.assertEqual(audit_repro([paper(text)], [])['findings'], [])
        self.assertEqual(list(extract('precision 0.90–0.99, AUC 81, 10 points, F1 0.90 ± 0.1')), [])

    def test_prefer_original_abstract_and_skip_news(self):
        p = dict(paper('Recall 99% (1/100)'), originalAbstract='Recall 89% (89/100)')
        result = audit_repro([p], [dict(project('Recall 99% (1/100)'), kind='news')])
        self.assertFalse(result['findings'])
        self.assertEqual(result['summary']['projects'], 0)

    def test_f1_upper_bound(self):
        text = '90.2% recall, 90.5% precision, 91.7% F1-score.'
        findings = audit_repro([], [project(text)])['findings']
        self.assertEqual([f['rule'] for f in findings], ['repro_f1'])
        self.assertEqual(findings[0]['severity'], 'review')
        for t in ('Precision 0.9, recall 0.9, F1 0.93.',
                  'Precision 0.91, recall 0.98, F1 0.30.',
                  'Precision 0.91, recall 0.87, weighted F1 0.97.'):
            self.assertFalse(audit_repro([], [project(t)])['findings'])

    def test_confusion_matrix_order(self):
        good = 'TP/TN/FP/FN=254/396/52/36, sensitivity 0.8759, NPV 0.9167.'
        data = audit_repro([paper(good)], [dict(project(''), readmeExcerpt='TN/FP/TP/FN = 80/5/10/5, recall 90%.')])
        self.assertEqual(data['summary']['matrixChecks'], 3)
        self.assertEqual([f['kind'] for f in data['findings']], ['github'])
        self.assertIn('0.666667', data['findings'][0]['evidence'])

    def test_invalid_or_missing_denominators(self):
        for counts in (None, {}, dict(tp=True, tn=25, fp=0, fn=0), dict(tp=2, tn=-1, fp=0, fn=1)):
            self.assertEqual(recompute(counts), {})
        self.assertNotIn('recall', recompute(dict(tp=0, tn=10, fp=0, fn=0)))

    def test_explicit_links_and_unique_scores(self):
        p = paper('On CheXpert, AUC 0.92. Code https://github.com/Demo/Check.git.')
        data = audit_repro([p], [dict(project('CheXpert AUROC 0.70'), relatedUrls=[p['url']])])
        self.assertEqual(data['summary']['explicitPairs'], 1)
        self.assertEqual(data['findings'][0]['relatedId'], p['id'])
        self.assertEqual(data['findings'][0]['severity'], 'review')
        for t in ('CheXpert, AUC 0.69 or AUC 0.70', 'MIMIC-CXR AUROC 0.70', 'AUC 0.70'):
            self.assertEqual(audit_repro([p], [project(t)])['summary']['linkedMetricChecks'], 0)
        self.assertFalse(audit_repro([paper('CheXpert AUC 0.92')], [project('CheXpert AUC 0.70')])['findings'])

    def test_aggregates_unique_binary_solution(self):
        totals = dict(n=668, accuracy='0.736526946107784', precision='0.377289377289377', f1='0.539267015706806')
        self.assertEqual(unique_matrix(totals), dict(tp=103, tn=389, fp=170, fn=6))
        run = run_record('artifact')
        run.pop('counts')
        run.update(totals=totals, claim='sensitivity of 0.945')
        result = audit_repro([paper(run['claim'])], [], [run])
        self.assertEqual(result['summary']['runAgreements'], 1)
        self.assertIn('103/389/170/6', result['findings'][0]['evidence'])
        run.update(claim='accuracy 90%')
        self.assertFalse(audit_repro([paper(run['claim'])], [], [run])['findings'])
        for invalid in (dict(accuracy='0.7'), dict(f1='0.5'), dict(precision='0.4'),
                        dict(precision='0.00001'), dict(n=0), dict(f1='1.0'), dict(accuracy=0.74)):
            self.assertEqual(unique_matrix({**totals, **invalid}), {})

    def test_artifacts_are_distinct_from_independent_runs(self):
        data = audit_repro([paper('Test accuracy 91%.')], [], [run_record(), run_record('artifact')])
        self.assertEqual(data['summary']['artifactChecks'], 1)
        self.assertEqual(data['summary']['independentChecks'], 1)
        self.assertEqual(data['summary']['runAgreements'], 1)
        self.assertEqual({(f['rule'], f['severity']) for f in data['findings']},
                         {('repro_artifact_gap', 'review'), ('repro_rerun_match', 'info')})

    def test_partial_quote_duplicate_quote_and_unsafe_sources(self):
        run = run_record()
        runs = [dict(run, source='javascript:invalid'), dict(run, source='https://user@example.org/path'),
                dict(run, claim='accuracy 9'), dict(run, source=[]), dict(run, claim='accuracy 92%')]
        data = audit_repro([paper('Test accuracy 91%.')], [], runs)
        self.assertFalse(data['findings'])
        self.assertEqual(data['summary']['unverifiedRuns'], len(runs))
        self.assertFalse(audit_repro([paper('accuracy 91% vs accuracy 91%')], [], [run])['findings'])

    def test_mismatch_or_missing_provenance(self):
        run = run_record()
        runs = [dict(run, operator=''), dict(run, tolerance=float('nan')), dict(run, tolerance=1),
                dict(run, mode='author'), dict(run, runProtocol=dict(run['runProtocol'], threshold=.7))]
        for change in (dict(splitSha256=''), dict(aggregation='macro'), dict(unit=''), dict(revision='HEAD')):
            proto = {**run['claimProtocol'], **change}
            runs.append(dict(run, claimProtocol=proto, runProtocol=proto))
        data = audit_repro([paper('Test accuracy 91%.')], [], runs)
        self.assertFalse(data['findings'])
        self.assertEqual(data['summary']['unverifiedRuns'], len(runs))

    def test_archive_checksum_and_count(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / 'papers').mkdir()
            path = root / 'papers/part.json'
            path.write_text(json.dumps([[0, paper('abstract')]]), encoding='utf-8')
            shard = dict(path='papers/part.json', count=1, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            (root / 'papers.json').write_text(json.dumps(dict(totalStored=1, shards=[shard])), encoding='utf-8')
            self.assertEqual(list(archive_rows(root, 'papers')), [paper('abstract')])
            path.write_text('[]')
            with self.assertRaises(ValueError):
                list(archive_rows(root, 'papers'))


if __name__ == '__main__':
    unittest.main()
