"""Offline regression tests for code availability checks."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if __package__:
    from . import integrity_code_checks as audit
else:
    import integrity_code_checks as audit


PAPER = {'id': 'doi:10.1001/example', 'doi': '10.1001/example', 'pmcid': 'PMC12345',
         'title': 'A new segmentation model',
         'abstract': 'We propose an automated segmentation algorithm for volumetric scans.'}


class CodeChecks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / 'PMC12345.xml'

    def xml(self, extras=''):
        self.path.write_text('<article><front><article-meta><article-id pub-id-type="pmcid">PMC12345</article-id>'
                             '<article-id pub-id-type="doi">10.1001/example</article-id></article-meta></front>'
                             '<body><p>' + 'Image experiments. ' * 60 + '</p>' + extras + '</body></article>')

    def info(self, **changes):
        return audit.disclosure(dict(PAPER, **changes), self.root, None)

    def test_scope_and_identity(self):
        info = self.info()
        self.assertEqual(audit.paper_finding(PAPER, info, {})[0], 'code-undisclosed')
        self.xml('<ref-list><ref><p>Code is available at github.com/cited/unrelated</p></ref></ref-list>')
        result = self.info()
        self.assertEqual(audit.paper_finding(PAPER, result, {})[0], 'code-missing')
        self.assertEqual(self.info(doi='10.1001/unrelated')[1], 'abstract')
        self.assertEqual(self.info(title='A systematic review of machine learning')[1], 'other')
        self.path.unlink()
        self.assertEqual(audit.disclosure(PAPER, self.root, result), result)
        self.assertEqual(audit.disclosure(dict(PAPER, version='2'), self.root, result)[1], 'abstract')

    def test_supplement_and_disclosure(self):
        self.xml('<media xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="scripts.py"/>')
        self.assertEqual(self.info()[2], 'supplement')
        self.xml('<p>The Python code is provided in Supplementary File 1.</p>')
        self.assertIsNone(audit.paper_finding(PAPER, self.info(), {}))
        self.xml('<p>Implementation details are available in the supplementary table.</p>')
        self.assertEqual(self.info()[2], 'declared')
        self.xml('<p>We verified implementation details for segmentation of the appendix.</p>')
        self.assertNotEqual(self.info()[2], 'supplement')
        self.xml('<p>Code is available at https://zenodo.org/records/100.</p>')
        self.assertEqual(self.info()[2], 'external')
        self.xml('<p>The code is available upon reasonable request.</p>')
        self.assertEqual(self.info()[2], 'restricted')
        self.xml('<sec><title>Code availability</title><p>https://github.com/Example/Experiment.git</p></sec>')
        self.assertEqual(self.info()[3], ['example/experiment'])

    def test_project_evidence(self):
        def status(*files, **options):
            row = {'object': {'entries':[{'name': name, 'type': 'blob'} for name in files]}, **options}
            return audit.classify_repo(row, True)[0]
        self.assertEqual(status('README.md', 'plot.png'), 'docs')
        self.assertEqual(status('README.md', 'inference.py'), 'source')
        self.assertEqual(status('README.md', latestRelease={'tagName':'v1'}), 'release')
        self.assertEqual(status('README.md', isPrivate=True), 'unavailable')
        self.assertEqual(status(isEmpty=True), 'empty')
        self.assertEqual(status(), 'unchecked')
        self.assertEqual(status('weights.pt'), 'indeterminate')

    def test_failures_and_injection(self):
        response = {'data': {'rateLimit':{'remaining':2000}, 'r0':None, 'r1':None},
                    'errors':[{'type':'NOT_FOUND', 'path':['r0']}, {'type':'FORBIDDEN', 'path':['r1']}]}
        with patch.object(audit.subprocess,'run',return_value=SimpleNamespace(stdout=json.dumps(response))) as api:
            found, reason = audit.probe([('a/one','stamp',True), ('a/two','other',True)])
            self.assertEqual(found['a/one'][2], 'unavailable')
            self.assertNotIn('a/two', found)
            self.assertEqual(reason, 'partial')
            with self.assertRaises(ValueError):
                audit.probe([('a/x"bad','stamp',True)])
            self.assertEqual(api.call_count,1)
        self.assertEqual(audit.links('https://notgithub.com/evil/bad https://github.com/a/one.'), ['a/one'])
        self.assertEqual(audit.repository('a/..'), '')

    def test_missing_child_data_is_not_missing_repository(self):
        response = {'data': {'rateLimit': {'remaining': 900, 'limit': 1000},
                             'r0': {'isEmpty': False, 'object': None}},
                    'errors': [{'type': 'NOT_FOUND', 'path': ['r0', 'object']}]}
        with patch.object(audit.subprocess,'run',return_value=SimpleNamespace(stdout=json.dumps(response))):
            found, reason = audit.probe([('a/one','stamp',True)])
            self.assertEqual(found,{})
            self.assertEqual(reason,'partial')

    def test_nonempty_history_without_default_branch_listing(self):
        data = {'rateLimit': {'remaining': 900, 'limit': 1000}, 'r0': {'isEmpty': False, 'object': None}}
        with patch.object(audit.subprocess, 'run', return_value=SimpleNamespace(stdout=json.dumps({'data':data}))):
            found, reason = audit.probe([('a/one','stamp',True)])
        self.assertEqual(reason,'')
        self.assertEqual(found['a/one'][2:3], ['nonempty'])

    def test_partial_checks_and_alternatives(self):
        info = self.info(abstract=PAPER['abstract']+' https://github.com/a/one and github.com/b/two')
        repo = {'a/one':[audit.TODAY, 'x', 'docs', 0, 1]}
        self.assertIsNone(audit.paper_finding(PAPER, info, repo))
        repo['b/two']=[audit.TODAY,'x','release',0,4]
        self.assertIsNone(audit.paper_finding(PAPER, info, repo))
        repo['b/two'][2]='docs'
        self.assertEqual(audit.paper_finding(PAPER, info, repo)[0], 'code-placeholder')
        repo['b/two'][2]='no-commits'
        self.assertIsNone(audit.paper_finding(PAPER, info, repo, releases={'b/two'}))
        repo['a/one'][2]='no-commits'
        self.assertEqual(audit.paper_finding(PAPER, info, repo)[0], 'code-empty')

    def test_code_availability_notes_and_dependency_urls(self):
        self.xml('<p>Analysis used the package at https://github.com/example/dependency.</p>')
        self.assertEqual(self.info()[2], 'ambiguous')
        self.xml('<notes><title>Code availability</title><p>At https://github.com/example/ours.</p></notes>')
        self.assertEqual(self.info()[3], ['example/ours'])
        self.xml('<p>Our data processing scripts associated with model training and evaluation '
                 'are publicly available at https://github.com/example/ours.</p>')
        self.assertEqual(self.info()[3], ['example/ours'])

    def test_compact_probe_and_release_guard(self):
        response = {'data': {'rateLimit':{'remaining':2000, 'limit':5000}, 'r0':{'isEmpty': True},
                             'r1':{'isEmpty': False}, 'r2':{'isEmpty': False, 'isPrivate': True}}}
        with patch.object(audit.subprocess,'run',return_value=SimpleNamespace(stdout=json.dumps(response))) as api:
            observed, error = audit.probe([(key,'stamp',True) for key in ('a/one','b/two','c/three')], True)
            self.assertFalse(error)
            self.assertNotIn('entries', json.loads(api.call_args.kwargs['input'])['query'])
            self.assertEqual([r[2] for r in observed.values()], ['no-commits', 'nonempty', 'unavailable'])
            project = {'a/one':('stamp',False,True,False,'github:a/one',False)}
            out = audit.audit([],project,None,{'repositories': observed},0,self.root/'cache')
            self.assertFalse(out['findings'])

    def test_cli_manifest_binding_and_offline_resume(self):
        project = {'kind':'github','fullName':'Example/Experiment','id':'github:example/experiment',
                   'pushedAt':'2026-12-01T00:00:00Z'}
        for kind, rows, counter in [('papers',[PAPER],'totalStored'),
                                    ('research-signals',[project,{'kind':'news'}],'totalRecords')]:
            shard = self.root / kind / 'chunk.json'
            shard.parent.mkdir()
            shard.write_text(json.dumps(rows))
            info = {'path':kind+'/chunk.json','count':len(rows),
                    'sha256':hashlib.sha256(shard.read_bytes()).hexdigest()}
            (self.root / (kind + '.json')).write_text(json.dumps({counter:len(rows), 'shards':[info]}))
        self.xml('<p>Code is available at github.com/example/experiment.</p>')
        output = self.root/'result.json'
        args = ['--data',str(self.root),'--output',str(output),'--offline']
        priority = self.root/'priority.json'
        priority.write_text('["github:example/experiment"]')
        args += ['--priority',str(priority)]
        with patch.object(audit.subprocess, 'run', side_effect=AssertionError), patch('sys.stdout',io.StringIO()):
            audit.main(args+['--xml',str(self.root)])
            first = json.loads(output.read_text())
            self.assertEqual(first['summary']['projects'],1)
            self.assertEqual(first['summary']['fullTexts'],1)
            self.assertEqual(first['sourceHashes']['papers'],
                             hashlib.sha256((self.root/'papers.json').read_bytes()).hexdigest())
            audit.main(args+['--previous',str(output)])
            self.assertEqual(first,json.loads(output.read_text()))
            shard.write_text('[]')
            with self.assertRaises(ValueError):
                audit.main(args)
            self.assertEqual(first,json.loads(output.read_text()))

    def test_changed_project_follows_paper_links_in_both_modes(self):
        path = self.root/'priority.json'
        path.write_text('["arxiv:2501.00001", "github:z/changed"]')
        priority = audit.read_priority(path)
        data = {key: ('hash', key == 'z/changed', False, key == 'a/future', 'github:'+key, False)
                for key in ('a/future', 'b/older', 'z/changed')}
        for compact in (False, True):
            cache = {'z/changed':[audit.TODAY,'hash','source',1,2]}
            with patch.object(audit, 'probe', return_value=({},'')) as api:
                audit.scan_remote(data, {'z/paper'}, cache, 1, self.root/'cache', compact, priority)
            self.assertEqual([r[0] for r in api.call_args.args[0]],
                             ['z/paper', 'z/changed', 'a/future', 'b/older'])
            self.assertEqual(api.call_args.args[1],compact)
        for malformed in ('{}', '[42]', '[""]'):
            path.write_text(malformed)
            with self.assertRaises(ValueError):
                audit.read_priority(path)

    def test_absent_language_and_stale_evidence(self):
        projects = {'a/one':('new',False,False,False,'github:a/one',False)}
        prior={'repositories': {'a/one':[audit.TODAY,'old','empty',0,0]}}
        with patch.object(audit.subprocess,'run',side_effect=AssertionError):
            out = audit.audit([],projects,self.root,prior,0,self.root/'cache')
            self.assertFalse(out['findings'])
            self.assertFalse(out['repositories'])
            self.assertEqual(out['summary']['projects'], 1)
            prior['repositories']['a/one'][1]='new'
            out = audit.audit([],projects,self.root,prior,0,self.root/'cache')
            self.assertEqual(out['findings'][0]['rule'],'code-empty')

    def test_indirect_matches_are_provisional(self):
        row = dict(PAPER, id='arxiv:2401.00123')
        info = self.info()
        match = {'repository':'example/experiment', 'evidence':'The project cites this paper.'}
        for state, expected in [('empty','code-empty'), ('docs','code-placeholder'),
                                ('unavailable','code-unavailable'), ('nonempty','code-undisclosed')]:
            cache = {match['repository']:[audit.TODAY,'stamp',state,0,0]}
            rule, text, link = audit.paper_finding(row, info, cache, match)
            self.assertEqual(rule,expected)
            self.assertTrue(text.startswith(match['evidence']))
            self.assertEqual(link, 'https://github.com/example/experiment')
        cache[match['repository']][2] = 'source'
        self.assertIsNone(audit.paper_finding(row, info, cache, match))

    def test_refresh_does_not_replace_a_file_check_with_a_visibility_flag(self):
        journal = self.root/'journal'
        cache = {'a/one': [audit.TODAY,'stamp','source',2,3]}
        data = {'a/one':[audit.TODAY,'stamp','nonempty',0,0],
                'a/two':[audit.TODAY,'other','nonempty',0,0]}
        journal.write_text(json.dumps(data)+'\n{"partial"')
        audit.restore_journal(journal,cache)
        self.assertEqual(cache['a/one'][2], 'source')
        self.assertEqual(cache['a/two'][2], 'nonempty')


if __name__ == '__main__':
    unittest.main()
