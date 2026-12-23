"""Offline reference audit tests. All metadata below is synthetic."""
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

if __package__:
    from . import integrity_references as refs
else:
    import integrity_references as refs


DAY = date(2026, 12, 23)
TITLE = 'Quantitative analysis of renal cell segmentation on magnetic resonance imaging'
REF = dict(index=1, doi='10.1234/laboratory', title=TITLE, author='Díaz', year=2023, asserted='publisher')
TARGET = dict(doi=REF['doi'], title='Mapping population clusters in rural economies',
              authors=['Wu'], year=2016)
ALT = dict(doi='10.9999/mri.4001', title=TITLE, authors=['Diaz', 'Martin'], year=2022)
PAPER = dict(id='doi:10.8888/paper', doi='10.8888/paper', title=TITLE, publishedAt='2026-01-01')


class VerificationTests(unittest.TestCase):
    def check(self, target=TARGET, cr=(ALT,), med=(ALT,), **changes):
        return refs.verify_reference(dict(REF, **changes), target, cr, med)

    def test_independent_identifier_title_author_year_conflict(self):
        result, evidence = self.check()
        self.assertEqual(result, 'conflicts')
        self.assertEqual(evidence['kind'], 'conflict')
        self.assertEqual(evidence['alternativeDoi'], ALT['doi'])
        self.assertFalse(evidence['authorMatch'])

    def test_punctuation_diacritics_and_year_shift(self):
        target = dict(ALT, doi=REF['doi'], title=TITLE.upper().replace('cell ', 'cell–') + '.')
        self.assertEqual(self.check(target, year=2013), ('verified', None))

    def test_author_mismatch_same_title(self):
        target = dict(TARGET, title=TITLE)
        self.assertEqual(self.check(target, (), ())[1]['kind'], 'author')

    def test_mismatched_doi_response_is_not_a_conflict(self):
        self.assertEqual(self.check(dict(TARGET, doi='10.5555/invalid'))[0], 'unresolved')

    def test_index_enrichment_cannot_accuse_a_paper(self):
        for asserted in ('unknown', 'crossref', 'index'):
            self.assertEqual(self.check(asserted=asserted)[0], 'mismatches')

    def test_typo_related_version_duplicate_candidates(self):
        typo = dict(ALT, doi='10.1234/laboratorx')
        self.assertEqual(self.check(cr=[typo], med=[typo])[0], 'mismatches')
        self.assertEqual(self.check(dict(TARGET, related=[ALT['doi']]))[1]['kind'], 'related-version')
        self.assertEqual(self.check(cr=[ALT, typo])[1]['kind'], 'ambiguous')

    def test_absence_is_not_evidence(self):
        self.assertEqual(self.check({}, (), ())[1]['kind'], 'unlocated')
        self.assertEqual(self.check({}, (), (), title='Editorial')[0], 'unresolved')
        self.assertEqual(self.check({})[1]['kind'], 'possible-match')
        self.assertEqual(self.check({}, doi='')[0], 'verified')
        self.assertEqual(self.check({}, (), (ALT,), doi='', asserted='index')[0], 'unresolved')
        self.assertEqual(self.check(author='')[0], 'unresolved')
        self.assertEqual(self.check(med=())[0], 'mismatches')
        self.assertEqual(self.check(year=1987)[0], 'mismatches')
        self.assertEqual(self.check(med=[dict(ALT, authors=['Lin'])])[0], 'mismatches')

    def test_duplicate_dois_titles_and_alternate_works_count_once(self):
        mock = Mock(day=DAY)
        mock.bibliography.return_value = ('crossref', 4, [REF, REF, dict(REF, doi='10.3456/z'),
                                            dict(REF, doi='10.3456/y', title=TITLE + ' 2')])
        mock.work.side_effect = lambda identifier: dict(TARGET, doi=identifier)
        mock.search.return_value = ([ALT], [ALT])
        stats = refs.audit(PAPER, mock, 12)
        self.assertEqual((stats['sampled'], stats['conflicts'], stats['mismatches']), (2, 1, 1))
        self.assertEqual(stats['evidence'][1]['kind'], 'shared-identifier')

    def test_avoid_misassigned_parent_identity(self):
        client = refs.Client(DAY, 1)
        client.work = Mock(return_value=dict(TARGET, refs=[REF]))
        self.assertEqual(refs.audit(PAPER, client, 10)['source'], 'identity-uncertain')


