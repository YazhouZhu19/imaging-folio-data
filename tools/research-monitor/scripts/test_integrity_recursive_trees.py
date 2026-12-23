"""Offline Git packets and path-coverage regression tests. No network or checkout."""

from datetime import datetime, timezone
import hashlib
import unittest
from unittest.mock import MagicMock, patch
import urllib.error
import zlib

if __package__:
    from . import integrity_recursive_trees as trees
else:
    import integrity_recursive_trees as trees


def object_header(kind, value):
    size = len(value)
    first = (kind << 4) | (size & 15)
    size >>= 4
    result = bytearray()
    while size:
        result.append(first | 128)
        first = size & 127
        size >>= 7
    result.append(first)
    return bytes(result)


def framed_pack(objects, compute=hashlib.sha1):
    data = b'PACK\x00\x00\x00\x02' + len(objects).to_bytes(4, 'big')
    for kind, value in objects:
        data += object_header(kind, value) + zlib.compress(value)
    data += compute(data).digest()
    side = b'\1' + data
    return trees.packet('packfile') + b'%04x' % (len(side) + 4) + side + b'0000'


def fixture(compute=hashlib.sha1, missing=False):
    def key(kind, value):
        return compute(kind + b' %d\0' % len(value) + value).digest()

    leaf = key(b'blob', b'print(1)\n')
    nested = b'100755 train.py\0' + leaf
    root = b'40000 scripts\0' + key(b'tree', nested)
    tree = key(b'tree', root).hex()
    commit = ('tree ' + tree + '\n\nTest tree').encode()
    head = key(b'commit', commit).hex()
    row = dict(
        name='team/repo', canonical='team/repo', head=head, tree=tree, sig='a' * 16, status='indeterminate'
    )
    objects = [(1, commit), (2, root)]
    if not missing:
        objects.append((2, nested))
    return row, framed_pack(objects, compute), leaf.hex()


def entry(name, key='b' * 40, mode=0o100644, size=None):
    return dict(name=name, oid=key, mode=mode, type=trees.MODES[mode], size=size)


