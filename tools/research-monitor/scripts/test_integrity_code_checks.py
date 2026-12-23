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

    @staticmethod
    def live_project(**changes):
        tree = {'oid': 'b' * 40, 'entries': [{'name': 'model.py', 'type': 'blob'}]}
        return dict({'isPrivate': False, 'isDisabled': False, 'isEmpty': False,
                     'latestRelease': None, 'primaryLanguage': {'name': 'Python'},
                     'defaultBranchRef': {'target': {'oid': 'a' * 40, 'tree': tree}}}, **changes)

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

    def test_live_tree_release_and_incomplete_responses(self):
        live = self.live_project()
        self.assertEqual(audit.direct_result(live), ('source', 1, 1))
        tree = live['defaultBranchRef']['target']['tree']
        tree['entries'] = [{'type': 'blob', 'name': 'README.md'}]
        self.assertEqual(audit.direct_result(live), ('docs', 0, 1))
        tree['oid'] = 'b' * 64
        self.assertIsNone(audit.direct_result(live))
        live['defaultBranchRef']['target']['oid'] = 'a' * 64
        self.assertEqual(audit.direct_result(live), ('docs', 0, 1))
        del tree['entries']
        self.assertIsNone(audit.direct_result(live))
        empty = self.live_project(defaultBranchRef=None, isEmpty=True)
        self.assertEqual(audit.direct_result(empty), ('empty', 0, 0))
        empty['latestRelease'] = {'tagName': 'v1'}
        self.assertEqual(audit.direct_result(empty), ('release', 0, 0))
        self.assertEqual(audit.direct_result(self.live_project(isPrivate=True)), ('unavailable', 0, 0))
        self.assertIsNone(audit.direct_result(self.live_project(isEmpty=True)))
        self.assertIsNone(audit.direct_result({'isEmpty': False}))
        self.assertIsNone(audit.direct_result(self.live_project(defaultBranchRef={})))

    def test_unavailable_is_an_explicit_result_but_query_errors_are_not(self):
        response = {'data': {'rateLimit': {'remaining': 900, 'limit': 1000},
                             'r0': None, 'r1': self.live_project(), 'r2': None},
                    'errors': [{'type': 'NOT_FOUND', 'path': ['r0']},
                               {'type': 'NOT_FOUND', 'path': ['r1', 'defaultBranchRef']},
                               {'type': 'FORBIDDEN', 'path': ['r2']}]}
        jobs = [('a/' + str(i), 'sig', True) for i in range(3)]
        with patch.object(audit.subprocess, 'run', return_value=SimpleNamespace(stdout=json.dumps(response))):
            found, reason = audit.probe(jobs, False, True)
        self.assertEqual(reason, 'invalid')
        self.assertEqual(found, {'a/0': [audit.TODAY, 'sig', 'unavailable', 0, 0]})
        response['errors'].append({'type': 'RATE_LIMITED'})
        with patch.object(audit.subprocess, 'run', return_value=SimpleNamespace(stdout=json.dumps(response))):
            self.assertEqual(audit.probe(jobs, False, True), ({}, 'budget'))

    def test_query_outages_differ_from_rate_limits_and_bad_credentials(self):
        for stdout, stderr, expected in (
            ('', 'gh: API rate limit exceeded', 'budget'),
            ('', 'HTTP 429', 'budget'),
            ('{"message":"You have exceeded a secondary rate limit"}', '', 'budget'),
            ('{"errors":[{"type":"RATE_LIMITED"}]}', '', 'budget'),
            ('{"data":{"rateLimit":{"remaining":10,"limit":1000}}}', '', 'budget'),
            ('', 'HTTP 401', 'invalid'),
            ('{"message":"Bad credentials"}', '', 'invalid'),
            ('{"message":"Service unavailable"}', '', 'unavailable'),
            ('', 'gateway timeout', 'unavailable'),
        ):
            with self.subTest(stdout=stdout, stderr=stderr), patch.object(
                audit.subprocess, 'run', return_value=SimpleNamespace(stdout=stdout, stderr=stderr)
            ):
                self.assertEqual(audit.probe([('a/one', 'sig', True)], False, True), ({}, expected))

    def test_exit_75_only_for_retryable_online_checks(self):
        name, key = 'a/live', 'github:a/live'
        projects = {name: ('sig', True, False, False, key, False)}
        manifest = self.root/'research-signals.json'
        manifest.write_text('{}')
        (self.root/'papers.json').write_text('{}')
        path = self.root/'priority.json'
        path.write_text(json.dumps([key]))
        output = self.root/'report.json'
        output.write_text('unchanged')
        args = ['--output', str(output), '--data', str(self.root), '--priority', str(path)]
        with patch.object(audit, 'inventory', return_value=projects), patch.object(
            audit, 'archive_rows', return_value=[]
        ), patch('sys.stderr', io.StringIO()):
            for error, maximum, calls in [('unavailable', 120, 3), ('partial', 120, 3), ('partial', 1, 1)]:
                with patch.object(audit, 'probe', return_value=({}, error)) as api:
                    with self.assertRaises(SystemExit) as exc:
                        audit.main(args + ['--max-requests', str(maximum)])
                    self.assertEqual(exc.exception.code, 75)
                    self.assertEqual(api.call_count, calls)
            for error in ('invalid', 'budget'):
                with patch.object(audit, 'probe', return_value=({}, error)) as api:
                    with self.assertRaisesRegex(ValueError, 'Missing fresh'):
                        audit.main(args + ['--max-requests', '1'])
                    self.assertEqual(api.call_count, 1)
            with patch.object(audit, 'probe', side_effect=AssertionError):
                for mode in (['--offline'], ['--max-requests', '0']):
                    with self.assertRaisesRegex(ValueError, 'Missing fresh'):
                        audit.main(args + mode)
            self.assertEqual(output.read_text(), 'unchanged')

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
        args = ['--data',str(self.root),'--output',str(output)]
        priority = self.root/'priority.json'
        priority.write_text('["github:example/experiment"]')
        args += ['--priority',str(priority)]
        response = {'data': {'rateLimit': {'remaining': 900, 'limit': 1000}, 'r0': self.live_project()}}
        with patch.object(audit.subprocess, 'run', return_value=SimpleNamespace(stdout=json.dumps(response))) as api:
            # Simulate timeout after the direct answer was flushed but before report publication.
            with patch.object(audit.tempfile, 'NamedTemporaryFile', side_effect=TimeoutError):
                with self.assertRaises(TimeoutError):
                    audit.main(args + ['--availability-only'])
            self.assertFalse(output.exists())
            query = json.loads(api.call_args.kwargs['input'])['query']
            self.assertIn('defaultBranchRef', query)
            self.assertIn('tree{oid entries{name type}}', query)
            self.assertIn('latestRelease', query)
            self.assertEqual(query.count('{'), query.count('}'))
        args.append('--offline')
        with patch.object(audit.subprocess, 'run', side_effect=AssertionError), patch('sys.stdout',io.StringIO()):
            with patch.dict(audit.os.environ, {'GITHUB_RUN_ATTEMPT': 'different'}):
                with self.assertRaisesRegex(ValueError, 'Missing fresh'):
                    audit.main(args)
            audit.main(args+['--xml',str(self.root)])
            first = json.loads(output.read_text())
            self.assertEqual(first['summary']['projects'],1)
            self.assertEqual(first['summary']['fullTexts'],1)
            self.assertEqual(first['summary']['priorityProjects'], 1)
            self.assertEqual(first['repositories']['example/experiment'][2:], ['source', 1, 1])
            self.assertEqual(first['sourceHashes']['papers'],
                             hashlib.sha256((self.root/'papers.json').read_bytes()).hexdigest())
            self.assertFalse(self.root.joinpath('result.json.journal').exists())
            # Even an exact same-day --previous report is not a response from this run.
            with self.assertRaisesRegex(ValueError, 'Missing fresh'):
                audit.main(args+['--previous',str(output)])
            self.assertEqual(first,json.loads(output.read_text()))
            shard.write_text('[]')
            with self.assertRaises(ValueError):
                audit.main(args)
            self.assertEqual(first,json.loads(output.read_text()))

    def test_changed_project_precedes_paper_links_in_both_modes(self):
        path = self.root/'priority.json'
        path.write_text('["arxiv:2501.00001", "github:z/changed"]')
        priority = audit.read_priority(path)
        data = {key: ('hash', key == 'z/changed', False, key == 'a/future', 'github:'+key, False)
                for key in ('a/future', 'b/older', 'z/changed')}
        for compact in (False, True):
            cache = {'z/changed':[audit.TODAY,'hash','source',1,2]}
            current = {'z/changed': [audit.TODAY, 'hash', 'docs', 0, 1]}
            with patch.object(audit, 'probe', side_effect=[(current, ''), ({}, '')]) as api:
                audit.scan_remote(data, {'z/paper', 'z/changed'}, cache, 2, self.root/'cache', compact, priority)
            self.assertEqual(api.call_args_list[0].args, ([('z/changed', 'hash', True)], False, True))
            self.assertEqual(cache['z/changed'][2], 'docs')
            background, mode = api.call_args_list[1].args
            self.assertEqual([r[0] for r in background], ['z/paper', 'a/future', 'b/older'])
            self.assertEqual(mode, compact)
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

    def test_partial_run_rechecks_only_missing_versions(self):
        name1, name2 = 'a/one', 'b/two'
        projects = {name: ('sig', False, False, False, 'github:' + name, False) for name in (name1, name2)}
        priority = {r[4] for r in projects.values()}
        journal = self.root/'journal'
        old = {'repositories': {k: [audit.TODAY, 'sig', 'source', 1, 1] for k in projects}}
        args = ([], projects, None, old, 1, journal)
        only_first = {name1: [audit.TODAY, 'sig', 'docs', 0, 1]}
        with patch.object(audit, 'probe', return_value=(only_first, 'partial')) as api:
            with self.assertRaisesRegex(ValueError, 'Missing fresh repository checks for 1 of 2'):
                audit.audit(*args, priority=priority, binding='run')
            self.assertEqual(api.call_count, 1)
        self.assertEqual(old['repositories'][name1][2], 'source')
        # An interrupted line after the last complete batch must not swallow the next answer.
        with journal.open('a') as f:
            f.write('{"direct":')
        second = {name2: [audit.TODAY, 'sig', 'unavailable', 0, 0]}
        with patch.object(audit, 'probe', return_value=(second, '')) as api:
            report = audit.audit(*args, priority=priority, binding='run')
            api.assert_called_once_with([(name2, 'sig', True)], False, True)
        self.assertEqual(report['summary']['priorityUnavailable'], 1)
        self.assertEqual({v['rule'] for v in report['findings']}, {'code-placeholder', 'code-unavailable'})
        with patch.object(audit, 'probe', side_effect=AssertionError):
            result = audit.audit([], projects, None, {}, 0, journal, priority=priority, binding='run')
            self.assertEqual(report['repositories'], result['repositories'])
            with self.assertRaisesRegex(ValueError, 'Missing fresh'):
                audit.audit([], projects, None, {}, 0, journal, priority=priority, binding='another-run')

    def test_reject_stale_documents_unknown_ids_and_legacy_journal(self):
        name, key = 'example/research', 'github:example/research'
        projects = {name: ('sig', True, False, False, key, False)}
        journal = self.root/'journal'
        old = {name: [audit.TODAY, 'sig', 'source', 1, 2]}
        for bad in (['2001-01-01', 'sig', 'source', 1, 2],
                    [audit.TODAY, 'other', 'source', 1, 2],
                    [audit.TODAY, 'sig', 'unchecked', 0, 0],
                    [audit.TODAY, 'sig', 'no-commits', 0, 0],
                    [audit.TODAY, 'sig', 'source', 0, 2],
                    [audit.TODAY, 'sig', 'docs', False, 2],
                    [audit.TODAY, 'sig', 'empty', 1, 2]):
            journal.write_text(json.dumps(old) + '\n' + json.dumps({'run': 'run', 'direct': {name: bad}}))
            with self.assertRaisesRegex(ValueError, 'Missing fresh'):
                audit.scan_remote(projects, set(), {}, 0, journal, priority={key}, binding='run')
        with self.assertRaisesRegex(ValueError, 'Unknown priority project'):
            audit.scan_remote(projects, set(), {}, 0, journal, priority={'github:other/name'})
        # Unchanged projects and paper-only updates may still use ordinary cached observations.
        self.assertEqual(audit.scan_remote(projects, set(), {}, 0, journal, priority={PAPER['id']}), 0)

    def test_smaller_retries_obey_one_shared_request_limit(self):
        projects = {f'a/repo{i}': ('sig', True, False, False, f'github:a/repo{i}', False) for i in range(20)}
        priority = {r[4] for r in projects.values()}
        def response(chunk, availability, direct):
            self.assertTrue(direct)
            self.assertFalse(availability)
            if len(chunk) > 16:
                return {}, 'partial'
            return {name: [audit.TODAY, sig, 'source', 1, 1] for name, sig, _ in chunk}, ''
        with patch.object(audit, 'probe', side_effect=response) as api:
            calls = audit.scan_remote(projects, {'a/link'}, {}, 3, self.root/'journal', True, priority)
            self.assertEqual(calls, 3)
            self.assertEqual(sorted(len(c.args[0]) for c in api.call_args_list), [4, 16, 20])
        with patch.object(audit, 'probe', return_value=({}, 'partial')) as api:
            with self.assertRaisesRegex(ValueError, 'after 2 requests'):
                audit.scan_remote(projects, set(), {}, 2, self.root/'journal', True, priority)
            self.assertEqual(api.call_count, 2)

    def test_drain_inflight_responses_at_quota_limit_and_stop_background_work(self):
        projects = {f'a/repo{i}': ('sig', True, False, False, f'github:a/repo{i}', False) for i in range(81)}
        priority = {r[4] for r in projects.values()}
        def respond(chunk, *_):
            return {k: [audit.TODAY, sig, 'source', 1, 1] for k, sig, _ in chunk}, 'budget'
        with patch.object(audit, 'probe', side_effect=respond) as api:
            cache = {}
            calls = audit.scan_remote(projects, {'a/link'}, cache, 120, self.root/'journal', True, priority)
            self.assertEqual(calls, 2)
            self.assertEqual(api.call_count, 2)
            self.assertEqual(cache.keys(), projects.keys())
        with patch.object(audit, 'probe', return_value=({}, 'budget')) as api:
            with self.assertRaisesRegex(ValueError, 'after 2 requests'):
                audit.scan_remote(projects, set(), {}, 120, self.root/'journal', True, priority)
            self.assertEqual(api.call_count, 2)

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
