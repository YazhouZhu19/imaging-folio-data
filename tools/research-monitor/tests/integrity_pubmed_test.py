import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from integrity_pubmed import audit, confirm, search


def xml(kind='Retracted Publication', original=123):
    return f'''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>{original}</PMID>
    <Article><PublicationTypeList><PublicationType>{kind}</PublicationType></PublicationTypeList></Article>
    <CommentsCorrectionsList><CommentsCorrections RefType="RetractionIn"><PMID>456</PMID>
    </CommentsCorrections></CommentsCorrectionsList></MedlineCitation>
    <PubmedData><ArticleIdList><ArticleId IdType="doi">10.1234/Study</ArticleId></ArticleIdList></PubmedData>
    </PubmedArticle></PubmedArticleSet>'''.encode()


class PubMedChecks(unittest.TestCase):
    def test_only_original_publication_type(self):
        self.assertEqual(confirm(xml(), ['123']), [{'pmid':'123','doi':'10.1234/study','noticePmid':'456'}])
        for name in ('Retraction of Publication', 'Published Erratum', 'Expression of Concern', 'Journal Article'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                confirm(xml(name), ['123'])

    def test_rejects_mixed_or_incomplete_responses(self):
        for body in (xml(original=321), b'<PubmedArticleSet/>', b'<!ENTITY x><a/>'):
            with self.assertRaises(ValueError):
                confirm(body, ['123'])
        with self.assertRaises(ValueError):
            search(2020, 2026, lambda *args, **kwargs: json.dumps({'esearchresult':{
                'querytranslation':'"retracted publication"[pt]', 'count':'2', 'idlist':['1']}}))

    def test_year_pagination_local_join_and_removed_id_recheck(self):
        calls=[]
        def fetch(endpoint, **kw):
            calls.append((endpoint,kw))
            if endpoint=='efetch':
                self.assertEqual(kw['id'],'123')
                return xml()
            start=int(kw['term'].split()[-1].split(':')[0])
            first=len(calls)==1
            keys=range(1,6001) if start==1900 else range(6001,12001)
            return json.dumps({'esearchresult':{
                'querytranslation':'"retracted publication"[pt]', 'count':'12000' if first else '6000',
                'idlist':list(map(str,keys))}})
        records=[{'id':'arxiv:sample','pmid':'456'},{'id':'p','pmid':'50000'}]
        data=audit(records, {'events':[{'pmid':'123'}]},'2026-12-23',fetch)
        self.assertEqual(len(calls),4)
        self.assertEqual(data['examined'],2)
        self.assertEqual(data['events'][0]['pmid'],'123')
