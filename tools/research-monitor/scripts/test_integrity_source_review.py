import unittest

if __package__:
    from . import integrity_source_review as rules
    from .test_integrity_implementation import Reader, logic, observation
else:
    import integrity_source_review as rules
    from test_integrity_implementation import Reader, logic, observation


class AdmissionTest(unittest.TestCase):
    def setUp(self):
        files = {"README.md": b"Segmentation project", "src/seg/model.py": b"pass"}
        now = rules.analyzer.utc()
        self.tree = dict(observation(files), canonical='a/b', sig='a' * 16, stamp=now, media=0)
        self.content = rules.analyzer.inspect_tree(self.tree, Reader(files))
        self.project = dict(title='MRI segmentation software', publishedAt=now)
        self.release = dict(
            name='a/b',
            canonical='a/b',
            head=self.tree['head'],
            tree=self.tree['tree'],
            createdAt=now,
            stamp=now,
            nodeId="node",
            public=True,
            branches=1,
            tags=0,
            releases=0,
            isEmpty=False,
        )

    def result(self):
        return rules.result_for(self.tree, self.content, self.project, self.release)

    def test_corroboration(self):
        r = self.result()
        self.assertEqual(r['state'], 'no-implementation')
        self.assertTrue(r['proof']['exhaustive'])
        for k, v in dict(
            branches=2,
            releases=1,
            tags=1,
            public=False,
            nodeId=None,
            head='2' * 40,
            createdAt='2025-01-01T00:00:00Z',
            stamp='2024-01-01T00:00:00Z',
        ).items():
            prior = self.release[k]
            self.release[k] = v
            self.assertNotEqual(self.result()['state'], 'no-implementation', k)
            self.release[k] = prior
        self.project['title'] = 'Literature review of MRI segmentation software'
        self.assertNotEqual(self.result()['state'], 'no-implementation')

    def test_setup_logic_neither_verifies_nor_automatically_excludes(self):
        files = {'install.py': logic, 'README.md': b'Medical model package'}
        now = rules.analyzer.utc()
        self.tree = dict(observation(files), canonical='a/b', sig='a' * 16, stamp=now, media=0)
        self.content = rules.analyzer.inspect_tree(self.tree, Reader(files))
        r = self.result()
        self.assertEqual(r['state'], 'materials')
        self.assertEqual(r['meaningful'], 0)
        self.assertNotIn('proof', r)

    def test_unsafe_or_incomplete(self):
        for key in rules.BLOCKERS:
            self.tree[key] = 1
            self.assertNotEqual(self.result()['state'], 'no-implementation', key)
            self.tree[key] = 0
        self.tree['complete'] = False
        self.assertEqual(self.result()['state'], 'partial')
        self.tree['complete'] = True
        self.content['inspected'].pop()
        self.assertNotEqual(self.result()['state'], 'no-implementation')
        self.content['inspected'][0]['oid'] = 'd' * 40
        with self.assertRaises(ValueError):
            self.result()

    def test_alternate_branch(self):
        body = logic
        sha = rules.hashlib.sha256(body).hexdigest()
        manual = dict(
            self.release,
            state='implementation',
            checked=self.release['stamp'],
            exampleHead='9' * 40,
            examplePath='src/main.py',
            exampleBlob=rules.analyzer.git_hash(body, 'd' * 40),
            exampleBytes=len(body),
            exampleSha256=sha,
            detail='Source on the other branch contains a prediction loop.',
        )
        r = rules.result_for(self.tree, self.content, self.project, self.release, case=manual)
        self.assertEqual(r['state'], 'implementation')
        self.assertEqual(r['exampleHead'], '9' * 40)
        manual['exampleHead'] = self.tree['head']
        with self.assertRaises(ValueError):
            rules.result_for(self.tree, self.content, self.project, self.release, case=manual)

    def test_unavailable(self):
        old = dict(self.tree, head=None, tree=None)
        result = rules.inaccessible(
            old,
            dict(name=old['name'], stamp=old['stamp'], queryAt=old['stamp'], http=404, graphQL='NOT_FOUND'),
        )
        self.assertEqual(result['read'], 0)
        self.assertEqual(result['state'], 'unavailable')
        self.assertNotIn('proof', result)

    def test_review_context_is_bound_to_readable_source(self):
        self.release['branches'] = 2
        result = self.result()
        path, oid, sha, size, _ = result['objects'][0]
        linked = dict(
            name=self.tree['name'],
            head=self.tree['head'],
            concern=True,
            finding="An example response is not evidence of a measured outcome.",
            verifiedObjects=[
                dict(
                    path=path,
                    oid=oid,
                    sha256=sha,
                    bytes=size,
                    links=['https://github.com/a/b/blob/' + self.tree['head'] + '/' + path + '#L1'],
                )
            ],
        )
        rules.add_context(self.tree, result, linked)
        self.assertTrue(result['concern'])
        self.assertNotIn('proof', result)
        self.assertEqual(result['read'], 2)
        linked['head'] = '5' * 40
        with self.assertRaises(ValueError):
            rules.add_context(self.tree, result, linked)
