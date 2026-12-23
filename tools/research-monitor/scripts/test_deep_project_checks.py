import tempfile
import unittest
from pathlib import Path

if __package__:
    from .deep_project_checks import overlap, metrics
else:
    from deep_project_checks import overlap, metrics


class ProjectChecks(unittest.TestCase):
    def test_overlap_from_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            for key, content in [('Train/a/one.jpg', b'A'), ('Test/a/alt.jpg', b'A'),
                                 ('Test/b/copy.png', b'A'), ('Test/a/control.jpg', b'B')]:
                path = folder / key
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            self.assertEqual(overlap(folder), dict(test=3, shared=2, same_class=1, classes=2))

    def test_specificity_is_not_precision(self):
        result = metrics([[9, 0, 1], [0, 10, 0], [0, 0, 10]])
        self.assertAlmostEqual(result['specificity'], 1 - 1 / 60)
        self.assertAlmostEqual(result['precision'], (2 + 10 / 11) / 3)
        with self.assertRaises(ValueError):
            metrics([[9, 1], [5]])
