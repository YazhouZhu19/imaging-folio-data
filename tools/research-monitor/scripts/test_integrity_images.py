"""Offline, deterministic regression cases for the optional figure-audit dependency."""
from pathlib import Path
from http.client import HTTPResponse
from io import BytesIO
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

try:
    import cv2
    import numpy as np
except ModuleNotFoundError as exc:
    raise unittest.SkipTest("install numpy and opencv-python-headless for figure tests") from exc

if __package__:
    from . import integrity_images as img
else:
    import integrity_images as img


def texture(seed):
    rng = np.random.default_rng(seed)
    noise = rng.normal(119, 53, (390, 425)).clip(0, 255).astype(np.uint8)
    value = cv2.GaussianBlur(noise, (5, 5), .9)
    for _ in range(80):
        cv2.circle(value, tuple(rng.integers(15, 350, 2)), int(rng.integers(2, 12)),
                   int(rng.integers(48, 241)), 2)
    return value


def encoded(arr, ext=".png"):
    return cv2.imencode(ext, arr)[1].tobytes()


def figure(arr, ext=".png"):
    return img.Figure({}, encoded(arr, ext))


class Figures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cv2.setNumThreads(1)
        cls.base, cls.other = texture(1), texture(2)
        cls.source = figure(cls.base)

    def test_same_and_visually_unrelated(self):
        self.assertIsNone(img._compare(self.source, figure(self.other)))
        self.assertIsNone(img._compare(self.source, self.source))
        self.assertEqual(img._compare(self.source, figure(self.base))["method"], "exact")

    def test_rotations_mirror_compression_resize_contrast(self):
        for pixels in (np.rot90(self.base), self.base[:, ::-1], self.base[::-1],
                       cv2.resize(self.base, (301, 276)), (.84 * self.base + 10).astype(np.uint8)):
            hit = img._compare(self.source, figure(pixels, ".jpg"))
            self.assertIn(hit["method"], {"near", "region"})
            self.assertGreater(hit["similarity"], .94)

    def test_mirrored_crop(self):
        hit = img._compare(self.source, figure(self.base[30:330, 80:320][:, ::-1]))
        self.assertEqual(hit["method"], "region")
        self.assertTrue(hit["mirrored"])
        self.assertGreater(hit["leftBox"][0], .15)
        self.assertLess(hit["leftBox"][2], .8)

    def test_local_reuse_in_one_and_two_figures(self):
        for background in (self.base, self.other):
            arr = background.copy()
            arr[190:370, 220:390] = self.base[5:185, 10:180]
            derived = figure(arr)
            hit = img._compare(derived if background is self.base else self.source, derived)
            self.assertEqual(hit["method"], "region")
            self.assertGreaterEqual(hit["inliers"], 12)
            left, right = sorted([hit["leftBox"], hit["rightBox"]])
            self.assertLess(left[2], .45)
            self.assertGreater(right[0], .49)

    def test_mask_grid_and_invalid(self):
        for pixels in (np.zeros((300, 400), np.uint8),
                       np.tile(np.uint8([0, 255]), (300, 200)), self.base[:50]):
            with self.assertRaises(ValueError):
                figure(pixels)
        with self.assertRaises(ValueError):
            img.Figure({}, b"<svg/>")

    def test_local_manifest_includes_projects_skips_controls_and_missing(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "a.png").write_bytes(encoded(self.base))
            local = dict(id="paper", path="a.png", source="https://example.org/")
            manifest = [local, local, dict(local, id="project"),
                        dict(local, id="control", role="control"), dict(local, path="b.png")]
            with patch.object(img, "_fetch", side_effect=AssertionError):
                report = img.scan_images(manifest, temp)
            self.assertEqual(report["checked"], 2)
            self.assertEqual(len(report["skipped"]), 3)
            self.assertEqual(len(report["matches"]), 1)
            self.assertNotIn(temp, json.dumps(report))
            with self.assertRaises(ValueError):
                img.scan_images([dict(local, path="../escape")], temp)


