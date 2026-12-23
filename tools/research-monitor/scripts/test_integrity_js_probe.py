"""Only synthetic examples are used. The worker never evaluates a submitted module."""

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

if __package__:
    from . import integrity_js_probe as js
else:
    import integrity_js_probe as js


class JavaScriptProbeTests(unittest.TestCase):
    def test_manifest_deduplicates_forks_and_ignores_non_source_files(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            body = b'function scale(x) {return 2*x}'
            ident = js.src.git_hash(body, 'a' * 40)
            blob = root / ident
            blob.write_bytes(body)
            paths = [
                'vendor/model.js',
                'node_modules/tools/model.js',
                'script-min.js',
                'library.min.js',
                '_next/static/load.js',
                'tests/mocked.js',
                'secrets.js',
                'file.txt',
                'image/scaling.js',
            ]
            plan = root / 'plan.jsonl'
            plan.write_text(
                json.dumps(dict(name='a/b', files=[[p, ident, -1, 'source'] for p in paths]))
                + '\n'
                + json.dumps(dict(name='c/d', inspected=[dict(path='util.js', oid=ident)]))
            )
            targets, objects = js.manifest([plan], root)
            self.assertEqual(targets, {'a/b': {ident: 'image/scaling.js'}, 'c/d': {ident: 'util.js'}})
            self.assertEqual(objects, {ident: blob})
            blob.write_bytes(b'tampered')
            with patch.object(js, 'probe') as worker, self.assertRaises(ValueError):
                js.checks(objects, [])
            worker.assert_not_called()

    def test_result_separates_syntax_from_a_finite_call(self):
        note = dict(parsed=0, tried=0, bytes=31, sha256='b' * 64)
        args = ('u/r', {'a': 'file.js'}, {'a': note})
        self.assertEqual(js.receipt(*args)['status'], 'not-run')
        note.update(parsed=1)
        self.assertEqual(js.receipt(*args)['status'], 'syntax-only')
        note.update(tried=1, fn='scale', args=[3], line=1)
        self.assertEqual(js.receipt(*args)['status'], 'attempted')
        note.update(result=0)
        receipt = js.receipt(*args)
        self.assertEqual(receipt['status'], 'executed')
        self.assertIn('scale(3) returned 0', receipt['detail'])

    def test_platform_without_sandbox_has_no_fallback(self):
        with patch.object(js.sys, 'platform', 'linux'), self.assertRaises(RuntimeError):
            js.worker()

    @unittest.skipUnless(
        sys.platform == 'darwin' and os.environ.get('FOLIO_TEST_JAVASCRIPT_SANDBOX') == '1',
        'Requires explicit macOS worker testing with sandbox-exec',
    )
    def test_isolated_worker_allows_only_local_arithmetic(self):
        results = js.probe(
            js.worker(),
            [
                'throw Error("do not run"); export function norm(x,y){return Math.sqrt(x*x+y*y)}',
                'const f = x=>x/2',
                'function host(x){return process.exit(x+1)}',
                'function loop(x){while(true){} return x+1}',
                'function callback(x){return x(3)+1}',
                'function property(x){return Math["abs"](x+1)}',
                'function random(x){return x* Math.random()}',
                'const missing = !',
                'const view = <div />',
            ],
        )
        self.assertEqual(results[0]['result'], 5)
        self.assertEqual(results[1]['result'], 1.5)
        self.assertTrue(all(r['tried'] == 0 for r in results[2:]))
        self.assertEqual(results[7]['parsed'], 0)
        self.assertEqual(results[8]['parsed'], 1)
