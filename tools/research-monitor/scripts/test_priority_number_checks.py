"""Offline controls for the dated numerical reviews. No participant records."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

if __package__:
    from . import priority_number_checks as checks
else:
    import priority_number_checks as checks


class PriorityNumbers(unittest.TestCase):
    def setUp(self):
        self.proof = json.loads(checks.PROOF.read_bytes())
        self.rows = self.proof['records']
        self.report = checks.replay(self.proof)['calculations']

    def test_distinguish_global_and_balanced_accuracy(self):
        r = self.report[checks.SHOULDER]
        self.assertEqual([r['overallPct'], r['axisBalancedPct'], r['captionBalancedPct']],
                         [86.96, 83.10, 78.42])
        self.assertTrue(r['roundsToReportedAsBalanced'])
        self.assertEqual([r['captionSensitivityPct'], r['captionSpecificityPct'], r['f1Pct']],
                         [94.34, 62.50, 91.74])
        self.assertEqual(self.rows[checks.SHOULDER]['outcome'], 'review')

    def test_infarction_missing_outcomes_and_reference_direction(self):
        r = self.report[checks.PERFUSION]
        self.assertEqual(r['evaluable'], [116, 56])
        self.assertEqual(r['oddsRatio'], 3.62)
        self.assertEqual((r['exclusionSplits'], r['exclusionRange']), (8, [2.70, 3.80]))
        self.assertEqual((r['hypotheticalSplits'], r['imputationRange']), (120, [1.91, 4.17]))
        self.assertFalse(r['anyMatch'])
        inputs = self.rows[checks.PERFUSION]['inputs']
        for value in (3.62, 0.28, 4.17):
            inputs['reportedUnadjustedOR'] = value
            with self.assertRaisesRegex(ValueError, 're-evaluation'):
                checks.replay(self.proof)

    def test_guard_against_unjustified_exclusion(self):
        self.rows[checks.PERFUSION]['inputs']['conflicts'] = []
        with self.assertRaisesRegex(ValueError, 're-evaluation'):
            checks.replay(self.proof)
        self.rows[checks.SHOULDER]['outcome'] = 'removed'
        with self.assertRaisesRegex(ValueError, 'disposition'):
            checks.replay(self.proof)

    def test_rounded_totals_and_primary_outcome(self):
        r = self.report[checks.CARDIAC]
        self.assertEqual((r['fits'], r['inconsistent'], r['cohort']), ([285], 12, 276))
        self.assertEqual((r['deathSubtotal'], r['deathAtRisk']), (39, 284))
        self.assertEqual((r['sensitivityPct'], r['specificityPct']), (34.0, 82.4))
        r = self.report[checks.MIGRAINE]
        self.assertEqual((r['observedPct'], r['hypotheticalCount'], r['hypotheticalPct']), (0.8, 4, 0.1))

    def test_validation_metrics_and_impossible_accuracy(self):
        r = self.report[checks.RADIOMICS]
        self.assertEqual([r['truePositive'], r['trueNegative'], r['validationPct']], [23, 93, 84.67])
        self.rows[checks.RADIOMICS]['inputs']['finalValidation'][3] = .99
        with self.assertRaisesRegex(ValueError, 'Metric mismatch'):
            checks.replay(self.proof)

    def test_code_linked_studies(self):
        self.assertEqual(self.report[checks.BRAIN]['deltas'], [11.1, 4.3])
        self.assertEqual(self.report[checks.GALA]['means'], [34.7, 34.714])
        self.assertEqual(self.report[checks.DHA]['deltas'], [.54, .58, .36, .51, .22, .40, .67])
        self.assertEqual(self.report[checks.DICE]['deltas'], [.232, -.003])
        self.assertFalse(self.report[checks.REPORTS]['rerun'])
        self.assertEqual(sum('repository' in item for item in self.rows.values()), 5)

    def test_source_verification_fails_closed(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root/'sample.xml').write_bytes(b'original')
            ref = {'file':'sample.xml', 'sha256':sha256(b'original').hexdigest()}
            self.assertEqual(checks.read_source(root, ref), b'original')
            (root/'sample.xml').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'differs'):
                checks.read_source(root, ref)
            with self.assertRaisesRegex(ValueError, 'Invalid source'):
                checks.read_source(root, dict(ref, file='../sample.xml'))

    def test_xml_identity_and_group_alignment(self):
        raw = (b'<article><front><article-meta><article-id pub-id-type="doi">10.1/X</article-id>'
               b'</article-meta></front><body><table-wrap><table><tr><td>group</td>'
               b'<td>2 (20%)</td><td>3 (30%)</td><td>4 (20%)</td></tr></table></table-wrap></body></article>')
        rows = checks.article_tables(raw, '10.1/x')[0]
        self.assertEqual(checks.extract_counts(rows, total_last=True), [[4, 2, 3, 20.]])
        with self.assertRaisesRegex(ValueError, 'DOI'):
            checks.article_tables(raw, '10.1/y')
        with self.assertRaisesRegex(ValueError, 'entity'):
            checks.article_tables(b'<!ENTITY'+raw, '10.1/x')

    def test_workbook_rejects_formulas(self):
        stream = BytesIO()
        with ZipFile(stream, 'w') as book:
            book.writestr('xl/sharedStrings.xml', '<sst/>')
            book.writestr('xl/worksheets/sheet1.xml', '<sheet><c r="A1"><f>1+1</f></c></sheet>')
        with self.assertRaisesRegex(ValueError, 'formulas'):
            checks.sheet(stream.getvalue())

    def test_never_claim_source_coverage_in_offline_replay(self):
        self.assertEqual(checks.replay(self.proof)['sourceFilesChecked'], 0)
        self.rows.pop(checks.DICE)
        with self.assertRaisesRegex(ValueError, 'ten'):
            checks.replay(self.proof)
