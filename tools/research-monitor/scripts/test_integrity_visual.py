"""Offline regressions for archive-wide visual follow-up."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, SkipTest
import json

try:
    if __package__:
        from . import integrity_visual as v
    else:
        import integrity_visual as v
except ModuleNotFoundError as e:
    if e.name not in {"numpy", "cv2"}:
        raise
    raise SkipTest("Install numpy and opencv-python-headless for image checks") from e


class Visual(TestCase):
    def test_changed_identity_and_missing_source(self):
        row = dict(id="a", pmcid="PMC123", doi="10.1000/x", kind="paper", revision="v1")
        record = dict(sourceKey=v.im._source_key(row))
        index = [dict(id="a", pmcid="PMC123", label="one.webp", phash="a" * 64)]
        ledger = dict(index=index, status={"a": record})
        self.assertEqual(len(v.current({"a": row}, ledger)[1]), 1)
        self.assertEqual(v.current({"a": dict(row, pmcid="PMC456")}, ledger), ({}, {}))
        self.assertEqual(v.current({}, ledger), ({}, {}))
        self.assertNotEqual(v.revision(row, record, [], None), v.revision(row, record, index, None))

    def test_cloned_blocks_exclude_common_montage_layout(self):
        rng = v.np.random.default_rng(7)
        source = rng.integers(30, 225, (390, 440), dtype=v.np.uint8)
        self.assertIsNone(v.cloned_texture(source))
        vertical = source.copy()
        vertical[220:320, 10:110] = source[10:110, 10:110]
        self.assertIsNone(v.cloned_texture(vertical))
        source[220:320, 170:270] = source[10:110, 10:110]
        self.assertGreaterEqual(v.cloned_texture(source)["blocks"], 9)

    def test_mirror_nomination_requires_pixel_evidence(self):
        a = v.np.random.default_rng(34).integers(0, 255, (240, 240), dtype=v.np.uint8)
        b = a[:, ::-1]
        pair = (("a", "x.webp"), ("b", "y.webp"))
        index = {k: f"{v.im._phash(x):064x}" for k, x in zip(pair, (a, b))}
        self.assertEqual(list(v.geometric_candidates(index)), [pair])
        self.assertIsNone(v.assess(pair, None, {}, False))
        self.assertEqual(v.assess(pair, {"method": "exact", "similarity": 1}, {}, False)[0], "image-reuse")

    def test_context_and_derivatives(self):
        hit = dict(method="exact", similarity=1)
        self.assertIsNone(v.assess((("a", "x.webp"), ("a", "x_lr.webp")), hit, {}, False))
        pair = (("a", "x.webp"), ("a", "y.webp"))
        captions = {"x.webp": ("Fig. 1", "Model accuracy"), "y.webp": ("Fig. 2", "Baseline accuracy")}
        self.assertEqual(v.assess(pair, hit, captions, False)[0], "image-result")
        self.assertIsNone(v.assess(pair, hit, captions, True))
        captions["y.webp"] = ("Fig. 2", "Overlay of same slice")
        self.assertIsNone(v.assess(pair, hit, captions, False))

    def test_caption_identity_and_arithmetic(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "PMC123.xml").write_text("""<article><front><article-meta>
            <article-id pub-id-type="pmc">123</article-id>
            <article-id pub-id-type="doi">10.123/p</article-id>
            </article-meta></front><body><fig><label>Fig 2</label>
            <caption>Accuracy 96% (50/100)</caption></fig></body></article>""")
            row = dict(pmcid="PMC123", doi="10.123/p")
            context = v.caption_context(row, path)
            self.assertIn("50/100", context["results"][0])
            self.assertIsNone(v.caption_context(dict(row, doi="10.123/other"), path))

    def test_prior_changes_invalidate_cache_and_deleted_records(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            raw = json.dumps([[1, dict(id="a", title="Paper", pmcid="PMC123", abstract="Summary")]]).encode()
            (path / "papers").mkdir()
            (path / "papers" / "a.json").write_bytes(raw)
            entry = dict(path="papers/a.json", sha256=v.hashlib.sha256(raw).hexdigest(), count=1)
            (path / "papers.json").write_text(json.dumps(dict(totalStored=1, shards=[entry])))
            (path / "research-signals.json").write_text(json.dumps(dict(totalRecords=0, shards=[])))
            first = v.audit(path, offline=True)
            first["contexts"] = {"a": dict(captions=3, date=first["checked"]), "removed": dict(captions=1)}
            second = v.audit(path, previous=first, offline=True)
            self.assertEqual(set(second["contexts"]), {"a"})
            first["versions"]["a"] = "unrelated"
            self.assertFalse(v.audit(path, previous=first, offline=True)["contexts"])

    def test_two_source_catalog_comparison_requires_a_real_conflict(self):
        from unittest.mock import patch
        pair = (("p", "fig6.webp"), ("p", "fig7.webp"))
        captions = {"fig6.webp": ("Fig 6", "Linear fit"),
                    "fig7.webp": ("Fig 7", "Error comparison across devices")}
        source = {"doi": "10.1186/s13014-026-02918-6"}
        obj = dict(etag="f"*32, length=98000)
        with patch.object(v, "publisher_headers", return_value=obj) as lookup:
            self.assertIsNone(v.duplicate_metadata(pair, source, captions, offline=True))
            lookup.assert_not_called()
            result = v.duplicate_metadata(pair, source, captions)
            self.assertEqual(result["left"], "Fig 6")
            self.assertEqual(result["length"], 98000)
        with patch.object(v, "publisher_headers", side_effect=[obj, dict(obj, length=61000)]):
            self.assertIsNone(v.duplicate_metadata(pair, source, captions))
        self.assertIsNone(v.publisher_headers("10.1186/s13014-026-02918-6", "../other.png"))
        self.assertIsNone(v.publisher_headers("https://elsewhere.org/abc", "13014_2026_2918_Fig6_HTML.webp"))

    def test_rolling_cache_is_per_file_and_per_source(self):
        from unittest.mock import patch
        rows = {"one": dict(id="one", revision="r1", kind="paper")}
        valid = {"one": dict(sourceKey="source", files={"f1.png": "a"*32, "f2.png": "b"*32})}
        index = {("one", "f1.png"): "a"*64, ("one", "f2.png"): "b"*64}
        gray = v.np.random.default_rng(12).integers(30, 225, (240, 240), dtype=v.np.uint8)
        body = v.cv.imencode(".png", gray)[1].tobytes()
        fake = v.im.Figure({}, body)
        with TemporaryDirectory() as tmp, patch.object(v, "load_figures") as load:
            file = Path(tmp) / "results.jsonl"
            load.return_value = {"f1.png": fake, "f2.png": fake}
            first = v.scan_archive(file, rows, valid, index)
            self.assertEqual(len(first), 2)
            self.assertEqual(load.call_count, 1)
            self.assertNotIn("image", file.read_text())
            self.assertEqual(first, v.scan_archive(file, rows, valid, index))
            self.assertEqual(load.call_count, 1)
            valid["one"]["files"]["f1.png"] = "c"*32
            load.return_value = {}
            new = v.scan_archive(file, rows, valid, index, offline=True)
            self.assertEqual(set(new), {("one", "f2.png")})
            self.assertEqual(load.call_args.args[1], ["f1.png"])
            rows["one"]["revision"] = "r2"
            self.assertFalse(v.scan_archive(file, rows, valid, index, offline=True))
