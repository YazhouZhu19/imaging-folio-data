from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET

if __package__:
    from . import integrity_data_checks as data
else:
    import integrity_data_checks as data


def screen(text):
    counts, tags = Counter(), set()
    return data.text_checks(text,counts,tags), tags, counts


def document(rows=None, header=None, pmcid='PMC123'):
    header = header or ['Variable', 'Total (N=100)', 'Success (n=60)', 'Failure (n=40)']
    rows = rows or [['A','49 (49%)','30 (50%)','20 (50%)'],
                    ['B','45 (45%)','30 (50%)','20 (50%)'],
                    ['C','50 (50%)','30 (50%)','20 (50%)']]
    return ('<article><front><article-meta><article-id pub-id-type="pmcid">'+pmcid+
            '</article-id></article-meta></front><body><p>Study cohort</p>'
            '<table-wrap id="tbl1"><label>Table 1</label><table>'+
            ''.join('<tr>'+''.join('<td>'+v+'</td>' for v in row)+'</tr>' for row in [header]+rows)+
            '</table></table-wrap></body></article>')


class DataTests(unittest.TestCase):
    def test_randomization_is_not_random_labels(self):
        concerns, tags, _ = screen('We randomly assigned patients to test and train. All images were manually annotated.')
        self.assertEqual(concerns, [])
        self.assertIn('human-labeling-mentioned', tags)
        self.assertIn('randomized-design', tags)

    def test_label_noise_and_synthetic_examples(self):
        for design in ('A sanity check','A synthetic benchmark','A negative control','An ablation'):
            problems, _, _ = screen('All test labels were assigned by radiologists. '+design+
                                    ' used randomly generated test labels.')
            self.assertEqual(problems, [])

    def test_denial_not_evidence(self):
        self.assertNotIn('human-labeling-mentioned',screen('We work without manual annotations.')[1])

    def test_records_need_directly_incompatible_claims(self):
        s = 'All patient records were obtained from our hospital. Patient records were randomly generated.'
        self.assertEqual(screen(s)[0][0][0],'data-generation')
        self.assertEqual(screen('In a synthetic experiment, '+s)[0],[])
        self.assertEqual(screen('The patient records were randomly generated.')[0],[])

    def test_annotation_subset(self):
        self.assertEqual(screen('123 of 100 images were manually annotated.')[0][0][0],'annotation')
        self.assertEqual(screen('100 of 123 images were manually annotated.')[0],[])
        self.assertEqual(screen('123 of 100 patients had manually annotated scans.')[0],[])

    def test_random_label_conflict(self):
        problems, _, _ = screen('All test labels were assigned by radiologists. Test labels were randomly generated.')
        self.assertEqual([r for r,d in problems],['annotation'])

    def test_machine_then_review(self):
        problems, tags, _ = screen('Automatic segmentation was compared with manually annotated masks. '
                                    'Pseudo-labels were revised by two experts.')
        self.assertEqual(problems,[])
        self.assertIn('human-labeling-mentioned',tags)
        self.assertIn('machine-labeling-mentioned',tags)

    def test_no_human_conflict(self):
        self.assertEqual(screen('All images were manually annotated. No human annotations were used.')[0][0][0],
                         'annotation')

    def test_reader_time_requires_both_quantities(self):
        text = 'Two raters annotated 1,000 images in 2 hours'
        self.assertEqual(screen(text)[0], [])
        self.assertTrue(screen(text+' at a mean of 4 minutes per image.')[0])
        self.assertEqual(screen(text+' at a mean of 4 seconds per image.')[0], [])
        self.assertEqual(screen(text+' at a mean of 4 hours per scan.')[0], [])

    def test_kappa(self):
        text = "All masks were manually annotated. Cohen's kappa = "
        self.assertTrue(screen(text+'1.25 between the two raters.')[0])
        self.assertEqual(screen(text+'0.85 between the two raters.')[0],[])
        self.assertEqual(screen(text+'85.00% between the two raters.')[0],[])

    def test_explicit_fractions(self):
        self.assertEqual(screen('24/40 (60%) and 32/40 (80%)')[0], [])
        self.assertTrue(screen('20/40 (65%) and 20/30 (50%)')[0])
        self.assertEqual(screen('Weighted 20/40 (65%) and 20/30 (50%)')[0],[])
        self.assertEqual(screen('20/40 (65%) and 20/40 (65%)')[0],[])

    def test_bounded_mean_and_sd(self):
        name = 'Dice (mean ± SD)'
        self.assertTrue(data.impossible_spread(name,'0.960 ± 0.510',''))
        self.assertFalse(data.impossible_spread(name,'0.960 ± 0.140',''))
        self.assertFalse(data.impossible_spread(name,'0.960 ± 4.300',''))
        self.assertFalse(data.impossible_spread('AUC','0.960 ± 0.510','mean and 95% CI'))
        self.assertFalse(data.impossible_spread('HD95 (SD)','0.960 ± 0.510',''))
        self.assertFalse(data.impossible_spread(name,'1.00 ± 0.03',''))

    def test_partition_counts(self):
        t = ET.fromstring(document()).find('.//table-wrap')
        counts = Counter()
        issues = data.table_checks(t,counts,set())
        self.assertEqual(counts['partitionRows'], 3)
        self.assertEqual(len(issues), 1)
        self.assertIn('2 of 3',issues[0])
        h = t.find('.//tr/td[2]')
        h.text = 'Total (n = 103)'
        self.assertEqual(data.table_checks(t,Counter(),set()), [])

    def test_spread_and_shared_vectors(self):
        h = ['Group']+['Dice (Mean ± SD)']*6
        rows = [[name,'0.921','0.522','0.725','0.653','0.958','0.811'] for name in ('first','second')]
        t = ET.fromstring(document(rows,h)).find('.//table-wrap')
        tags = set()
        self.assertEqual(data.table_checks(t,Counter(),tags),[])
        self.assertIn('shared-decimal-vector',tags)

    def test_profiles_and_unchanged_carry(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            file = root/'PMC123.xml'
            file.write_text(document())
            paper = {'id':'p','url':'https://example.com','pmcid':'PMC123','title':'New study'}
            project = {'id':'g','kind':'github','title':'project','readmeExcerpt':'Pseudo-labels are reviewed.'}
            result = data.audit([paper],[project,dict(kind='news')],root)
            self.assertEqual(result['summary']['projects'],1)
            self.assertEqual(result['summary']['papers'],1)
            self.assertEqual(len(result['findings']),1)
            self.assertIn('machine-labeling-mentioned',result['observations']['g']['signals'])
            self.assertEqual(result['findings'][0]['url'],'https://pmc.ncbi.nlm.nih.gov/articles/PMC123/#tbl1')
            file.unlink()
            copy = data.audit([paper],[],root,result)
            self.assertEqual(result['findings'],copy['findings'])
            self.assertTrue(copy['observations']['p']['priorEvidenceOnly'])
            self.assertEqual(data.audit([dict(paper,title='Changed')],[],root,copy)['findings'],[])
            self.assertEqual(data.audit([],[],root,copy)['findings'],[])
            file.write_text(document(pmcid='PMC456'))
            self.assertEqual(data.audit([paper],[],root,copy)['findings'],[])
            file.write_text(document().split('<body>')[0]+'</article>')
            self.assertEqual(data.audit([paper],[],root,copy)['findings'],[])
            file.write_text('<invalid>')
            self.assertEqual(data.audit([paper],[],root,copy)['findings'],[])
            file.write_text(document().replace('49 (49%)','50 (50%)'))
            self.assertEqual(data.audit([paper],[],root,copy)['findings'],[])

    def test_no_matching_xml(self):
        p = dict(id='p',pmcid='PMC123',title='Subject',originalAbstract='<p>Radiologists manually annotated images.</p>')
        result = data.audit([p],[])
        self.assertEqual(result['findings'],[])
        self.assertIn('human-labeling-mentioned',result['observations']['p']['signals'])
        json.dumps(result)


if __name__=='__main__':
    unittest.main()
