"""Offline association tests with fabricated public metadata."""
import unittest

if __package__:
    from .integrity_linked_code import match_links
else:
    from integrity_linked_code import match_links

TITLE = 'Image-Net: Evaluating Three Dimensional Registration in Multiple Cohorts'
ID = 'arxiv:2607.12345'
REFERENCE = 'https://arxiv.org/abs/2607.12345v2'


def paper(**updates):
    return dict({'id':ID, 'title':TITLE, 'arxivId':'2607.12345','authors':[['José Example']]},**updates)


def repo(name='group/image-net', **updates):
    return dict({'id':'github:'+name.lower(),'fullName':name,'kind':'github',
                 'url':'https://github.com/'+name,'summary':TITLE,'relatedUrls':[REFERENCE]},**updates)


class LinkTests(unittest.TestCase):
    def test_explicit_title_and_identifier(self):
        for reference in (REFERENCE,'https://doi.org/10.48550/arXiv.2607.12345',
                          'https://arxiv.org/pdf/2607.12345v3.pdf'):
            project=repo(relatedUrls=[reference],summary='Code for IMAGE NET Evaluating Three Dimensional Registration in Multiple Cohorts')
            row=match_links([paper()],[project])[ID]
            self.assertEqual(row['repository'],'group/image-net')
            self.assertIn('unverified',row['evidence'])
            self.assertEqual(row['url'],'https://github.com/group/image-net')

    def test_readme_id(self):
        project=repo(summary='',readmeExcerpt='Implementation of '+TITLE+' (arXiv:2607.12345).',relatedUrls=[])
        self.assertIn(ID,match_links([paper()],[project]))

    def test_author_or_paper_page_corroboration(self):
        project=repo(name='joseexample42/paper',summary='Official implementation of '+TITLE,relatedUrls=[])
        self.assertIn(ID,match_links([paper()],[project]))
        self.assertFalse(match_links([paper(authors=[['Jane Example']])],[project]))
        page=paper(authors=[],abstract='Project page https://joseexample42.github.io/paper')
        self.assertIn(ID,match_links([page],[project]))
        self.assertFalse(match_links([page],[repo(summary=TITLE,relatedUrls=[])]))

    def test_article_printed_links(self):
        for text in ['The code is available at https: //github.com/Example/Model.',
                     'The implementation is available at https://github.com/Example/ Model.',
                     'Our GitHub repository can be accessed here: Example/Model.']:
            self.assertEqual(match_links([paper(abstract=text)],[])[ID]['repository'],'example/model')

    def test_reference_only_title_only_or_id_only(self):
        for m in [repo(relatedUrls=[]),repo(summary='Related work: '+TITLE),
                  repo(summary='Official code for '+TITLE,relatedUrls=[]),
                  repo(summary='A similar project'),repo(relatedUrls=[REFERENCE.replace('12345','12346')]),
                  repo(relatedUrls=[REFERENCE,REFERENCE.replace('12345','12346')]),
                  repo(relatedUrls=['https://example.org/?id=2607.12345']),
                  repo(relatedUrls=['https://arxiv.org.example.org/abs/2607.12345'])]:
            self.assertEqual(match_links([paper()],[m]),{})

    def test_independent_implementations_not_accepted(self):
        for label in ('Unofficial implementation','Re-implementation','Third-party code',
                      'Fork of the official implementation','A student project','A curated list'):
            project=repo(summary=label+' of '+TITLE)
            self.assertFalse(match_links([paper()],[project]))
        self.assertFalse(match_links([paper()],[repo(isFork=True)]))

    def test_conflicts_and_malformed_catalog(self):
        for candidate in (repo(id='github:other/mismatch'), repo(url='https://example.org'),
                          repo(kind='news'),repo(name='topics/something')):
            self.assertFalse(match_links([paper()],[candidate]))
        self.assertFalse(match_links([paper()],[repo(),repo('another/name')]))

    def test_no_cross_edition_transfer(self):
        for target in (paper(id='doi:10.1000/foo'),paper(arxivId='2607.54321'),paper(pmcid='PMC1')):
            self.assertFalse(match_links([target],[repo()]))

    def test_baseline_and_negation(self):
        for t in ['Our code is unavailable. We compare with baseline https://github.com/Example/Model.',
                  'Unofficial code is available at https://github.com/Example/Model.',
                  'The repository https://github.com/other/work was used for training.',
                  'Code at https://github.com.example.com/user/project']:
            self.assertFalse(match_links([paper(abstract=t)],[]))


if __name__=='__main__':
    unittest.main()
