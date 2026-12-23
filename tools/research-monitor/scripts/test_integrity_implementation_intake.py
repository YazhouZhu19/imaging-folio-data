import hashlib
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

if __package__:
    from . import integrity_implementation_intake as intake
else:
    import integrity_implementation_intake as intake


def response(data):
    return subprocess.CompletedProcess([], 0, json.dumps(data).encode(), b'')


def object_hash(raw):
    return hashlib.sha1(b'tree %d\0' % len(raw) + raw).hexdigest()


class IntakeTest(unittest.TestCase):
    def test_recursive_recovery_rejects_partial_lists(self):
        blob = '1' * 40
        sub = object_hash(b'100644 app.py\0' + bytes.fromhex(blob))
        root = object_hash(b'40000 nested\0' + bytes.fromhex(sub))
        record = dict(name='u/r', canonical='u/r', tree=root, head='2' * 40, sig='0' * 16)
        data = dict(
            sha=root,
            truncated=False,
            tree=[
                dict(path='nested', type='tree', mode='040000', sha=sub),
                dict(path='nested/app.py', type='blob', mode='100644', sha=blob, size=42),
            ],
        )
        with patch.object(intake.subprocess, 'run', return_value=response(data)):
            v = intake.api_inventory(record)
            self.assertEqual(v['files'], [['nested/app.py', blob]])
            self.assertTrue(v['complete'])
        for d in [dict(data, truncated=True), dict(data, tree=data['tree'][:1]), dict(data, sha='4' * 40)]:
            with patch.object(intake.subprocess, 'run', return_value=response(d)), self.assertRaises(
                ValueError
            ):
                intake.api_inventory(record)

    def test_public_links_and_missing_links(self):
        row = dict(id='p', title='Review', abstract='See https://github.com/X/Repo.git')
        self.assertEqual(intake.paper_repositories(row, {}), ['x/repo'])
        row['abstract'] = 'No public link'
        self.assertEqual(intake.paper_repositories(row, {}), [])
        self.assertEqual(
            intake.paper_repositories(row, {'inferred': {'p': {'repository': 'example/code'}}}),
            ['example/code'],
        )

    def test_not_found_differs_from_quota(self):
        result = dict(
            data=dict(rateLimit={'remaining': 11}, r0=None), errors=[dict(path=['r0'], type='NOT_FOUND')]
        )
        with patch.object(intake.subprocess, 'run', return_value=response(result)):
            record = intake.lookup(['x/repo'])['x/repo']
            self.assertFalse(record['public'])
            row = intake.inspect(dict(record, sig='0' * 16), None)[1][2]
            self.assertEqual(row['state'], 'unavailable')
        result['errors'][0]['type'] = 'RATE_LIMITED'
        with patch.object(intake.subprocess, 'run', return_value=response(result)), self.assertRaises(
            ValueError
        ):
            intake.lookup(['x/repo'])

    def test_pause_does_not_fall_through(self):
        with patch.object(intake.git, 'inspect_tree', return_value={'retryAfter': 60}), self.assertRaises(
            RuntimeError
        ):
            intake.inspect(dict(name='u/repo', public=True), None)

    def test_only_negative_projects_need_a_fresh_identity_match(self):
        batch = [
            dict(name='u/negative', nodeId='1'),
            dict(name='u/positive', nodeId='2'),
            dict(name='u/linked', nodeId='3'),
        ]
        incoming = {r['name']: {} for r in batch[:2]}
        tree = dict(complete=True)
        results = [
            (record['name'], (tree, dict(found=record['name'] == 'u/positive'), None)) for record in batch
        ]
        with patch.object(intake, 'inspect', side_effect=lambda r, _: results[batch.index(r)]), patch.object(
            intake, 'lookup', return_value={'u/negative': dict(nodeId='changed')}
        ) as lookup, patch.object(intake.rules, 'result_for', return_value=dict(state='partial')) as result:
            output = intake.review_batch(batch, incoming, None, 2)
        self.assertEqual(set(output), {r['name'] for r in batch})
        lookup.assert_called_once_with(['u/negative'])
        self.assertTrue(all(call.args[-1] is None for call in result.call_args_list))

    def test_incomplete_batch_never_overwrites_receipt(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp)
            base = data / 'integrity'
            base.mkdir()
            for name in ('papers', 'research-signals'):
                (data / (name + '.json')).write_text('{"shards":[],"totalStored":0,"totalRecords":0}')
            (base / 'codechecks.json').write_text(
                json.dumps(dict(sourceHashes=intake.rules.input_hashes(data)))
            )
            p = base / 'implementation-live.json'
            p.write_text('{"papers":{},"projects":{}}')
            before = p.read_bytes()
            with self.assertRaises(ValueError):
                intake.run(data, {'github:x/y'}, 1)
            self.assertEqual(before, p.read_bytes())
            intake.run(data, set(), 1)
            self.assertEqual(json.loads(p.read_bytes())['checked'], [])
