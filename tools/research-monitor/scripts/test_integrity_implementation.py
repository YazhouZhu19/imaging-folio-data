"""No submitted code is executed in these tests."""

from io import BytesIO
import json
import unittest
from unittest.mock import patch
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
    def test_java_package_is_not_an_example_directory(self):
        self.assertEqual(check.role("app/src/main/java/com/example/dicom/DicomUtils.java"),"source")
        self.assertEqual(check.role("src/main/java/org/example/viewer/MainActivity.kt"),"source")
        self.assertEqual(check.role("examples/org/example/Example.java"),"support")
        self.assertEqual(check.role("test/com/example/Fixture.kt"),"support")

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

    def test_no_source_read_limit_or_failure_count_cutoff(self):
        files = {f'src/model{i:03}.py': f'# candidate {i}'.encode() for i in range(64)}
        files['src/z.py'] = logic
        reader = Reader(files)
        with patch.object(check, 'rank', side_effect=lambda item: item[0]):
            result = check.inspect_tree(observation(files), reader)
            self.assertEqual(len(reader.calls), 65)
            self.assertTrue(result['found'])
            with patch.object(reader, 'fetch', side_effect=[(None, 'oversize')] * 64 + [(logic, None)]):
                result = check.inspect_tree(observation(files), reader)
                self.assertTrue(result['found'])
                self.assertEqual(len(result['inspected']), 65)

    def test_identical_source_reuses_verified_analysis_without_losing_paths(self):
        files = {f'src/{i}.py': b'# placeholder' for i in range(90)}
        files['src/a.js'] = b'# placeholder'
        reader = Reader(files)
        result = check.inspect_tree(observation(files), reader)
        self.assertFalse(result['found'])
        self.assertEqual(len(reader.calls), 2)
        self.assertEqual({x['path'] for x in result['inspected']}, set(files))

    def test_extensionless_programs_do_not_trigger_download_of_scan_data_or_packages(self):
        files = {
            'volumes/IM_00001': b'',
            'volumes/002': b'',
            'volumes/DICOMDIR': b'',
            'volumes/Z0023': b'',
            'node_modules/dependency/app.js': logic,
        }
        row = observation(files)
        row.update(sizes=[-1] * len(files), executables=list(files))
        self.assertEqual(check.candidates(row), [])
        row = observation(dict(files, **{'steps/tool': logic, 'src/run': logic}))
        row.update(sizes=[-1] * len(row['files']), executables=['steps/tool'])
        self.assertEqual({x[0] for x in check.candidates(row)}, {'src/run', 'steps/tool'})

    def test_archive_uses_expansion_budget_instead_of_member_count(self):
        body = BytesIO()
        with ZipFile(body, 'w') as archive:
            for i in range(50):
                archive.writestr(f'src/stub{i}.py', b'pass')
            archive.writestr('src/last.py', logic)
        self.assertEqual(check.inspect_zip(body.getvalue())[0], 'logic')
        with patch.object(check, 'MAX_INFLATED_SOURCE', 10):
            self.assertEqual(check.inspect_zip(body.getvalue())[0], 'unreadable')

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
