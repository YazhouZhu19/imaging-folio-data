"""Offline fixtures for the independent repository checks."""

from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if __package__:
    from . import integrity_repository_checks as verifier
else:
    import integrity_repository_checks as verifier


class Checks(unittest.TestCase):
    slug = 'team/project'
    stamp = '2026-06-01T05:03:10+00:00'
    created = '2024-01-01T10:00:00Z'
    signature = 'abcdef0123456789'
    now = datetime(2026, 6, 1, 6, tzinfo=timezone.utc)
    key = 'github:' + slug

    def setUp(self):
        self.meta = (self.signature, False, False, False, self.key, False)
        self.catalog = {self.slug: self.meta}
        self.jobs = {self.slug: dict(sig=self.signature, kind='recent', key=self.key, release=False)}
        self.response = dict(
            nameWithOwner='Team/Project',
            id='node1',
            createdAt=self.created,
            isPrivate=False,
            isDisabled=False,
            isEmpty=True,
            latestRelease=None,
            defaultBranchRef=None,
            releases={'totalCount': 0},
            branches={'totalCount': 0},
            tags={'totalCount': 0},
        )
        self.record = dict(
            name=self.slug,
            sig=self.signature,
            canonical=self.slug,
            stamp=self.stamp,
            status='source',
            code=1,
            files=5,
            head='1' * 40,
            tree='2' * 40,
        )
        self.prior = dict(
            version=1,
            checked='2026-06-01',
            repositories={self.slug: ['2026-06-01', self.signature, 'empty', 0, 0]},
        )

    def result(self, response, aliases=None, created=None):
        return verifier.confirmed(
            self.catalog,
            {self.slug: created or self.created},
            {self.slug: (self.stamp, response)},
            aliases or {},
        )

    def test_confirm_requires_public_repository_and_null_default_branch(self):
        proof = self.result(self.response)[self.key]
        self.assertEqual(proof['branches'], 0)
        self.assertEqual(proof['nodeId'], 'node1')
        self.assertIsNone(proof['head'])
        for change in [
            dict(isPrivate=True),
            dict(isDisabled=True),
            dict(isEmpty=False),
            dict(defaultBranchRef={}),
            dict(latestRelease={}),
            dict(id=''),
            dict(createdAt='2026-06-01T05:03:10Z'),
        ]:
            self.assertFalse(self.result(dict(self.response, **change)))
        for key in self.response:
            self.assertFalse(self.result({k: v for k, v in self.response.items() if k != key}), key)
        self.assertTrue(self.result(self.response, created='2024-01-01T10:00:00.000Z'))

    def test_nonzero_or_unknown_releases_refs_tags_block_confirmation(self):
        for key in ['releases', 'branches', 'tags']:
            for count in [None, False, -1, 1, '0']:
                self.assertFalse(self.result({**self.response, key: dict(totalCount=count)}))

    def test_renames_require_a_second_lookup_and_stable_identity(self):
        row = dict(self.response, nameWithOwner='Two/Repo')
        self.assertFalse(self.result(row))
        self.assertFalse(self.result(row, {'two/repo': (self.stamp, dict(row, id='other'))}))
        self.assertFalse(self.result(row, {'two/repo': (self.stamp, dict(row, isEmpty=False))}))
        self.assertFalse(self.result(row, {'two/repo': (self.stamp, self.response)}))
        proof = self.result(row, {'two/repo': (self.stamp, row)})
        self.assertEqual(proof[self.key]['canonical'], 'two/repo')

    def test_select_empty_filters_stale_observations_and_known_releases(self):
        def run():
            return verifier.select_empty(self.catalog, self.prior, self.now.date())

        self.assertEqual(run(), [self.slug])
        self.prior['repositories'][self.slug][2] = 'no-commits'
        self.assertEqual(run(), [self.slug])
        self.prior['repositories'][self.slug][0] = '2025-06-01'
        self.assertFalse(run())
        self.prior['repositories'][self.slug][0] = '2026-06-01'
        self.catalog[self.slug] = (self.signature, False, True, False, self.key, False)
        self.assertFalse(run())
        self.assertFalse(self.result(self.response))

    def test_partially_failed_graphql_requests_are_never_evidence_of_emptiness(self):
        def run(errors):
            reply = dict(
                data={'rateLimit': {'limit': 5000, 'remaining': 3700}, 'r0': self.response}, errors=errors
            )
            with patch.object(
                verifier.subprocess, 'run', return_value=SimpleNamespace(stdout=json.dumps(reply))
            ):
                return verifier.request([self.slug])

        self.assertFalse(run([dict(path=['r0', 'tags'], type='NOT_FOUND')])[0])
        self.assertEqual(run([dict(type='RATE_LIMITED')]), ({}, True))
        self.assertEqual(len(run([])[0]), 1)
        with patch.object(verifier.subprocess, 'run') as api:
            with self.assertRaises(ValueError):
                verifier.request(['team/bad"slug'])
            api.assert_not_called()

    def test_confirmation_budget_rotation_and_priority(self):
        names = [f'team/project{i:03d}' for i in range(137)]
        catalog = {k: (*self.meta[:4], 'github:' + k, False) for k in names}

        def selection(hour, priority, batch=10, maximum=10):
            return verifier.confirmation_queue(names, catalog, priority, batch, maximum, hour)

        priority = {'github:' + names[-1], 'doi:unrelated'}
        a = selection(0, priority)
        b = selection(1, priority)
        self.assertEqual(len(a), 90)
        self.assertEqual(a[0], names[-1])
        self.assertEqual(len(set(a)), len(a))
        self.assertEqual(set(a + b), set(names))
        self.assertFalse(selection(0, priority, maximum=0))
        self.assertEqual(len(selection(0, priority, maximum=1)), 10)
        self.assertEqual(len(selection(0, priority, maximum=24)), len(names))
        crowded = {'github:' + k for k in names[:120]}
        self.assertEqual(len(set(selection(0, crowded)) & set(names[120:])), 9)
        self.assertEqual(set(k for hour in range(4) for k in selection(hour, crowded)), set(names))
        self.assertEqual(selection(0, crowded, batch=1, maximum=1), [names[0]])
        self.assertIn(selection(9, crowded, batch=1, maximum=1)[0], names[120:])

    def test_confirmation_budget_preserves_redirects_but_cannot_override_rate_stop(self):
        current = datetime.now(timezone.utc).date().isoformat()
        self.prior['checked'] = current
        self.prior['sourceHashes'] = {'papers': 'a', 'signals': 'b'}
        self.prior['repositories'][self.slug][0] = current
        raw = dict(self.response, nameWithOwner='two/repo')
        original = {'kind': 'github', 'fullName': self.slug, 'publishedAt': self.created}
        args = SimpleNamespace(data=Path('.'), workers=1, batch=1, max_requests=2, priority=None)
        for low in (True, False):

            def fetch(group):
                return {group[0]: (self.stamp, raw)}, low

            with patch.object(verifier, 'hashes', return_value=self.prior['sourceHashes']), patch.object(
                verifier, 'archive_rows', return_value=[original]
            ), patch.object(verifier, 'request', side_effect=fetch) as calls:
                results = verifier.confirm(args, self.prior, self.catalog)
            self.assertEqual(bool(results), not low)
            self.assertEqual(calls.call_count, 1 if low else 2)

    def test_clients_respect_rate_reserves(self):
        with patch.object(verifier, 'request', return_value=({}, True)) as call:
            result, budget = verifier.batches([self.slug] * 200, 2, 1, 40)
            self.assertEqual((result, budget), ({}, 0))
            self.assertEqual(call.call_count, 1)
        with patch.object(verifier, 'request') as call:
            self.assertEqual(verifier.batches([self.slug], 5, 1, 0), ({}, 0))
            call.assert_not_called()

    def receipt(self, **change):
        return verifier.validate_receipt({**self.record, **change}, self.jobs[self.slug], self.now)

    def test_validate_evidence_requires_real_git_head_tree_and_counts(self):
        self.assertEqual(self.receipt(), ['2026-06-01', self.signature, 'source', 1, 5])
        for change in [
            dict(head=None),
            dict(tree='0' * 40),
            dict(code=-1),
            dict(code=6),
            dict(files=True),
            dict(status='docs'),
            dict(status='empty'),
            dict(sig='other'),
            dict(canonical='bad'),
            dict(stamp='2027-04-12T09:00:00+00:00'),
            dict(stamp='2026-03-01T00:00:00'),
        ]:
            with self.assertRaises(ValueError):
                self.receipt(**change)
        self.assertEqual(
            self.receipt(
                status='unavailable', cause='not-found', head=None, tree=None, code=0, files=0, canonical=None
            )[2],
            'unavailable',
        )
        self.assertEqual(self.receipt(status='nonempty', files=0, code=0)[2], 'nonempty')

    def test_supplemental_empty_proof_requires_prior_live_empty_history(self):
        empty = self.result(self.response)[self.key]
        receipt = dict(self.record, status='no-commits', files=0, code=0, head=None, tree=None)

        def merge(records, extras):
            return verifier.import_observations(
                self.jobs, records, [], extras, self.prior, self.catalog, self.now
            )

        self.assertEqual(merge([receipt], [empty])[0]['repositories'][self.slug][2], 'empty')
        with self.assertRaises(ValueError):
            merge([self.record], [empty])
        with self.assertRaises(ValueError):
            merge([receipt], [dict(empty, branches=1)])
        with self.assertRaises(ValueError):
            merge([receipt], [empty, empty])

    def test_merge_rejects_partial_or_duplicate_worklists_and_skips_changed_inputs(self):
        def merge(rows):
            return verifier.import_observations(self.jobs, rows, [], [], self.prior, self.catalog, self.now)

        for rows in [[], [self.record, self.record], [dict(self.record, name='other/project')]]:
            with self.assertRaises(ValueError):
                merge(rows)
        cache, counts = merge([self.record])
        self.assertEqual(cache['repositories'][self.slug][2], 'source')
        self.assertTrue(cache['cacheOnly'])
        self.assertNotIn('sourceHashes', cache)
        self.catalog[self.slug] = ('changed', *self.meta[1:])
        cache, counts = merge([self.record])
        self.assertEqual(counts['staleOrRemoved'], 1)
        self.assertFalse(cache['repositories'])

    def test_atomic_outputs_and_matching_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'verify.json'
            verifier.write_json(target, {self.key: self.record})
            self.assertEqual(list(verifier.observations(target)), [self.record])
            verifier.write_json(target, {'github:other/project': self.record})
            with self.assertRaises(ValueError):
                list(verifier.observations(target))
            verifier.write_json(target, {})
            self.assertFalse(list(verifier.observations(target)))

    def test_scan_freezes_only_requested_records(self):
        self.assertEqual(verifier.scan_jobs(self.catalog, self.prior, self.now.date(), 'pending'), {})
        self.assertEqual(verifier.scan_jobs(self.catalog, self.prior, self.now.date(), 'all'), self.jobs)
        self.prior['repositories'][self.slug][2] = 'nonempty'
        self.assertEqual(verifier.scan_jobs(self.catalog, self.prior, self.now.date(), 'trees'), self.jobs)
        self.prior['repositories'][self.slug][1] = 'new-scan'
        self.assertEqual(verifier.scan_jobs(self.catalog, self.prior, self.now.date(), 'pending'), self.jobs)

    def test_tree_evidence_uses_git_objects_and_discards_entry_names(self):
        def result(entries):
            tree = {'oid': 'b' * 40, 'entries': entries}
            target = {'oid': 'a' * 40, 'tree': tree}
            repo = dict(self.response, isEmpty=False, defaultBranchRef={'target': target})
            return verifier.tree_observation(self.slug, self.signature, self.stamp, repo)

        raw = result([dict(name='never-run.py', type='blob'), dict(name='assets', type='tree')])
        self.assertEqual(raw['status'], 'source')
        self.assertEqual((raw['code'], raw['files']), (1, 2))
        self.assertEqual((raw['head'], raw['tree']), ('a' * 40, 'b' * 40))
        self.assertNotIn('never-run', json.dumps(raw))
        self.assertEqual(result([dict(name='README.md', type='blob')])['status'], 'docs')
        self.assertEqual(result([dict(name='code', type='tree')])['status'], 'indeterminate')
        self.assertEqual(result(None)['status'], 'nonempty')

    def test_supports_full_git_names_and_rejects_mixed_object_formats(self):
        self.assertEqual(self.receipt(head='a' * 64, tree='1' * 64)[2], 'source')
        for head, tree in [('1' * 40, 'a' * 64), ('0' * 64, 'a' * 64), ('a' * 42, 'b' * 42)]:
            with self.assertRaises(ValueError):
                self.receipt(head=head, tree=tree)
        target = dict(oid='a' * 64, tree=dict(oid='b' * 64, entries=[dict(name='code.py', type='blob')]))
        repo = dict(self.response, isEmpty=False, defaultBranchRef={'target': target})
        row = verifier.tree_observation(self.slug, self.signature, self.stamp, repo)
        self.assertEqual((row['head'], row['tree']), ('a' * 64, 'b' * 64))
        target['tree']['oid'] = 'a' * 40
        self.assertIsNone(verifier.tree_observation(self.slug, self.signature, self.stamp, repo))

    def test_tree_missing_protocol_error_never_means_empty(self):
        for fields in [dict(isEmpty=False), dict(isEmpty=None), dict(defaultBranchRef={})]:
            self.assertIsNone(
                verifier.tree_observation(
                    self.slug, self.signature, self.stamp, dict(self.response, **fields)
                )
            )
        self.assertEqual(
            verifier.tree_observation(self.slug, self.signature, self.stamp, self.response)['status'],
            'no-commits',
        )
        restricted = verifier.tree_observation(
            self.slug, self.signature, self.stamp, dict(self.response, isPrivate=True)
        )
        self.assertEqual(restricted['cause'], 'restricted')
        self.assertEqual(restricted['status'], 'unavailable')

    def test_root_not_found_versus_nested_tree_errors(self):
        for path, expected in [(['r0'], 1), (['r0', 'defaultBranchRef'], 0)]:
            reply = dict(
                data={'rateLimit': {'limit': 5000, 'remaining': 3700}, 'r0': None},
                errors=[{'type': 'NOT_FOUND', 'path': path}],
            )
            with patch.object(
                verifier.subprocess, 'run', return_value=SimpleNamespace(stdout=json.dumps(reply))
            ) as req:
                rows, stop = verifier.scan_batch([self.slug], self.jobs, True)
            self.assertFalse(stop)
            self.assertEqual(len(rows), expected)
            if expected:
                self.assertEqual(rows[0]['cause'], 'not-found')
            query = json.loads(req.call_args.kwargs['input'])['query']
            self.assertIn('tree{oid entries{name type}}', query)
            self.assertIn('target{oid', query)
            self.assertNotIn('blob', query)

    def test_scan_resumes_only_validated_receipts_and_restores_interrupted_tail(self):
        with tempfile.TemporaryDirectory() as work:
            result = Path(work) / 'checks.jsonl'
            args = SimpleNamespace(
                output=result, jobs=Path(work) / 'jobs.json', scope='all', max_requests=1, batch=4, workers=1
            )
            with patch.object(verifier, 'scan_batch', return_value=([self.record], False)) as mock:
                verifier.scan(args, self.prior, self.catalog)
                with result.open('ab') as handle:
                    handle.write(b'{"name":"interrupted')
                verifier.scan(args, self.prior, self.catalog)
            self.assertEqual(mock.call_count, 1)
            self.assertEqual(list(verifier.observations(result)), [self.record])
            with result.open('a') as handle:
                handle.write(json.dumps(self.record) + '\n')
            with self.assertRaises(ValueError):
                verifier.scan(args, self.prior, self.catalog)
            result.write_text('unrelated content')
            with self.assertRaises(ValueError):
                verifier.scan(args, self.prior, self.catalog)
            self.assertEqual(result.read_text(), 'unrelated content')


if __name__ == '__main__':
    unittest.main()