class ClientTests(unittest.TestCase):
    def response(self):
        result = Mock()
        result.__enter__ = Mock(return_value=result)
        result.__exit__ = Mock(return_value=None)
        result.read.return_value = json.dumps({
            'message': {'DOI': REF['doi'], 'title': [TITLE], 'abstract': 'secret',
                        'author': [{'family': 'Díaz'}], 'issued': {'date-parts': [[2023, 1]]},
                        'reference': [{'DOI': ALT['doi'], 'article-title': TITLE}]}}).encode()
        return result

    def test_cache_retains_metadata_only_and_expires(self):
        client = refs.Client(DAY, 1)
        with patch.object(refs.request, 'urlopen', return_value=self.response()) as fetch:
            work = client.work(REF['doi'], True)
            self.assertEqual(work['refs'][0]['doi'], ALT['doi'])
            self.assertNotIn('abstract', str(client.cache))
            self.assertEqual(client.work(REF['doi'], True), work)
            self.assertEqual(fetch.call_count, 1)
            self.assertRaises(refs.Unavailable, client.work, ALT['doi'])
        self.assertFalse(refs.Client(DAY + timedelta(days=30), 1, client.cache).cache)

    def test_rate_limited_stop_and_404_handling(self):
        for code in (403, 429, 404):
            client = refs.Client(DAY, 2)
            failure = HTTPError('https://api.crossref.org/', code, 'failure', {}, None)
            with patch.object(refs.request, 'urlopen', side_effect=failure) as fetch:
                if code == 404:
                    self.assertEqual(client.work(REF['doi']), {})
                else:
                    self.assertRaises(refs.Unavailable, client.work, REF['doi'])
                    self.assertRaises(refs.Unavailable, client.work, ALT['doi'])
                self.assertEqual(fetch.call_count, 1)

    def test_europe_pmc_references_are_separate_from_publisher_claims(self):
        payload = {'hitCount': 15, 'referenceList': {'reference': [
            {'title': TITLE, 'authorString': 'Diaz R, Wu X', 'pubYear': 2020, 'doi': ALT['doi']}]}}
        decoded = refs.decode('med-refs', payload)
        self.assertEqual(decoded['total'], 15)
        self.assertEqual(decoded['refs'][0]['asserted'], 'index')
        self.assertEqual(decoded['refs'][0]['doi'], '')

    def test_previous_rolls_over_and_disappeared_records_are_pruned(self):
        a, b = PAPER, dict(PAPER, id='doi:10.8888/paper2', doi='10.8888/paper2')
        skip = [dict(PAPER, id='arxiv:42'), dict(PAPER, id='future', publishedAt='2035-01-01')]
        client = refs.Client(DAY, 2)
        client.bibliography = Mock(return_value=('crossref', 0, []))
        first = refs.run([a, b] + skip, None, client, 1, 3)
        self.assertEqual(first['summary']['eligible'], 2)
        self.assertEqual(first['summary']['noUsableTitles'], 1)
        second = refs.run([a, b], first, client, 1, 3)
        self.assertEqual(len(second['records']), 2)
        self.assertEqual(second['summary']['attempted'], 1)
        third = refs.run([b], second, client, 1, 3)
        self.assertEqual([entry['id'] for entry in third['records']], [b['id']])
        self.assertEqual(third['summary']['attempted'], 0)
        client.day += timedelta(days=100)
        client.bibliography.side_effect = refs.Unavailable
        fourth = refs.run([b], third, client, 1, 3)
        self.assertEqual(fourth['summary']['attempted'], 1)
        self.assertEqual(fourth['records'], third['records'])

    def test_transient_failures_do_not_starve_unseen_papers(self):
        client = refs.Client(DAY, 1)
        client.bibliography = Mock(side_effect=[refs.Unavailable, ('crossref', 0, [])])
        papers = [PAPER, dict(PAPER, id='doi:10.8888/second', doi='10.8888/second')]
        old = refs.run(papers, None, client, 1, 1)
        self.assertIn(PAPER['id'], old['deferred'])
        new = refs.run(papers, old, client, 1, 1)
        self.assertEqual(new['records'][0]['id'], papers[1]['id'])

    def test_cli_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            papers, report = Path(folder) / 'in.json', Path(folder) / 'out.json'
            papers.write_text(json.dumps({'papers': [PAPER]}))
            with patch.object(refs.Client, 'bibliography', return_value=('crossref', 1, [REF])), \
                 patch.object(refs.Client, 'work', return_value=dict(ALT, doi=REF['doi'])), \
                 patch('builtins.print'):
                args = ['--papers', str(papers), '--output', str(report), '--previous', str(report)]
                refs.main(args)
                self.assertEqual(json.loads(report.read_text())['summary']['verified'], 1)
                refs.main(args)
                self.assertEqual(json.loads(report.read_text())['summary']['attempted'], 0)


