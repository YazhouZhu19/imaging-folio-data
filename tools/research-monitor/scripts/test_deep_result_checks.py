"""Fixtures exercise article and repository arithmetic without using patient records."""
import unittest
import xml.etree.ElementTree as ET

if __package__:
    from . import deep_result_checks as jats, deep_repository_checks as repo
else:
    import deep_result_checks as jats
    import deep_repository_checks as repo


def article(header, rows):
    def tr(fields):
        return '<tr>' + ''.join('<td>' + s + '</td>' for s in fields) + '</tr>'
    return ET.fromstring('<article><body><table-wrap id="t"><label>Table 1</label><table>'
                         + tr(header) + ''.join(tr(r) for r in rows)
                         + '</table></table-wrap></body></article>')


class ArticleTests(unittest.TestCase):
    def test_counts_not_inferred_from_dice(self):
        a = article(['TP','FP','FN','Precision','Recall','F1','Dice'],
                    [['8','2','2','0.80','0.80','0.80','0.91']])
        _, n, anchor, flag = jats.describe_checks(a)
        self.assertEqual((n, anchor, flag), (3, 't', False))

    def test_counts_disagree(self):
        a = article(['TP','TN','FP','FN','Accuracy'], [['1','1','1','1','0.95']])
        summary, n, _, flag = jats.describe_checks(a)
        self.assertTrue(flag)
        self.assertIn('0.5000', summary)
        self.assertEqual(n, 1)

    def test_rowspan(self):
        t = ET.fromstring('<table><tr><td rowspan="2">A</td><td>1</td></tr>'
                          '<tr><td>2</td></tr></table>')
        self.assertEqual(list(jats.table_rows(t)), [['A','1'],['A','2']])

    def test_compound_bounds(self):
        a = article(['Precision','Sensitivity','F1','Dice','IoU'],
                    [['80%','80%','79%','70%','60%'], ['90%','90%','98%','90%','60%']])
        tests = list(jats.findings(a))
        self.assertEqual([r[2][-1] for r in tests], [False, False, True, True])
        self.assertFalse(jats.describe_checks(a)[3])

    def test_confidence_level_not_numerator(self):
        text = '12/14 (95% CI 42–96), 20.0% (4/20) and 2/4 (50%)'
        self.assertEqual(len(list(jats.paired_percentages(text))), 2)

    def test_abstract_identified(self):
        record = {'id':'a','title':'A','pmcid':'PMC1'}
        out = jats.check_article(record, b'<article article-type="abstract"/>', {})
        self.assertIn('abstract only', out['fullText'])
        self.assertEqual(out['calculations'], 0)


class RepositoryTests(unittest.TestCase):
    def test_slice_summaries(self):
        rows = [dict(true_positive_pixels=3, false_positive_pixels=1,
                     false_negative_pixels=1, gt_pixels=4, predicted_pixels=4)]
        self.assertAlmostEqual(repo.slice_scores(rows)['mean_dice'], .75)
        rows[0]['gt_pixels'] = 3
        with self.assertRaises(ValueError):
            repo.slice_scores(rows)

    def test_classifier(self):
        log = ('Accuracy: 0.7500 | Precision: 0.7500 | Recall: 0.7500 | F1: 0.7500\n'
               'Confusion Matrix:\n[[3 1]\n [1 3]]')
        n, correct, scores, gap = next(repo.classifier_logs(log))
        self.assertEqual((n, correct, scores, gap), (8, 6, (.75,)*4, 0.))
        with self.assertRaises(ValueError):
            repo.confusion_metrics([[1, 2], [1]])

    def test_paired(self):
        result = repo.paired_errors([dict(category='T', case_id=1, en_errors=3,
                                          ja_errors=1, denominator=4)])
        self.assertEqual(result['T'], (1, 75, 25, 50))
        self.assertEqual(repo.paired_agreement([1,2,3], [0,1,2]), (1,0,1,1,1))

    def test_display_precision(self):
        self.assertTrue(repo.patient_accuracy_feasible(70, '91.4'))
        self.assertFalse(repo.patient_accuracy_feasible(22, '87.5'))

    def test_leakage(self):
        with self.assertRaises(ValueError):
            repo.partition_counts([dict(id='x',split='train'), dict(id='x',split='test')], 'id')
        splits = [dict(train_val=['x'], test=['y']), dict(train_val=['y'], test=['x'])]
        self.assertEqual(repo.fold_coverage(splits), [1,1])
        with self.assertRaises(ValueError):
            repo.fold_coverage(splits*2)


if __name__ == '__main__':
    unittest.main()
