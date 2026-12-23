"""Offline checks for identity, captions, provenance, and panel-level comparisons."""
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

try:
    if __package__:
        from . import deep_figure_checks as audit
    else:
        import deep_figure_checks as audit
except ModuleNotFoundError as exc:
    if exc.name not in {"numpy", "cv2"}:
        raise
    raise unittest.SkipTest("Install numpy and opencv-python-headless for figure tests") from exc


class FigureAudit(unittest.TestCase):
    def setUp(self):
        audit.cv2.setNumThreads(1)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.pmc = "PMC123"
        self.work = dict(id="paper", doi="10.1000/x", pmid="42", state="review", kind="paper",
                         evidence=[{"family": "image"}])
        self.report = dict(counts={"paper": {"review": 1}}, records=[self.work])
        self.meta = dict(pmcid=self.pmc, doi="10.1000/X", version=1, is_pmc_openaccess=True,
                         is_retracted=False, is_manuscript=False, license_code="CC BY",
                         media_urls=["s3://pmc-oa-opendata/PMC123.1/fig.webp?md5=" + "a" * 32])

    def test_subject_and_license(self):
        self.assertEqual(audit.authorize(self.work, self.pmc, self.meta), {"fig.webp": "a" * 32})
        for change in [dict(pmid="99"), dict(doi="10.1000/other"), dict(is_retracted=True),
                       dict(is_manuscript=True), dict(license_code="Unknown"), dict(version=2)]:
            with self.assertRaises(ValueError):
                audit.authorize(self.work, self.pmc, dict(self.meta, **change))

    def test_matching_ledger_omits_size_variants_but_keeps_within_panel(self):
        source = audit.SOURCE.format(self.pmc)
        a = dict(id="paper", label="scan.webp", source=source)
        b = dict(a, label="scan_lr.webp")
        pair = dict(left=a, right=a)
        ledger = dict(matches=[pair, dict(left=a, right=b), dict(left=a, right=dict(b, id="other"))])
        self.assertEqual(audit.eligible_pairs(self.report, ledger)["paper"], [pair])
        with self.assertRaises(ValueError):
            audit.eligible_pairs(self.report, {"matches": []})
        with self.assertRaises(ValueError):
            audit.eligible_pairs(self.report, {"matches": [dict(left=a, right=dict(a, source="elsewhere"))]})

    def test_graphical_abstract_table_and_figure(self):
        path = self.cache / "article.xml"
        doc = """<article xmlns:xlink="http://www.w3.org/1999/xlink">
        <front><article-meta><article-id pub-id-type="pmc">123</article-id>
        <article-id pub-id-type="doi">10.1000/X</article-id>
        <abstract><graphic xlink:href="overview.webp"/></abstract></article-meta></front>
        <body><p>Repeat <xref rid="f1">Fig. 1</xref></p><fig id="f1">
        <label>Fig. 1.</label><caption><p>Paired <i>CT</i> sections</p></caption>
        <graphic xlink:href="image.webp"/></fig><table-wrap><label>Table 1</label>
        <table><tr><td>case A</td><td><inline-graphic xlink:href="case.webp"/></td></tr>
        </table></table-wrap></body></article>"""
        path.write_text(doc)
        f = audit.jats_figures(self.pmc, self.work, path)
        self.assertEqual(f["overview.webp"]["label"], "graphical abstract")
        self.assertEqual(f["image.webp"]["caption"], "Paired CT sections")
        self.assertEqual(f["image.webp"]["mentions"], ["Repeat Fig. 1"])
        self.assertTrue(f["image.webp"]["url"].endswith("PMC123/figure/f1/"))
        self.assertEqual(f["case.webp"]["label"], "Table 1")
        self.assertEqual(f["case.webp"]["mentions"], ["case A"])
        for change in [doc.replace(">123<", ">124<"), doc.replace("1000/X", "1000/Y"),
                       '<!DOCTYPE article [<!ENTITY sample "X">]>' + doc]:
            path.write_text(change)
            with self.assertRaises(ValueError):
                audit.jats_figures(self.pmc, self.work, path)

    def test_unverified_or_changed_assets_cannot_repeat(self):
        ref = dict(label="image.webp")
        pair = dict(left=ref, right=ref)
        result = audit.replay([pair], self.pmc, [ref["label"]], {}, self.cache)
        self.assertEqual(result["verified"], 0)
        self.assertEqual(result["pairChecks"], [])
        file = self.cache / self.pmc / ref["label"]
        file.parent.mkdir()
        file.write_bytes(b"changed content")
        inv = {(self.pmc, ref["label"]): {"sha256": sha256(b"expected").hexdigest()}}
        with self.assertRaises(ValueError):
            audit.replay([pair], self.pmc, [ref["label"]], inv, self.cache)

    def test_reordered_panels_and_unrelated_controls(self):
        cv, np = audit.cv2, audit.np
        rng = np.random.default_rng(178)
        a, b = (cv.GaussianBlur(rng.integers(10, 240, (200, 200), dtype=np.uint8), (3, 3), .9)
                for _ in (1, 2))
        panel = dict(displayWidth=400, boxes={"first": [0, 0, 200, 200], "second": [200, 0, 400, 200]})
        plan = dict(pmc=self.pmc, doi=self.work["doi"])
        (self.cache / self.pmc).mkdir()
        for side, image in [("left", np.hstack([a, b])), ("right", np.hstack([b, a]))]:
            data = cv.imencode(".png", image)[1].tobytes()
            name = side + ".png"
            (self.cache / self.pmc / name).write_bytes(data)
            plan[side] = dict(panel, label=name, sha256=sha256(data).hexdigest())
        report = audit.audit_panels(plan, self.cache)
        self.assertEqual(len(report["comparisons"]), 4)
        for pair in report["comparisons"]:
            result = pair["alignment"]
            if pair["left"] == pair["right"]:
                self.assertTrue(result is None or result["correlation"] < .90)
            else:
                self.assertGreater(result["correlation"], .99)
                self.assertGreater(result["detailCorrelation"], .99)
        plan["right"]["sha256"] = "f" * 64
        with self.assertRaises(ValueError):
            audit.audit_panels(plan, self.cache)
        with self.assertRaises(ValueError):
            audit.panel_parts(a, dict(displayWidth=200, boxes={"wrong": [0, 1, 300, 81]}))


if __name__ == "__main__":
    unittest.main()
