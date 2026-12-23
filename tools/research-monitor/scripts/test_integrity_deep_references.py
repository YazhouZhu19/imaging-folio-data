import unittest
if __package__:
    from .deep_reference_checks import reconcile
else:
    from deep_reference_checks import reconcile


class DeepReferences(unittest.TestCase):
    def test_both_identifiers_describe_one_entry_and_differences_are_visible(self):
        class Cache:
            @staticmethod
            def get(kind, key):
                if key == '1':
                    return {'title': 'Cardiac segmentation', 'doi': '10.1001/one'}
                if key == '10.1001/two':
                    return {'title': 'Sleep patterns', 'doi': key}
        result = reconcile([
            dict(index=1, title='Cardiac segmentation', pmid='1', doi='10.1001/two'),
            dict(index=2, title='No identifiers'),
            dict(index=3, title='Other work', doi='10.1001/unavailable'),
        ], Cache(), {'No identifiers': [{'title': 'No identifiers'}]})
        self.assertEqual(result['referenceCount'], 3)
        self.assertEqual(result['resolved'], 1)
        self.assertEqual(result['candidates'], 1)
        self.assertEqual(result['matched'], 0)
        self.assertEqual([r['index'] for r in result['differences']], [1])

    def test_missing_references_are_never_treated_as_matches(self):
        self.assertEqual(reconcile([], None)['resolved'], 0)