class RecursiveProofs(unittest.TestCase):
    def check(self, row, wire, status='ok'):
        with patch.object(trees, 'fetch_filtered', return_value=(wire, status)):
            return trees.inspect_tree(row)

    def test_real_hashes_bind_nested_paths_in_both_object_formats(self):
        for algorithm in (hashlib.sha1, hashlib.sha256):
            row, wire, oid = fixture(algorithm)
            result = self.check(row, wire)
            self.assertTrue(result['complete'])
            self.assertTrue(result['treeComplete'])
            self.assertEqual(result['files'], [['scripts/train.py', oid]])
            self.assertEqual(result['sizes'], [-1])
            self.assertEqual(result['trees'], 2)
            self.assertEqual(result['source'], 1)
            self.assertEqual(result['sig'], row['sig'])

    def test_mismatches_partial_transfer_and_missing_children_stay_incomplete(self):
        row, wire, _ = fixture()
        for different, data in [
            (dict(row, head='a' * 40), wire),
            (dict(row, tree='d' * 40), wire),
            (row, wire[:-1]),
            (row, b''),
            (row, wire[:-6] + b'xx0000'),
            (row, framed_pack([(3, b'not a tree')])),
            (row, fixture(missing=True)[1]),
        ]:
            result = self.check(different, data)
            self.assertFalse(result['complete'])
            self.assertFalse(result['treeComplete'])
            self.assertGreater(result['missing'], 0)
        self.assertEqual(self.check(row, fixture(missing=True)[1])['reason'], 'missing-tree')

    def test_empty_tree_requires_exact_octets(self):
        empty = hashlib.sha1(b'tree 0\0').hexdigest()
        trees.validate_tree(empty, [])
        for entries in [[entry('a')], [entry('..')], [entry('invalid/path')], [entry('x'), entry('x')], None]:
            with self.assertRaises(ValueError):
                trees.validate_tree(empty, entries)

    def test_git_delta_bounds(self):
        # Copy three bytes at offset one, then insert two bytes.
        self.assertEqual(trees.apply_delta(b'abcd', b'\4\5\x91\1\3\2xy'), b'bcdxy')
        for delta in (b'\3\4', b'\4\3\x91\2\3', b'\4\3\0', b'\4\2\3abc'):
            with self.assertRaises(ValueError):
                trees.apply_delta(b'abcd', delta)

    def test_source_candidates_and_non_source_safety_flags(self):
        row, _, _ = fixture()
        names = [
            'scores.sql',
            'test.rmd',
            'class.VBA',
            'Dockerfile',
            'solve.m',
            'app.cs',
            'analysis.R',
            'notebook.ipynb',
            'run.sh',
            'index.html',
            'code.jl',
            'train.cu',
            'setup.py',
        ]
        entries = [entry(s) for s in names] + [
            entry('README.md', size=37),
            entry('.gitattributes'),
            entry('archive.zip', size=12345),
            entry('model.pt', size=132),
            entry('unknown.xyz'),
            entry('src', mode=0o160000),
            entry('data.nii.gz'),
            entry('alias.py', mode=0o120000),
        ]
        result, _ = trees.inventory(row, {row['tree']: entries})
        self.assertTrue(result['complete'])
        self.assertEqual(result['source'], len(names))
        for key in (
            'submodules',
            'symlinks',
            'media',
            'unknown',
            'binaries',
            'packages',
            'documents',
            'config',
        ):
            self.assertEqual(result[key], 1, key)
        self.assertEqual(result['archives'], [['archive.zip', 'b' * 40, 12345]])
        self.assertEqual(result['lfsCandidates'], 2)
        self.assertEqual(result['blobs'], result['omitted'] + len(result['files']))
        self.assertEqual(len(result['sizes']), len(result['files']))
        self.assertNotIn('alias.py', [path for path, oid in result['files']])

    def test_vendor_files_cannot_displace_first_party_files(self):
        row, _, _ = fixture()
        additional = 'c' * 40
        root = [entry('my_project', additional, 0o40000), entry('README.md')]
        root.extend(
            entry(directory, 'a' * 40, 0o40000)
            for directory in [
                'node_modules',
                '.venv',
                'vendor',
                'build',
                'third_party',
                'dist',
                'site-packages',
                'packages',
            ]
        )
        cache = {row['tree']: root, 'a' * 40: [entry('a.js')], additional: [entry('long_script_name.py')]}
        result, _ = trees.inventory(row, cache)
        self.assertTrue(result['complete'])
        self.assertTrue(result['treeComplete'])
        self.assertEqual(result['reason'], '')
        self.assertEqual(result['vendorSource'], 8)
        self.assertEqual(result['dropped'], 0)
        self.assertEqual(len(result['files']), 10)
        self.assertEqual(
            [path for path, oid in result['files'][:2]], ['my_project/long_script_name.py', 'README.md']
        )
        for limits in [dict(path_budget=100), dict(max_depth=0)]:
            result, _ = trees.inventory(row, cache, **limits)
            self.assertFalse(result['treeComplete'])
            self.assertFalse(result['complete'])

    def test_large_tree_retains_all_source_and_archive_paths(self):
        row, _, _ = fixture()
        entries = [entry(f'file{i:05d}.py') for i in range(5000)]
        entries.extend(entry(f'archive{i}.zip') for i in range(80))
        result, _ = trees.inventory(row, {row['tree']: entries})
        self.assertEqual(result['totalCandidates'], 5000)
        self.assertEqual(result['files'][-1][0], 'file04999.py')
        self.assertEqual(result['dropped'], 0)
        self.assertEqual(len(result['archives']), 80)
        self.assertTrue(result['complete'])
        self.assertNotEqual(result['candidateDigest'], trees.candidate_digest(result['files'][:-1]))

    def test_request_is_public_pinned_depth_one_and_excludes_blobs(self):
        for algorithm in (hashlib.sha1, hashlib.sha256):
            row, wire, _ = fixture(algorithm)
            response = MagicMock(status=200)
            response.getheader.return_value = 'application/x-git-upload-pack-result'
            response.read.return_value = wire
            with patch.object(trees.urllib.request, 'build_opener') as builder:
                client = builder.return_value
                client.open.return_value.__enter__.return_value = response
                result = trees.inspect_tree(row)
                self.assertTrue(result['complete'])
                req = client.open.call_args.args[0]
                self.assertEqual(req.full_url, 'https://github.com/team/repo.git/git-upload-pack')
                self.assertIn(b'filter blob:none', req.data)
                self.assertIn(b'deepen 1', req.data)
                self.assertIn(row['head'].encode(), req.data)
                self.assertEqual(b'object-format=sha256' in req.data, algorithm == hashlib.sha256)
                self.assertNotIn('Authorization', req.headers)
                self.assertEqual(req.get_header('Git-protocol'), 'version=2')
                self.assertIsNone(builder.call_args.args[0]().redirect_request())
                response.read.assert_called_once_with(trees.MAX_RESPONSE + 1)

    def test_invalid_observations_do_not_open_connections(self):
        row, _, _ = fixture()
        with patch.object(trees, 'fetch_filtered') as read:
            for change in [
                dict(canonical='evil/a/../b'),
                dict(name='evil/x?param=1'),
                dict(tree='0' * 40),
                dict(head='a' * 64),
                dict(name=None),
                dict(canonical='https://example.com/repo'),
            ]:
                with self.assertRaises(ValueError):
                    trees.inspect_tree(dict(row, **change))
            read.assert_not_called()

    def test_retry_after_supports_dates_and_delays(self):
        now = datetime(2026, 1, 5, 8, 0, tzinfo=timezone.utc)
        self.assertEqual(trees.retry_seconds('Mon, 05 Jan 2026 08:12:12 GMT', now), 732)
        self.assertEqual(trees.retry_seconds('182', now), 182)
        self.assertGreater(trees.retry_seconds('0', now), 0)
        self.assertGreater(trees.retry_seconds('invalid', now), 0)

    def test_pack_and_expansion_limits_keep_missing_status(self):
        row, wire, _ = fixture()
        for cap in ('MAX_PACK_OBJECTS', 'MAX_TREE_BYTES', 'MAX_EXPANDED_BYTES'):
            with patch.object(trees, cap, 1):
                obs = self.check(row, wire)
                self.assertFalse(obs['complete'])
                self.assertFalse(obs['treeComplete'])
                self.assertEqual(obs['reason'], 'unverified-pack')

    def test_rate_limited_and_unavailable_have_distinct_incomplete_results(self):
        row, _, _ = fixture()
        with patch.object(trees.urllib.request, 'build_opener') as builder:
            for code, headers, expected in [
                (429, {'Retry-After': '120'}, 'pause-120'),
                (403, {}, 'pause-240'),
                (404, {}, 'http-404'),
                (502, {}, 'http-502'),
            ]:
                builder.return_value.open.side_effect = urllib.error.HTTPError(
                    'url', code, 'error', headers, None
                )
                result = trees.inspect_tree(row)
                self.assertFalse(result['complete'])
                self.assertEqual(result['reason'], expected)
                self.assertEqual('retryAfter' in result, code in (429, 403))


if __name__ == '__main__':
    unittest.main()