class Archive(unittest.TestCase):
    p = dict(id="p", pmcid="PMC101", doi="10.1234/p", scope="core")
    q = dict(id="q", pmcid="PMC102", doi="10.1234/q", scope="adjacent")

    def metadata(self, pmc, **kwargs):
        meta = dict(pmcid=pmc, version=1, doi=self.p["doi"] if pmc == "PMC101" else self.q["doi"],
                    is_retracted=False, is_pmc_openaccess=True, license_code="CC BY",
                    media_urls=[f"s3://pmc-oa-opendata/{pmc}.1/chest-g1.webp?md5=abc",
                                "https://example.org/fig-2.png",
                                f"s3://pmc-oa-opendata/{pmc}.1/../fig3.png",
                                f"s3://pmc-oa-opendata/{pmc}.1/other.txt"])
        meta.update(kwargs)
        return json.dumps(meta).encode()

    def test_sheet_source_rights_and_version(self):
        with patch.object(img, "_fetch", return_value=self.metadata("PMC101")):
            self.assertEqual(img._metadata(self.p), ["chest-g1.webp"])
        for override in (dict(is_retracted=True), dict(version=2), dict(license_code="CC BY-NC"),
                         dict(doi="10.1234/mismatch"), dict(is_pmc_openaccess=False)):
            with patch.object(img, "_fetch", return_value=self.metadata("PMC101", **override)):
                with self.assertRaises(ValueError):
                    img._metadata(self.p)
        with self.assertRaises(ValueError):
            img._fetch("PMC101", "../path-to-fig2.png", 1)
        with self.assertRaises(ValueError):
            img._fetch("//remote", "fig2.png", 1)
        with self.assertRaises(ValueError):
            img._eligible(dict(papers=[self.p], totalStored=2))

    def test_previous_fingerprint_requires_pixel_verification(self):
        records = img._eligible(dict(papers=[self.p, self.q]))
        pixels = encoded(texture(7))
        other = encoded(texture(9))

        def fetch(pmc, name, limit):
            if name.endswith(".json"):
                return self.metadata(pmc)
            return other if changed and pmc == self.p["pmcid"] else pixels

        with patch.object(img, "_fetch", side_effect=fetch):
            changed = False
            a = img.scan_archive(records, {}, 1)
            self.assertEqual([x["id"] for x in a["records"]], ["p"])
            self.assertEqual(a["matches"], [])
            b = img.scan_archive(records, a, 1)
            self.assertEqual(b["checked"], 2)
            self.assertEqual(b["matches"][0]["method"], "exact")
            self.assertEqual(b["matches"][0]["left"]["id"], "q")
            changed = True
            self.assertEqual(img.scan_archive(records, a, 1)["matches"], [])
            c = img.scan_archive({"q": self.q}, b, 1)
            self.assertEqual(c["checked"], 1)
            self.assertFalse(c["matches"])
        with patch.object(img, "_fetch", side_effect=OSError):
            partial = img.scan_archive(records, a, 1)
            self.assertEqual(partial["records"], a["records"])
            self.assertEqual(partial["scanned"], 0)
            self.assertTrue(partial["skipped"])

    def test_invalid_snapshots_and_cache_rejected(self):
        for invalid in (dict(papers=[self.p, self.p]), dict(papers=[]), dict(papers=[{}])):
            with self.assertRaises(ValueError):
                img._eligible(invalid)
        current = dict(papers=[self.p, dict(self.q, publishedAt="9999-12-31"),
                               dict(self.q, id="arxiv:1234.12345")])
        self.assertEqual(img._eligible(current), {"p": self.p})
        for previous in (dict(schema=img.SCHEMA, checked=2, index=[]),
                         dict(schema=img.SCHEMA, checked=1, index=[{"id": "p"}],
                              records=[dict(id="p", checked="9999-01-01", figures=1)])):
            with self.assertRaises(ValueError):
                img.scan_archive({"p": self.p}, previous, 1)

    def test_partial_refresh_retains_complete_records_and_retraction_removes_them(self):
        source = {"p": self.p}
        pixels = encoded(texture(21))
        def fetch(pmc, name, limit):
            if name.endswith(".json"):
                return self.metadata(pmc, media_urls=[
                    f"s3://pmc-oa-opendata/{pmc}.1/g1.webp",
                    f"s3://pmc-oa-opendata/{pmc}.1/x-g2.webp",
                    f"s3://pmc-oa-opendata/{pmc}.1/x-g3.webp",
                ])
            if truncated and name == "x-g3.webp":
                raise OSError
            return pixels

        with patch.object(img, "_fetch", side_effect=fetch):
            truncated = False
            first = img.scan_archive(source, {}, 1)
            self.assertEqual(first["checked"], 2)
            truncated = True
            partial = img.scan_archive(source, first, 1)
            self.assertEqual(partial["records"], first["records"])
            self.assertEqual(partial["scanned"], 0)
            self.assertEqual(partial["matches"], first["matches"])
        with patch.object(img, "_fetch", return_value=self.metadata("PMC101", is_retracted=True)):
            retracted = img.scan_archive(source, partial, 1)
            self.assertEqual(retracted["checked"], 0)
            self.assertFalse(retracted["matches"])

    def test_comparison_caption_is_local_to_figure_and_weak_region_match(self):
        xml = b'''<article xmlns:xlink="http://www.w3.org/1999/xlink">
        <fig><caption>Qualitative comparison of inputs and outputs for several methods</caption>
        <graphic xlink:href="fig1.png"/></fig>
        <fig><caption>Patients by study arm</caption><graphic xlink:href="fig2.png"/></fig>
        </article>'''
        a = dict(id="p", label="fig1.png")
        b = dict(a, label="fig2.png")
        hit = dict(left=a, right=a, method="region", similarity=.965)
        result = dict(matches=[hit, dict(hit, left=b, right=b),
                               dict(hit, right=b), dict(hit, similarity=1.0)])
        with patch.object(img, "_fetch", return_value=xml):
            img._contextualize(result, {"p": self.p})
        self.assertEqual(len(result["explained"]), 1)
        self.assertEqual(len(result["matches"]), 3)
        with patch.object(img, "_fetch", side_effect=OSError):
            self.assertFalse(img._comparisons("PMC101"))


    def test_no_work_or_figure_sampling_limits_and_digest_only_is_not_pixel_evidence(self):
        entries = {str(i): dict(id=str(i), doi=self.p["doi"], pmcid="PMC101") for i in range(28)}
        urls = [f"s3://pmc-oa-opendata/PMC101.1/fig-{i}.webp?md5={i:032x}" for i in range(7)]
        meta = self.metadata("PMC101", media_urls=urls)
        with patch.object(img, "_fetch", return_value=meta) as fetch:
            result = img.scan_archive(entries, {}, catalog_only=True)
            self.assertEqual(fetch.call_count, len(entries))
        self.assertEqual(result["attempted"], 28)
        self.assertEqual(result["summary"]["papers"]["digests"], 28 * 7)
        self.assertEqual(result["summary"]["papers"]["digestOnly"], 28)
        self.assertEqual(result["matches"], [])
        self.assertTrue(result["digestMatches"])
        self.assertEqual(result["records"], [])
        pixels = encoded(texture(11))
        with patch.object(img, "_fetch", side_effect=lambda p, n, size: meta if n.endswith("json") else pixels):
            one = img.scan_archive(entries, result, 1, new_only=True)
            self.assertEqual(one["checked"], 7)
            self.assertEqual(len(one["matches"]), 21)
            self.assertEqual(one["summary"]["papers"]["digestOnly"], 27)
            again = img.scan_archive(entries, one, 1, priority={"0"}, catalog_only=True)
            self.assertEqual(again["records"], one["records"])
            self.assertEqual(again["matches"], one["matches"])

    def test_identity_requires_one_confirmed_secondary_identifier_and_zero_conflicts(self):
        record = dict(self.p, pmid="123")
        with patch.object(img, "_fetch", return_value=self.metadata("PMC101")):
            self.assertTrue(img._metadata(record))
            with self.assertRaises(ValueError):
                img._metadata(dict(record, doi=None))
        with patch.object(img, "_fetch", return_value=self.metadata("PMC101", pmid="456")):
            with self.assertRaises(ValueError):
                img._metadata(record)

    def test_digest_only_public_catalog_respects_license_and_untrusted_paths(self):
        urls = [f"s3://pmc-oa-opendata/PMC101.1/{name}?md5={'a' * 32}" for name in
                ("fig4.webp", "fig4_hr.webp", "eqn-f6.png", "gr5.webp", "../fig4.webp")]
        meta = self.metadata("PMC101", license_code="CC BY-NC", media_urls=urls)
        with patch.object(img, "_fetch", return_value=meta) as fetch:
            result = img.scan_archive({"p": self.p}, {})
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(result["summary"]["papers"]["digests"], 2)
            self.assertEqual(result["summary"]["papers"]["unavailable"], 1)
            self.assertFalse(result["matches"])
            self.assertEqual(result["summary"]["digestPairs"], 1)
            again = img.scan_archive({"p": self.p}, result, new_only=True)
            self.assertEqual(again["attempted"], 0)
            self.assertEqual(fetch.call_count, 1)

    def test_offline_reconciles_ids_and_never_credits_a_changed_source(self):
        a = dict(id="a", pmcid="PMC101", doi=self.p["doi"])
        meta, pixels = self.metadata("PMC101"), encoded(texture(30))
        with patch.object(img, "_fetch", side_effect=lambda p, n, size: meta if n.endswith("json") else pixels):
            first = img.scan_archive({"a": a}, {}, new_only=True, maximum=0)
            self.assertEqual(first["checked"], 1)
        with patch.object(img, "_request", side_effect=AssertionError):
            same = img.scan_archive({"a": a}, first, new_only=True)
            self.assertEqual(same["attempted"], 0)
            self.assertEqual(same["records"], first["records"])
            changed = img.scan_archive({"a": dict(a, doi="10.1234/new")}, first, offline=True,
                                       totals=dict(papers=4, projects=10))
            self.assertEqual(changed["checked"], 0)
            self.assertEqual(changed["summary"]["papers"]["pending"], 1)
            self.assertEqual(changed["summary"]["papers"]["missing"], 3)
            self.assertEqual(changed["summary"]["projects"]["missing"], 10)
            self.assertEqual(img.scan_archive({}, first, offline=True)["index"], [])

    def test_github_figures_are_same_repository_and_require_a_results_context(self):
        row = dict(id="github:example/model", fullName="Example/Model", license="CC0-1.0",
                   url="https://github.com/Example/Model", pushedAt="2026-01-01")
        readme = b"""![Model](cover.jpg)
        ![Prediction](https://example.org/other.png)
        ![Results](https://raw.githubusercontent.com/Other/Model/main/result.jpg)
        ![Prediction](../patient.png)
        ![Results](img/../secret.jpg)
        ![Results logo](img/logo.jpg)
        ![Results](img/result.png?token=abc)
        ![Prediction](./metrics/result.webp)
        <img src="https://github.com/Example/Model/blob/main/test/output.jpg">"""
        wanted = ["HEAD/metrics/result.webp", "main/test/output.jpg"]
        self.assertEqual(img._project_paths(row["fullName"], readme.decode()), wanted)
        pixels = encoded(texture(31))
        with patch.object(img, "_request", side_effect=[readme, pixels, pixels]) as request:
            evidence = img.scan_archive({row["id"]: row}, {}, new_only=True)
            self.assertEqual(evidence["summary"]["projects"]["checked"], 1)
            self.assertEqual(evidence["summary"]["projects"]["figures"], 2)
            self.assertEqual(evidence["matches"][0]["method"], "exact")
            for call in request.call_args_list:
                self.assertEqual(call.args[0], "raw.githubusercontent.com")
                self.assertTrue(call.args[1].startswith("/Example/Model/"))
        with patch.object(img, "_request", side_effect=AssertionError):
            old = img.scan_archive({row["id"]: row}, evidence, new_only=True)
            self.assertEqual(old["attempted"], 0)
            changed = dict(row, pushedAt="2026-01-02")
            next_scan = img.scan_archive({row["id"]: changed}, old, offline=True)
            self.assertEqual(next_scan["matches"], [])

    def test_priority_and_explicit_new_sources_precede_backlog(self):
        entries = {"p": self.p, "q": self.q}
        meta = self.metadata("PMC101").replace(b"md5=abc", b"md5=" + b"0" * 32)
        with patch.object(img, "_fetch", return_value=meta):
            first = img.scan_archive({"p": self.p}, {}, catalog_only=True)
            self.assertEqual(img._queue(entries, first, 0, set(), True, "2026-12-23"), ["q"])
            self.assertEqual(img._queue(entries, first, 1, {"p"}, True, "2026-12-23"), ["p", "q"])
            self.assertEqual(img._queue(entries, first, 1, {"q"}, False, "2026-12-23"), ["q"])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "priority.json"
            path.write_text('["q","p","p"]')
            self.assertEqual(img._priority(path), {"q", "p"})
            path.write_text("p\nq\n")
            self.assertEqual(img._priority(path), {"q", "p"})

    def test_unchanged_pmc_refreshes_after_75_days_from_successful_check(self):
        entries = {"p": self.p, "q": self.q, "new": dict(self.q, id="new", pmcid="PMC103")}
        previous = dict(
            attempts={"p": "2026-10-09", "q": "2026-10-08"},
            status={"p": dict(sourceKey=img._source_key(self.p), state="checked",
                              checked="2026-10-09", reason="analyzed"),
                    "q": dict(sourceKey=img._source_key(self.q), state="partial",
                              checked="2026-10-08", reason="insufficient-detail")})
        def queue(day, budget):
            return img._queue(entries, previous, budget, set(), True, day)
        self.assertEqual(queue("2026-12-21", None), ["new"])
        self.assertEqual(queue("2026-12-22", None), ["new", "q"])
        self.assertEqual(queue("2026-12-23", 0), ["new"])
        self.assertEqual(queue("2026-12-23", 1), ["new", "q"])
        self.assertEqual(queue("2026-12-23", None), ["new", "q", "p"])
        previous["status"]["q"]["reason"] = "image-unavailable"
        previous["attempts"]["q"] = "2026-12-23"
        self.assertEqual(queue("2026-12-23", 2), ["new", "p"])

    def test_unlimited_resume_retries_same_day_network_failures_but_not_blank_panels(self):
        entries = {"p": self.p, "q": self.q}
        previous = dict(attempts={"p": "2026-12-23", "q": "2026-12-23"},
                        status={"p": dict(sourceKey=img._source_key(self.p), state="partial",
                                         reason="image-unavailable"),
                                "q": dict(sourceKey=img._source_key(self.q), state="partial",
                                          reason="insufficient-detail")})
        self.assertEqual(img._queue(entries, previous, None, set(), True, "2026-12-23"), ["p"])
        self.assertEqual(img._queue(entries, previous, 20, set(), True, "2026-12-23"), [])
        self.assertEqual(img._queue(entries, previous, 20, set(), True, "2026-12-24"), ["p"])

    def test_http_read_bound_and_redirects(self):
        def response(status, data):
            socket = Mock()
            headers = f"HTTP/1.1 {status} Test\r\nContent-Length: {len(data)}\r\n\r\n".encode()
            socket.makefile.return_value = BytesIO(headers + data)
            result = HTTPResponse(socket)
            result.begin()
            return result
        with patch.object(img, "_SESSION") as local, patch.object(img, "HTTPSConnection") as connection:
            local.connection = None
            conn = connection.return_value
            conn.host = img.PMC_HOST
            conn.getresponse.side_effect = [response(200, b"abc"), response(200, b"abcd"), response(302, b"")]
            self.assertEqual(img._request(img.PMC_HOST, "/PMC1.1/fig1.webp", 3), b"abc")
            with self.assertRaisesRegex(ValueError, "oversized"):
                img._request(img.PMC_HOST, "/PMC1.1/fig1.webp", 3)
            with self.assertRaisesRegex(ValueError, "request-refused"):
                img._request(img.PMC_HOST, "/PMC1.1/fig1.webp", 3)
            with self.assertRaisesRegex(ValueError, "untrusted-url"):
                img._request(img.RAW_HOST, "/demo/demo/../fig1.webp", 3)

    def test_checkpoint_survives_interruption_and_can_resume(self):
        entries = {str(i): dict(self.p, id=str(i)) for i in range(66)}
        original = img._scan_one
        calls = []
        def interrupted(p, **kw):
            calls.append(p["id"])
            if len(calls) == 65:
                raise RuntimeError("simulated interruption")
            return original(p, **kw)
        with tempfile.TemporaryDirectory() as temp, patch.object(img, "_fetch", return_value=self.metadata("PMC101", media_urls=[])):
            path = Path(temp) / "checkpoint.json"
            with patch.object(img, "_scan_one", side_effect=interrupted), self.assertRaises(RuntimeError):
                img.scan_archive(entries, {}, workers=1, checkpoint=path)
            checkpoint = json.loads(path.read_text())
            self.assertEqual(checkpoint["summary"]["papers"]["pending"], 2)
            resumed = img.scan_archive(entries, checkpoint, new_only=True)
            self.assertEqual(resumed["attempted"], 2)
            self.assertEqual(resumed["summary"]["papers"]["unavailable"], 66)

    def test_local_manifest_is_no_longer_size_sampled(self):
        with tempfile.TemporaryDirectory() as temp:
            rows = [dict(id=str(i), path=f"{i}.png") for i in range(107)]
            report = img.scan_images(rows, temp)
            self.assertEqual(len(report["skipped"]), 107)


if __name__ == "__main__":
    unittest.main()
