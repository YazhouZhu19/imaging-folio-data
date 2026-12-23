"""No submitted code is executed in these tests."""

from io import BytesIO
import json
import unittest
from zipfile import ZipFile

if __package__:
    from . import integrity_implementation as check
else:
    import integrity_implementation as check

logic = b"""
def run(x):
    y = normalize(x)
    y = resize(y)
    p = predict(y)
    for i in range(len(p)):
        if p[i]>0:
            save(p[i])
    return p
"""


class Reader:
    def __init__(self, files):
        self.files = files
        self.calls = []

    def fetch(self, slug, head, path, ident, size):
        self.calls.append(path)
        return self.files[path], None


def observation(files):
    return dict(
        name="a/b",
        head="a" * 40,
        tree="b" * 40,
        trees=3,
        source=1,
        blobs=len(files),
        complete=True,
        files=[[p, check.git_hash(b, "c" * 40)] for p, b in files.items()],
        sizes=[len(b) for b in files.values()],
    )


class ContentTest(unittest.TestCase):
    def test_python(self):
        self.assertEqual(check.inspect_blob("x.py", logic)[0], "logic")
        self.assertEqual(check.inspect_blob("x.py.txt", logic)[0], "logic")
        for text in (
            b"print(123)",
            b"def run():\n    raise NotImplementedError",
            b"from numpy import *",
            b"# abc()\n",
        ):
            self.assertEqual(check.inspect_blob("x.py", text)[0], "stub")
        self.assertEqual(
            check.inspect_blob("x.py", b"version https://git-lfs.github.com/spec/v1")[0], "unreadable"
        )
        self.assertEqual(check.inspect_blob("x.py", b"def ()")[0], "unreadable")

    def test_cell_types(self):
        cells = [
            dict(cell_type='markdown', source=[logic.decode()]),
            dict(cell_type='code', source=['pass'], outputs=[logic.decode()]),
        ]
        notebook = lambda: json.dumps(dict(cells=cells, nbformat=4)).encode()
        self.assertEqual(check.inspect_blob("demo.ipynb", notebook())[0], "stub")
        cells[0]['cell_type'] = 'code'
        self.assertEqual(check.inspect_blob("demo.ipynb", notebook())[0], "logic")
        self.assertEqual(check.inspect_blob("notebook", notebook())[0], "logic")

    def test_nested_first(self):
        files = {
            "tests/model.py": logic,
            "src/train/net/main.py": logic,
            "README.md": b"coming soon",
            "vendor/logic.py": logic,
        }
        reader = Reader(files)
        result = check.inspect_tree(observation(files), reader)
        self.assertEqual(reader.calls, ["src/train/net/main.py"])
        self.assertTrue(result["found"])
        self.assertIn("Python AST", result["inspected"][0]["info"])

    def test_generated_and_build_files_are_not_witnesses(self):
        for path in (
            'src/Viewer.Designer.cs',
            'site-packages/abc.py',
            'x/lib/python3.11/tool.py',
            'tests/app.py',
            'src/js/bootstrap.bundle.js',
            'installer/install.sh',
            'setting up CUDA environment for python programming',
            'cmake/CMakeLists.txt',
            'build.gradle.kts',
            'vendor/x.py',
            'x/ExampleTests.cs',
            'generated/src/x.py',
        ):
            self.assertIn(check.role(path), ('support', 'dependency'))
            files = {path: logic}
            self.assertFalse(check.inspect_tree(observation(files), Reader(files))['found'])
        self.assertEqual(
            check.candidates(observation({'secrets.py': b'', '.env.local': b'', 'credentials.json': b''})), []
        )

    def test_archive_and_url_boundary(self):
        body = BytesIO()
        with ZipFile(body, 'w') as archive:
            archive.writestr('vendor/ignored.py', logic)
            archive.writestr('src/predictor.py', logic)
        self.assertEqual(check.inspect_zip(body.getvalue())[0], 'logic')
        self.assertEqual(check.inspect_zip(b'invalid')[0], 'unreadable')
        self.assertEqual(check.Reader().fetch('a/b', 'a' * 40, '../bad', 'b' * 40, -1)[1], 'unsafe-path')
        self.assertEqual(
            check.Reader().fetch('a/b', 'a' * 40, 'file', 'b' * 40, check.MAX_RAW + 1)[1], 'oversize'
        )
        with self.assertRaises(ValueError):
            check.Reader().fetch('a/b?url=x', 'a' * 40, 'src', 'b' * 40, -1)