class ProjectTests(unittest.TestCase):
    citation = ('@article{example, title={{Quantitative} analysis of renal cell segmentation on '
                'magnetic resonance imaging}, author={Díaz, Ana and Wu, Alice}, year=2023, '
                'doi={https://doi.org/10.1234/laboratory}}')

    def test_separate_entries_missing_title_and_truncation(self):
        text = self.citation + ' @misc{a, doi={10.8888/a}} ' + self.citation[:-1]
        rows = refs.readme_references(text)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['author'], 'Díaz')
        self.assertEqual(rows[0]['title'], TITLE)
        self.assertEqual(rows[0]['doi'], REF['doi'])
        self.assertEqual(rows[0]['asserted'], 'explicit')
        self.assertEqual(rows[1]['asserted'], 'excerpt')
        self.assertEqual(refs.verify_reference(rows[1], TARGET, [ALT], [ALT])[0], 'mismatches')

    def test_inconsistent_arxiv_identifiers_are_only_a_weak_signal(self):
        row = dict(REF, doi='10.48550/arxiv.2501.12345', eprint='2501.22222')
        category, evidence = refs.assess(row, None)
        self.assertEqual(category, 'mismatches')
        self.assertEqual(evidence['kind'], 'arxiv-identifier')
        self.assertEqual(evidence['eprintUrl'], 'https://arxiv.org/abs/2501.22222')

    def test_explicit_arxiv_number_can_resolve_a_preprint_missing_in_crossref(self):
        citation = self.citation.split('doi=')[0] + 'journal={arXiv preprint arXiv:2501.12345}}'
        row = refs.readme_references(citation)[0]
        self.assertEqual(row['doi'], '10.48550/arxiv.2501.12345')
        self.assertEqual(row['asserted'], 'excerpt')
        response = {'data': {'attributes': dict(doi=row['doi'], publicationYear=2025,
                                              titles=[dict(title=TITLE)], creators=[dict(familyName='Diaz')])}}
        actual = refs.decode('datacite', response)
        self.assertEqual(refs.verify_reference(row, actual), ('verified', None))

    def test_only_checksummed_public_readme_excerpts_are_read(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            public = dict(id='github:owner/project', kind='github', sourceId='github-public',
                          fullName='Owner/Project', url='https://github.com/Owner/Project',
                          readmeExcerpt=self.citation)
            rows = [public, dict(public, sourceId='private'), dict(public, url='https://other.invalid/')]
            raw = json.dumps(rows).encode()
            digest = hashlib.sha256(raw).hexdigest()
            path = f'research-signals/{digest}.json'
            (data / path).parent.mkdir()
            (data / path).write_bytes(raw)
            manifest = dict(schema='research-monitor-signals-source-v1', totalRecords=len(rows),
                            shards=[dict(path=path, count=len(rows), sha256=digest)])
            (data / 'research-signals.json').write_text(json.dumps(manifest))
            client = refs.Client(DAY, 1)
            client.work = Mock(return_value=dict(ALT, doi=REF['doi']))
            report = refs.run([], None, client, 1, 2, data=data)
            self.assertEqual(report['summary']['publicProjects'], 1)
            self.assertEqual(report['summary']['projectSampled'], 1)
            self.assertEqual(report['records'][0]['source'], 'github-readme')
            self.assertEqual(report['records'][0]['verified'], 1)
            (data / path).write_bytes(b'[]')
            self.assertRaises(ValueError, refs.read_projects, data)

    def test_changed_readme_invalidates_prior_check(self):
        client = refs.Client(DAY, 1)
        item = dict(id='github:owner/project', readmeHash='one', readmeRefs=[REF])
        with patch.object(refs, 'read_projects', return_value=({item['id']: item}, {})):
            client.work = Mock(return_value=dict(ALT, doi=REF['doi']))
            old = refs.run([], None, client, 1, 1, data='fixture')
            item['readmeHash'] = 'two'
            new = refs.run([], old, client, 1, 1, data='fixture')
            self.assertEqual(new['summary']['attempted'], 1)
            self.assertEqual(new['records'][0]['readmeHash'], 'two')


class FullTests(unittest.TestCase):
    def setUp(self):
        self.store = refs.BatchStore(None, DAY)
        self.addCleanup(self.store.close)

    def run_full(self, papers, previous=None, budget=0, priority=(), data=None):
        return refs.run_full(papers, previous, refs.Client(DAY, budget), self.store, data, priority)

    def test_full_scan_uses_every_reference_and_ignores_sample_caps(self):
        citations = [dict(REF, title=TITLE + f' model {i}', index=i, doi=f'10.1234/{i}')
                     for i in range(30)]
        self.store.add('refs', [PAPER['doi']], {PAPER['doi']: dict(
            refs=citations, total=len(citations), title=TITLE)})
        targets = {r['doi']: dict(ALT, doi=r['doi'], title=r['title']) for r in citations}
        self.store.add('work', targets, targets)
        with patch.object(refs.request, 'urlopen', side_effect=AssertionError):
            result = self.run_full([PAPER])
        stats = result['summary']['online']
        self.assertEqual((stats['complete'], stats['checked'], stats['verified']), (1, 30, 30))
        self.assertEqual(stats['identified'], 30)

    def test_local_links_own_doi_versions_ambiguity_and_no_materials(self):
        papers = [dict(PAPER, abstract='doi:10.8888/paper. https://arxiv.org/abs/2501.03333v2. '
                                      'doi:10.2345/xyz; doi:10.1234/external.'),
                  dict(id='arxiv:2501.03333', doi='10.9999/journal', title='A preprint'),
                  dict(id='a', doi='10.2345/xyz'), dict(id='b', doi='10.2345/xyz')]
        result = self.run_full(papers)
        stats = result['summary']['local']
        self.assertEqual((stats['identifiers'], stats['ambiguous'], stats['notInIndex'],
                          stats['indexedMatches'], stats['noMaterials']), (3, 1, 1, 1, 3))
        self.assertEqual(result['summary']['sampled'], 0)
        self.assertEqual(result['summary']['online']['pending'], 3)

    def test_retry_priority_and_cache_resume(self):
        a, b = PAPER, dict(PAPER, id='new', doi='10.5555/new')
        def fake(kind, ids, client, decode):
            client.requests += 1
            self.store.add(kind, ids, {v: dict(title=TITLE, total=0, refs=[]) for v in ids})
            return len(ids)
        with patch.object(self.store, 'fetch', side_effect=fake) as fetch:
            first = self.run_full([a, b], budget=1, priority=['new'])
            self.assertEqual(fetch.call_args.args[1], [b['doi']])
            self.assertEqual(first['summary']['online']['pending'], 1)
            second = self.run_full([a, b], previous=first, budget=1)
            self.assertEqual(fetch.call_args.args[1], [a['doi']])
            self.assertEqual(second['summary']['online']['noBibliography'], 2)

    def test_local_title_author_match_and_bad_parent(self):
        target = dict(id='t', doi=REF['doi'], title=TITLE, authors=[{'name': 'Ana Díaz'}])
        parent = dict(PAPER, title='European data systems in chemistry')
        self.store.add('refs', [PAPER['doi']], {PAPER['doi']: dict(refs=[REF], total=1, title=TITLE)})
        good = self.run_full([PAPER, target])
        self.assertEqual(good['summary']['online']['localChecks'], 1)
        bad = self.run_full([parent, target], previous=good)
        self.assertEqual(bad['summary']['online']['identityUncertain'], 1)
        self.assertEqual(bad['summary']['verified'], 0)

    def test_publisher_and_index_never_double_count_same_reference(self):
        p = dict(PAPER, pmid='112233')
        self.store.add('refs', [p['doi']], {p['doi']: dict(title=TITLE, refs=[REF], total=1)})
        medref = dict(REF, title='', doi='', pmid='123', citation='Diaz A. ' + TITLE + '. Journal 2024.')
        self.store.add('pubmed', [p['pmid']], {p['pmid']: dict(title=TITLE, refs=[medref], total=1)})
        self.store.add('medwork', ['123'], {'123': dict(ALT, doi=REF['doi'], pmid='123')})
        report = self.run_full([p])
        self.assertEqual(report['summary']['verified'], 1)
        stats = report['summary']['online']
        self.assertEqual((stats['crossrefEntries'], stats['pubmedEntries'], stats['identified']), (1, 1, 1))

    def test_indeterminate_organization_byline_and_nonpublisher_author(self):
        self.store.add('refs', [PAPER['doi']], {PAPER['doi']: dict(title=TITLE, refs=[REF], total=1)})
        self.store.add('work', [REF['doi']], {REF['doi']: dict(
            ALT, authors=['Example Study Group'], doi=REF['doi'])})
        report = self.run_full([PAPER])
        self.assertEqual(report['summary']['unresolved'], 1)
        self.assertEqual(report['summary']['mismatches'], 0)

    def test_newer_publisher_correction_clears_only_reverified_disputes(self):
        def register(ref, target):
            self.store.add('refs', [PAPER['doi']], {PAPER['doi']: dict(title=TITLE, refs=[ref], total=1)})
            self.store.add('work', [ref['doi']], {ref['doi']: target})
        register(REF, TARGET)
        prior = self.run_full([PAPER])
        old = prior['records'][0]
        self.assertEqual(old['mismatches'], 1)
        fixed = dict(REF, doi=ALT['doi'])
        register(fixed, ALT)
        # A same-day result cannot establish which observation is newer.
        self.assertEqual(self.run_full([PAPER], prior)['summary']['mismatches'], 1)
        old['checked'] = (DAY - timedelta(days=1)).isoformat()
        for ref, target in (
            (fixed, {}),
            (fixed, dict(ALT, authors=[])),
            (dict(fixed, index=2), ALT),
            (dict(fixed, title=TARGET['title']), dict(ALT, title=TARGET['title'])),
        ):
            register(ref, target)
            self.assertEqual(self.run_full([PAPER], prior)['summary']['mismatches'], 1)
        for ref, target in ((fixed, ALT), (dict(REF, title=TARGET['title'], author='Wu'), TARGET)):
            register(ref, target)
            new = self.run_full([PAPER], prior)['records'][0]
            self.assertEqual((new['mismatches'], new['verified'], new['evidence']), (0, 1, []))
            self.assertEqual(new['checked'], DAY.isoformat())

    def test_prior_results_survive_upstream_outage(self):
        a = dict(PAPER, id='a')
        previous = dict(version=1, records=[dict(id='a', doi=PAPER['doi'], pmid='', source='crossref',
                                                checked='2026-12-21', sampled=1, verified=1, mismatches=0,
                                                conflicts=0, unresolved=0, evidence=[], total=1, usableTitles=1)])
        denied = HTTPError('https://api.crossref.org', 429, 'limited', {}, None)
        with patch.object(refs.request, 'urlopen', side_effect=denied):
            report = self.run_full([a, dict(PAPER, id='b', doi='10.1234/b')], previous, budget=2)
        self.assertEqual(report['records'], previous['records'])
        self.assertEqual(report['summary']['online']['failed'], 1)
        self.assertEqual(report['summary']['errors'], 1)

    def test_full_cli_validates_source_and_priority(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            signals = dict(schema='research-monitor-signals-source-v1', totalRecords=0, shards=[])
            (data / 'research-signals.json').write_text(json.dumps(signals))
            (data / 'papers.json').write_text('{}')
            archive, report, ids = data / 'archive.json', data / 'out.json', data / 'priority.json'
            archive.write_text(json.dumps(dict(papers=[PAPER])))
            ids.write_text(json.dumps([PAPER['id']]))
            with patch('builtins.print'):
                refs.main(['--full', '--papers', str(archive), '--data', str(data),
                           '--output', str(report), '--max-requests', '0', '--priority', str(ids)])
            payload = json.loads(report.read_text())
            self.assertEqual(payload['summary']['priority'], 1)
            self.assertEqual(payload['sourceHashes']['papers'], hashlib.sha256(b'{}').hexdigest())

    def test_malformed_batch_never_commits_and_cache_expires(self):
        with self.assertRaises(ValueError):
            self.store.import_crossref('refs', [PAPER['doi']],
                                       {'message': {'items': [], 'total-results': 2}}, refs.decode)
        self.assertFalse(self.store.keys('refs'))
        with self.assertRaises(ValueError):
            self.store.add('refs', ['10.1234/a'], {'10.1234/other': {}})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'batch.sqlite3'
            cache = refs.BatchStore(path, DAY, 2)
            cache.add('refs', ['a'], {})
            cache.close()
            cache = refs.BatchStore(path, DAY + timedelta(days=2), 2)
            self.assertIsNone(cache.get('refs', 'a'))
            cache.close()

    def test_pubmed_xml_extracts_index_only_no_abstract_or_raw_arbitrary_fields(self):
        from xml.etree import ElementTree as ET
        xml = ET.fromstring('<PubmedArticle><MedlineCitation><PMID>9876</PMID><Article>'
                            '<ArticleTitle>Example <i>in vitro</i> title</ArticleTitle>'
                            '<Abstract>excluded</Abstract></Article></MedlineCitation>'
                            '<PubmedData><ReferenceList><Reference><Citation>Diaz T. Title.</Citation>'
                            '<ArticleIdList><ArticleId IdType="pubmed">123</ArticleId></ArticleIdList>'
                            '</Reference></ReferenceList></PubmedData></PubmedArticle>')
        med, row = refs.pubmed_record(xml)
        self.assertEqual((med, row['title'], row['total']), ('9876', 'Example in vitro title', 1))
        self.assertNotIn('excluded', str(row))
        self.assertEqual(row['refs'][0]['pmid'], '123')
        self.assertEqual(row['refs'][0]['asserted'], 'index')


if __name__ == '__main__':
    unittest.main()
