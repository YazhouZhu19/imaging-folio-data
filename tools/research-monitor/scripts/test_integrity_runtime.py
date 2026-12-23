"""Boundaries of the optional offline Python verification worker."""

from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import unittest
from unittest.mock import patch

if __package__:
    from . import integrity_runtime as runtime
else:
    import integrity_runtime as runtime


class RuntimeTests(unittest.TestCase):
    def test_filter(self):
        code = """
def dice(p, q):
    return 2*np.sum(p*q)/(np.sum(p)+np.sum(q))
"""
        valid, candidates = runtime.functions("score.py", code)
        self.assertTrue(valid)
        self.assertEqual(len(candidates), 1)
        for effect in (
            "open(x)",
            "x.__class__",
            "x.tofile(x)",
            "np.load(x)",
            "eval(x)",
            "x[0].__getattribute__(x)",
            "np.random.rand()",
            "x**x",
            "x.read()",
            "np.save(x,x)",
        ):
            self.assertFalse(runtime.functions("tool.py", "def a(x): return " + effect)[1])
        self.assertFalse(runtime.functions("tool.py", "@decorator\ndef foo(x): return x+x")[1])
        self.assertFalse(runtime.functions("tool.py", 'def foo(x, y=open("x")): return x+y')[1])

    def test_worker_receives_only_verified_sources(self):
        with TemporaryDirectory() as d, patch.object(runtime.subprocess, "run") as call:
            cache = Path(d)
            raw = b"def mse(p, q): return np.mean((p-q)**2)"
            oid = hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()
            (cache / oid).write_bytes(b"changed")
            with self.assertRaises(ValueError):
                runtime.probe("a/b", [("m.py", oid)], cache)
            call.assert_not_called()
            (cache / oid).write_bytes(raw)
            call.return_value.returncode = 0
            call.return_value.stdout = b'{"status":"syntax-only"}'
            runtime.probe("a/b", [("m.py", oid)], cache)
            args, kwargs = call.call_args
            self.assertEqual(args[0][0], "/usr/bin/sandbox-exec")
            self.assertNotIn("GH_TOKEN", kwargs["env"])
            self.assertNotIn(raw.decode(), args[0][-1])
            self.assertIn(raw, kwargs["input"])

    def test_lfs_mismatch_blocked(self):
        with TemporaryDirectory() as d, patch.object(runtime.subprocess, "run") as call:
            cache = Path(d)
            digest = "a" * 64
            data = (
                "version https://git-lfs.github.com/spec/v1\noid sha256:" + digest + "\nsize 5\n"
            ).encode()
            oid = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
            (cache / oid).write_bytes(data)
            (cache / digest).write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                runtime.probe("a/b", [("m.py", oid)], cache, cache)
            call.assert_not_called()
