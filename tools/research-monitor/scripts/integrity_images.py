"""Review repeated figure content in a local manifest or a full paper/project archive."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from functools import cached_property
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import tempfile
import ssl
import threading
import time
import xml.etree.ElementTree as ET
from http.client import HTTPException, HTTPSConnection

# Bound memory before decoding any downloaded image. Only static raster formats.
os.environ["OPENCV_IO_MAX_IMAGE_PIXELS"] = "16000000"
import cv2
import numpy as np

PMC_BUCKET = "https://pmc-oa-opendata.s3.amazonaws.com/"
PMC_ID = re.compile(r"PMC[1-9]\d{0,9}")
MEDIA = re.compile(r"[a-z0-9_.-]{1,170}\.(?:jpe?g|png|webp)", re.I)
MAX_BYTES = 8_000_000
SOURCE = "https://pmc.ncbi.nlm.nih.gov/articles/{}/"
SCHEMA = "folio-image-evidence-1"


def _read_image(data):
    if not data or len(data) > MAX_BYTES or not (
        data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n"))
        or data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    ):
        raise ValueError("unsupported-image")
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if image is None or min(image.shape[:2]) < 96:
        raise ValueError("small-or-unreadable")
    digest = hashlib.sha256(str(image.shape).encode() + image.tobytes()).hexdigest()
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    scale = min(1, 640 / max(gray.shape))
    if scale < 1:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    if min(gray.shape) < 56 or not _textured(gray.ravel()):
        raise ValueError("insufficient-detail")
    return gray, digest


def _textured(pixels):
    # Ignore blank margins, flat masks, most line diagrams and repeated labels.
    if pixels.size < 3000 or pixels.std() < 10:
        return False
    bins = np.bincount(pixels >> 3, minlength=32)
    p = bins[bins > 0] / pixels.size
    return float(-p @ np.log2(p)) >= 2.25


def _phash(gray):
    block = cv2.resize(gray, (64, 64), interpolation=cv2.INTER_AREA)
    dct = cv2.dct(block.astype(np.float32))[:16, :16]
    dct[0, 0] = 0
    return int.from_bytes(np.packbits(dct > np.median(dct)).tobytes(), "big")


def _correlation(x, y):
    a = x.astype(np.float32).ravel()
    b = y.astype(np.float32).ravel()
    a -= a.mean()
    b -= b.mean()
    norm = float(np.sqrt((a @ a) * (b @ b)))
    return float(np.clip((a @ b) / norm, -1, 1)) if norm else 0.0


def _similarity(a, b, mask):
    # Requiring high-frequency agreement too helps reject similar anatomy/layouts.
    if not (_textured(a[mask]) and _textured(b[mask])):
        return 0
    score = _correlation(a[mask], b[mask])
    if score < .93:
        return 0
    details = [cv2.subtract(x, cv2.GaussianBlur(x, (0, 0), 2), dtype=cv2.CV_32F)[mask]
               for x in (a, b)]
    return score if _correlation(*details) >= .73 else 0


class Figure:
    def __init__(self, ref, data):
        self.ref = ref
        self.gray, self.digest = _read_image(data)

    @cached_property
    def views(self):
        return [(_phash(view), view, mirrored, int(k * 90))
                for mirrored in (False, True)
                for k in range(4)
                for view in [np.rot90(self.gray[:, ::-1] if mirrored else self.gray, k)]]

    @cached_property
    def features(self):
        sift = cv2.SIFT_create(nfeatures=440, contrastThreshold=.035)
        result = []
        for view in (self.gray, self.gray[:, ::-1]):
            points, descriptors = sift.detectAndCompute(view, None)
            result.append((np.float32([p.pt for p in points]), descriptors))
        return result


def _box(coords, gray):
    # [x_min, y_min, x_max, y_max] in the ORIGINAL orientation, unit coordinates.
    edges = np.array([coords.min(axis=0), coords.max(axis=0)]) / gray.shape[::-1]
    return np.clip(edges.ravel(), 0, 1).round(4).tolist()


def _region(a, b, mirrored):
    """Verify a shared panel by geometry, then re-test pixels inside the inlier hull."""
    xy, desc = a.features[mirrored]
    uv, target = b.features[0]
    same = a is b
    if min(len(xy), len(uv)) < 14:
        return None
    matches = cv2.BFMatcher().knnMatch(desc, target, k=6 if same else 2)
    pairs = []
    if same:
        # Eliminate neighbours at identical or nearby coordinates in one vectorized pass.
        at = xy.copy()
        if mirrored:
            at[:, 0] = a.gray.shape[1] - 1 - at[:, 0]
        indices = np.array([[m.trainIdx for m in nearest] for nearest in matches])
        distant = np.sum((at[:, None, :] - uv[indices]) ** 2, axis=2) > 32**2
    for j, nearest in enumerate(matches):
        if same:
            nearest = list(itertools.compress(nearest, distant[j]))
        if len(nearest) >= 2 and nearest[0].distance < .72 * nearest[1].distance:
            pairs.append(nearest[0])
    if len(pairs) < 14:
        return None
    src = xy[[p.queryIdx for p in pairs]]
    dst = uv[[p.trainIdx for p in pairs]]
    affine, ok = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=2.5)
    if affine is None or ok.sum() < max(14, len(pairs) * .25):
        return None
    src, dst = src[ok.ravel() > 0], dst[ok.ravel() > 0]
    # SIFT can assign multiple orientations to a single point.
    unique = min(len(np.unique(pts.astype(int) // 5, axis=0)) for pts in (src, dst))
    if unique < 12:
        return None
    hulls = [cv2.convexHull(pts) for pts in (src, dst)]
    areas = [cv2.contourArea(hull) / im.size for hull, im in zip(hulls, (a.gray, b.gray))]
    if min(areas) < .02 or max(areas) < .07:
        return None
    original = src.copy()
    if mirrored:
        original[:, 0] = a.gray.shape[1] - 1 - original[:, 0]
    if same:
        shared = cv2.intersectConvexConvex(cv2.convexHull(original), hulls[1])[0]
        if shared > .1 * min(areas) * a.gray.size:
            return None
    warped = cv2.warpAffine(a.gray[:, ::-1] if mirrored else a.gray, affine, b.gray.shape[::-1])
    mask = cv2.fillConvexPoly(np.zeros_like(b.gray), np.rint(hulls[1]).astype(np.int32), 1)
    score = _similarity(warped, b.gray, mask != 0)
    if score < .94:
        return None
    return dict(method="region", similarity=round(score, 5), mirrored=mirrored,
                inliers=unique, leftBox=_box(original, a.gray), rightBox=_box(dst, b.gray))


def _compare(a, b):
    if a is not b:
        if a.digest == b.digest:
            return dict(method="exact", similarity=1.0)
        target = b.views[0][0]
        for fingerprint, view, mirrored, rotation in a.views:
            if (fingerprint ^ target).bit_count() > 24:
                continue
            if abs(view.shape[0] * b.gray.shape[1] / (view.shape[1] * b.gray.shape[0]) - 1) > .04:
                continue
            x, y = (cv2.resize(im, (224, 224), interpolation=cv2.INTER_AREA)
                    for im in (view, b.gray))
            score = _similarity(x, y, np.ones_like(x, bool))
            if score >= .982:
                return dict(method="near", similarity=round(score, 5),
                            mirrored=mirrored, rotation=rotation)
    return _region(a, b, False) or _region(a, b, True)


def _matches(figures):
    for a, b in itertools.combinations_with_replacement(figures, 2):
        if hit := _compare(a, b):
            yield dict(left=a.ref, right=b.ref, **hit)


def _summary(figures, skipped):
    counts = Counter(f.ref["id"] for f in figures)
    day = datetime.now(timezone.utc).date().isoformat()
    return dict(checked=len(figures), skipped=skipped, matches=list(_matches(figures)),
                records=[dict(id=k, checked=day, figures=v) for k, v in counts.items()])


def scan_images(records, root):
    """Compare all authorized local panels in memory-bounded blocks, never fetch manifest URLs."""
    if not isinstance(records, list):
        raise ValueError("expected a JSON array of figures")
    root = Path(root).resolve()
    paths, skipped, seen = [], [], set()
    for i, row in enumerate(records):
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"].strip():
            raise ValueError("missing work id")
        ref = dict(id=row["id"], label=str(row.get("label") or f"figure-{i+1}"),
                   source=str(row.get("source") or ""))
        path = (root / row["path"]).resolve()
        if not path.is_relative_to(root) or Path(row["path"]).is_absolute():
            raise ValueError("local figure must stay below the manifest directory")
        if row.get("role", "result") not in {"result", "unknown"} or (row["id"], path) in seen:
            skipped.append(dict(**ref, reason="declared-reuse-or-repeat"))
            continue
        seen.add((row["id"], path))
        paths.append((ref, path))

    def load(block, report):
        for ref, path in block:
            try:
                if not path.is_file() or path.stat().st_size > MAX_BYTES or not path.resolve().is_relative_to(root):
                    raise ValueError("unavailable-or-too-large")
                with path.open("rb") as source:
                    yield Figure(ref, source.read(MAX_BYTES + 1))
            except (OSError, cv2.error, ValueError) as exc:
                if report:
                    skipped.append(dict(**ref, reason=str(exc) if isinstance(exc, ValueError) else "unreadable"))
                else:
                    continue

    counts, matches = Counter(), []
    for i in range(0, len(paths), 48):
        batch = list(load(paths[i:i+48], True))
        matches.extend(_matches(batch))
        counts.update(f.ref["id"] for f in batch)
        for j in range(0, i, 48):
            for older in load(paths[j:j+48], False):
                for f in batch:
                    if hit := _compare(older, f):
                        matches.append(dict(left=older.ref, right=f.ref, **hit))
    day = datetime.now(timezone.utc).date().isoformat()
    return dict(checked=sum(counts.values()), skipped=skipped, matches=matches,
                records=[dict(id=k, checked=day, figures=v) for k, v in counts.items()])


_SESSION = threading.local()
_TLS = ssl.create_default_context()
PMC_HOST = PMC_BUCKET.split("/")[2]
RAW_HOST = "raw.githubusercontent.com"
_PAUSE_UNTIL = {}
_PAUSE_LOCK = threading.Lock()


def _request(host, path, limit):
    """Allow only these two HTTPS services, do not forward redirects or credentials."""
    if (host not in {PMC_HOST, RAW_HOST} or not re.fullmatch(r"/[a-z0-9_./-]+", path, re.I)
            or any(s in {"", ".", ".."} for s in path.split("/")[1:])):
        raise ValueError("untrusted-url")
    deadline = time.monotonic() + 45
    for attempt in range(3):
        with _PAUSE_LOCK:
            wait = _PAUSE_UNTIL.get(host, 0) - time.monotonic()
        if time.monotonic() + max(0, wait) >= deadline:
            raise OSError("network-time-budget")
        if wait > 0:
            time.sleep(wait)
        connection = getattr(_SESSION, "connection", None)
        if connection and connection.host != host:
            connection.close()
            connection = None
        if not connection:
            connection = _SESSION.connection = HTTPSConnection(host, timeout=12, context=_TLS)
        try:
            connection.request("GET", path, headers={"User-Agent": "Imaging-Folio/1.0 (figure audit)"})
            response = connection.getresponse()
            if response.status == 429 or (response.status in (403, 503) and response.getheader("Retry-After")):
                value = response.getheader("Retry-After") or ""
                cooldown = int(value) if re.fullmatch(r"[0-9]{1,6}", value) else 60
                with _PAUSE_LOCK:
                    _PAUSE_UNTIL[host] = max(_PAUSE_UNTIL.get(host, 0), time.monotonic() + cooldown)
                raise OSError("rate-limited")
            # A socket inactivity timeout alone cannot bound a slow trickle of bytes.
            payload = bytearray()
            while len(payload) <= limit:
                if time.monotonic() > deadline:
                    raise OSError("network-time-budget")
                block = response.read1(min(65536, limit + 1 - len(payload)))
                if not block:
                    break
                payload.extend(block)
            if len(payload) > limit:
                connection.close()
                raise ValueError("oversized")
            if response.length:
                raise OSError("truncated-response")
            if response.status == 200:
                return bytes(payload)
            if response.status in (403, 404, 410):
                raise ValueError("object-unavailable")
            if response.status >= 500:
                raise OSError("temporarily-unavailable")
            raise ValueError("request-refused")
        except (OSError, HTTPException):
            connection.close()
            _SESSION.connection = None
            if attempt == 2:
                raise
            time.sleep(1 << attempt)


def _fetch(pmc, name, limit):
    if not PMC_ID.fullmatch(pmc) or (name not in {f"{pmc}.1.json", f"{pmc}.1.xml"} and not MEDIA.fullmatch(name)):
        raise ValueError("bad-pmc-object-key")
    return _request(PMC_HOST, f"/{pmc}.1/{name}", limit)


def _catalog(p):
    pmc = p["pmcid"]
    meta = json.loads(_fetch(pmc, f"{pmc}.1.json", 512000))
    if not isinstance(meta, dict) or meta.get("pmcid") != pmc or meta.get("version") != 1:
        raise ValueError("identity-conflict")
    # PMC can list the correct DOI before a PMID is assigned. Require one extra
    # positive identifier and never tolerate conflicting identifiers.
    shared = [k for k in ("doi", "pmid") if p.get(k) and meta.get(k)]
    if not shared or any(str(p[k]).lower() != str(meta[k]).lower() for k in shared):
        raise ValueError("identity-conflict")
    if meta.get("is_pmc_openaccess") is not True or meta.get("is_retracted") is not False or meta.get("is_manuscript"):
        raise ValueError("ineligible-metadata")
    pixels_allowed = meta.get("license_code") in {"CC BY", "CC0", "CC BY-SA"}
    prefix = f"s3://pmc-oa-opendata/{pmc}.1/"
    labels = {}
    if not isinstance(meta.get("media_urls") or [], list):
        raise ValueError("malformed-metadata")
    for url in meta.get("media_urls") or []:
        if not isinstance(url, str) or not url.startswith(prefix):
            continue
        name = url[len(prefix):].partition("?")[0]
        if (MEDIA.fullmatch(name) and not re.search(r"eqn|equation", name, re.I)
                and re.search(r"(?:fig(?:ure)?|gr|f|[._-][gi])[-_.]?\d+", name, re.I)):
            checksum = re.search(r"[?&]md5=([0-9a-fA-F]{32})(?:&|$)", url)
            labels[name] = checksum[1].lower() if checksum else ""
    # Avoid comparing two rendered resolutions of a single illustration.
    available = set(labels)
    return {n: v for n, v in labels.items() if not ("_hr." in n and n.replace("_hr.", ".") in available)}, pixels_allowed


def _metadata(p):
    labels, allowed = _catalog(p)
    if not allowed:
        raise ValueError("ineligible-metadata")
    return list(labels)


def _load_paper(p, wanted=None, names=None):
    """Download only allowlisted, revalidated public figures. Never persist pixels."""
    work, pmc = p["id"], p["pmcid"]
    figures, skipped = [], []
    label = ""
    try:
        names = _metadata(p) if names is None else names
    except (OSError, HTTPException, ValueError, TypeError) as exc:
        reason = str(exc) if type(exc) is ValueError else "metadata-unavailable"
        return [], [dict(id=work, label=label, reason=reason)]
    if wanted is not None:
        names = [name for name in names if name in wanted]
    if not names:
        return [], [dict(id=work, label=label, reason="no-eligible-figure")]
    for label in names:
        try:
            ref = dict(id=work, label=label, source=SOURCE.format(pmc))
            figures.append(Figure(ref, _fetch(pmc, label, MAX_BYTES)))
        except (OSError, HTTPException, ValueError, cv2.error) as exc:
            reason = str(exc) if type(exc) is ValueError else "image-unavailable"
            skipped.append(dict(id=work, label=label, reason=reason))
    return figures, skipped


def _comparisons(pmc):
    # Use only the caption explicitly attached to this file. Body mentions or
    # another figure's legend must not explain the match.
    try:
        raw = _fetch(pmc, f"{pmc}.1.xml", 3000000)
        if b"<!entity" in raw.lower():
            return set()
        article = ET.fromstring(raw)
    except (OSError, HTTPException, ValueError, ET.ParseError):
        return set()
    labels = set()
    for figure in article.iter("fig"):
        caption = figure.find("caption")
        if caption is None:
            continue
        text = " ".join(caption.itertext()).lower()
        if (re.search(r"qualitative comparison|visual comparison|comparison of (?:different|various)", text)
                and re.search(r"input|ground truth|reference|same (?:patient|image|case)", text)
                and re.search(r"outputs|predictions|methods|algorithms|models", text)):
            for image in figure.findall("graphic"):
                labels.add(image.get("{http://www.w3.org/1999/xlink}href", ""))
    return labels


def _contextualize(result, eligible):
    captions, findings, explained = {}, [], []
    for hit in result["matches"]:
        side = hit["left"]
        # Different outputs from the same input can legitimately look similar.
        # Always retain exact matches and pairings across different figures.
        if side == hit["right"] and hit["method"] == "region" and hit["similarity"] < .99:
            pmc = eligible[side["id"]]["pmcid"]
            if pmc not in captions:
                captions[pmc] = _comparisons(pmc)
            if side["label"] in captions[pmc]:
                explained.append(dict(**hit, reason="caption-compares-methods"))
                continue
        findings.append(hit)
    result.update(matches=findings, explained=explained)


def _eligible(archive):
    papers = archive.get("papers")
    if not papers or not isinstance(papers, list) or archive.get("totalStored", len(papers)) != len(papers):
        raise ValueError("expected complete snapshot-cli export")
    today = datetime.now(timezone.utc).date().isoformat()
    seen, eligible = set(), {}
    for p in papers:
        key = p.get("id") if isinstance(p, dict) else None
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError("missing or duplicate paper id")
        seen.add(key)
        if (PMC_ID.fullmatch(str(p.get("pmcid") or "")) and not key.lower().startswith("arxiv:")
                and (p.get("doi") or p.get("pmid")) and str(p.get("publishedAt") or "")[:10] <= today):
            eligible[key] = p
    return eligible


PROJECT_LICENSES = {"CC-BY-4.0", "CC0-1.0", "CC-BY-SA-4.0"}
PROJECT_PATH = re.compile(r"[a-z0-9-]{1,39}/[a-z0-9_.-]{1,100}", re.I)
PROJECT_IMAGE = re.compile(
    r'!\[([^\]\n]{0,200})\]\(([^ )"\n]{1,500})(?:[ \t]+"[^"]{0,200}")?\)'
    r'|<img\s+[^>]{0,500}?src=["\']([^"\']{1,500})["\'][^>]{0,500}>', re.I)
OUTCOME = re.compile(r"output|predict|result|qualitative|comparison|reconstruct|segment|validation|结果|预测", re.I)
DECOR = re.compile(r"badge|logo|avatar|banner|icon|button|shield|sponsor|architecture|workflow", re.I)
_GITHUB = threading.BoundedSemaphore(4)


def _projects(data):
    if not data:
        return {}, 0
    if __package__:
        from .integrity_repro import archive_rows
    else:
        from integrity_repro import archive_rows
    projects, seen = {}, set()
    for row in archive_rows(data, "research-signals"):
        if row.get("kind") != "github" or row.get("sourceId") != "github-public":
            continue
        key = row["id"]
        repo = row.get("fullName") or ""
        if key in seen or not isinstance(key, str) or not key.strip():
            raise ValueError("missing or duplicate project id")
        seen.add(key)
        if (row.get("license") not in PROJECT_LICENSES or not PROJECT_PATH.fullmatch(repo)
                or repo.split("/")[1] in {".", ".."} or "github:" + repo.lower() != key
                or row.get("url", "").lower() != "https://github.com/" + repo.lower()):
            continue
        projects[key] = {k: row.get(k) for k in ("id", "fullName", "url", "pushedAt", "license")}
    return projects, len(seen)


def _project_paths(repo, text):
    """Extract same-repository result figures. Ignore rendered links, badges and other hosts."""
    paths = []
    for m in PROJECT_IMAGE.finditer(text):
        src = m[2] or m[3]
        before = text[max(0, m.start() - 120):m.start()]
        if DECOR.search(m[0]) or not OUTCOME.search(before + m[0]):
            continue
        absolute = re.fullmatch(r"https://(?:raw\.githubusercontent\.com/|github\.com/)"
                                + re.escape(repo) + r"/(?:(?:blob|raw)/)?(HEAD|main|master)/(.+)", src, re.I)
        if absolute:
            branch, path = absolute.groups()
        else:
            branch, path = "HEAD", src.removeprefix("./")
        if (len(path) > 240 or not MEDIA.fullmatch(path.split("/")[-1]) or
                any(not re.fullmatch(r"[a-zA-Z0-9_.-]+", s) or s in {".", ".."} for s in path.split("/"))):
            continue
        label = f"{branch}/{path}"
        if label not in paths:
            paths.append(label)
    return paths


def _load_project(p, wanted=None):
    figures, skipped = [], []
    repo = p["fullName"]
    with _GITHUB:
        try:
            md = _request(RAW_HOST, f"/{repo}/HEAD/README.md", 512000)
            labels = _project_paths(repo, md.decode("utf-8", "replace"))
        except (OSError, HTTPException, ValueError) as exc:
            reason = str(exc) if type(exc) is ValueError else "metadata-unavailable"
            return [], [dict(id=p["id"], label="", reason=reason)]
        for label in labels:
            if wanted is not None and label not in wanted:
                continue
            try:
                ref = dict(id=p["id"], label=label, source=p["url"])
                figures.append(Figure(ref, _request(RAW_HOST, f"/{repo}/{label}", MAX_BYTES)))
            except (OSError, HTTPException, ValueError, cv2.error) as exc:
                reason = str(exc) if type(exc) is ValueError else "image-unavailable"
                skipped.append(dict(id=p["id"], label=label, reason=reason))
    if not (figures or skipped):
        skipped.append(dict(id=p["id"], label="", reason="no-eligible-figure"))
    return figures, skipped


def _scan_one(p, *, catalog_only=False):
    files = {}
    if p.get("fullName"):
        figures, skipped = _load_project(p)
    else:
        try:
            names, allowed = _catalog(p)
            files = {n: d for n, d in names.items() if d}
            if not allowed:
                raise ValueError("ineligible-metadata")
            if catalog_only and names:
                raise ValueError("awaiting-pixels")
            figures, skipped = _load_paper(p, names=list(names))
        except (OSError, HTTPException, ValueError, TypeError) as exc:
            reason = str(exc) if type(exc) is ValueError else "metadata-unavailable"
            figures, skipped = [], [dict(id=p["id"], label="", reason=reason)]
    result = _summary(figures, skipped)
    result["files"] = files
    if p.get("pmcid"):
        _contextualize(result, {p["id"]: p})
    result["id"] = p["id"]
    result["index"] = [
        dict(id=p["id"], pmcid=p.get("pmcid", ""), label=f.ref["label"],
             phash=f"{f.views[0][0]:064x}", views=[f"{v:064x}" for v, *_ in f.views[1:]])
        for f in figures]
    return result


def _candidate_pairs(index, fresh):
    """Probe every indexed work in all eight orientations. Never trust a hash as evidence."""
    if not index:
        return
    base = np.frombuffer(bytes.fromhex("".join(x["phash"] for x in index)), dtype=np.uint64).reshape(-1, 4)
    for i, entry in enumerate(index):
        if entry["id"] not in fresh:
            continue
        for view in (entry["phash"], *entry.get("views", [])):
            target = np.frombuffer(bytes.fromhex(view), dtype=np.uint64)
            for j in np.flatnonzero(np.bitwise_count(base ^ target).sum(axis=1) <= 24):
                other = index[j]
                if entry["id"] == other["id"]:
                    continue
                yield (entry["id"], entry["label"]), (other["id"], other["label"])


def _verify(eligible, pair):
    figures = []
    for key, label in pair:
        row = eligible[key]
        loader = _load_project if row.get("fullName") else _load_paper
        found, missing = loader(row, {label})
        if not found:
            return None, missing
        figures.append(found[0])
    a, b = figures
    if hit := _compare(a, b):
        return dict(left=a.ref, right=b.ref, **hit), []
    return None, []


def _source_key(row):
    fields = ("pmcid", "doi", "pmid", "fullName", "license", "pushedAt")
    source = json.dumps([row.get(k) for k in fields], separators=(",", ":"))
    return hashlib.sha256(source.encode()).hexdigest()[:24]


def _check_snapshot(data, papers):
    """Bind the evidence to the actual sources, not an unrelated snapshot with the same size."""
    if data is None or not (data / "papers.json").is_file():
        return
    if __package__:
        from .integrity_repro import archive_rows
    else:
        from integrity_repro import archive_rows
    fields = ("pmcid", "doi", "pmid", "publishedAt")
    by_id = {p["id"]: tuple(p.get(k) for k in fields) for p in papers}
    for row in archive_rows(data, "papers"):
        if by_id.pop(row["id"], None) != tuple(row.get(k) for k in fields):
            raise ValueError("paper source differs from the supplied snapshot")
    if by_id:
        raise ValueError("paper source omits records from the supplied snapshot")


def _source_hashes(data):
    if not data:
        return {}
    files = {"papers": data / "papers.json", "signals": data / "research-signals.json"}
    return {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in files.items() if p.is_file()}


def _validate_previous(previous, today):
    if previous and (previous.get("schema") != SCHEMA or
                     previous.get("checked") != len(previous.get("index", []))):
        raise ValueError("unexpected previous image cache schema or incomplete index")
    records = previous.get("records", [])
    index = previous.get("index", [])
    counts = Counter(e["id"] for e in index)
    if (len(records) != len(counts) or len({r["id"] for r in records}) != len(records) or
            any(r["figures"] != counts[r["id"]] or r["checked"] > today for r in records)
            or any(not re.fullmatch("[0-9a-f]{64}", e.get("phash", "")) for e in index)
            or len({(e["id"], e["label"]) for e in index}) != len(index)
            or any(s.get("checked", "") > today for s in previous.get("status", {}).values())):
        raise ValueError("inconsistent or future-dated image evidence")


def _digest_pairs(status):
    # Public object checksums are lookup keys only. Do not feed these to the risk scorer.
    lookup, pairs = {}, []
    for key, item in status.items():
        for label, digest in item.get("files", {}).items():
            if not re.fullmatch("[0-9a-f]{32}", digest):
                raise ValueError("invalid file digest")
            bucket = lookup.setdefault(digest, [])
            ref = dict(id=key, label=label)
            pairs.extend(dict(left=other, right=ref) for other in bucket)
            bucket.append(ref)
    return pairs


def _coverage(status, eligible, totals):
    summary = {}
    for kind in ("papers", "projects"):
        group = [status[key] for key, row in eligible.items()
                 if bool(row.get("fullName")) == (kind == "projects")]
        counts = Counter(s["state"] for s in group)
        total = totals.get(kind, len(group))
        summary[kind] = dict(
            total=total, eligible=len(group), missing=total - len(group),
            checked=counts["checked"] + counts["partial"], partial=counts["partial"],
            figures=sum(s["figures"] for s in group),
            unavailable=counts["unavailable"], failed=counts["failed"], pending=counts["pending"],
            digestOnly=counts["digestOnly"], digestRecords=sum(bool(s.get("files")) for s in group),
            digests=sum(len(s.get("files", {})) for s in group),
        )
    return summary


RETRYABLE = {"metadata-unavailable", "image-unavailable", "request-refused", "malformed-metadata"}


def _status(row, item, today):
    reasons = [s["reason"] for s in item["skipped"]]
    reason = next((x for x in reasons if x in RETRYABLE), reasons[0] if reasons else "analyzed")
    if item["checked"]:
        state = "partial" if reasons else "checked"
    elif reason == "awaiting-pixels":
        state = "digestOnly" if item.get("files") else "pending"
    elif reason in RETRYABLE or reason == "identity-conflict":
        state = "failed"
    else:
        state = "unavailable"
    return dict(state=state, reason=reason, checked=today, figures=item["checked"],
                sourceKey=_source_key(row), files=item.get("files", {}))


def _merge(eligible, previous, rows, totals, stamp, hashes, pool=None):
    today = stamp[:10]
    _validate_previous(previous, today)
    prior_status = previous.get("status", {})
    unchanged = {k for k, row in eligible.items()
                 if k not in prior_status or prior_status[k].get("sourceKey") == _source_key(row)}
    unchanged.difference_update(e["id"] for e in previous.get("index", [])
                                if e["id"] in eligible and e.get("pmcid") != eligible[e["id"]].get("pmcid", ""))
    kept = {r["id"]: r for r in previous.get("records", []) if r["id"] in unchanged}
    status = {}
    for key, row in eligible.items():
        if key in unchanged and key in prior_status:
            status[key] = prior_status[key]
        elif key in kept:
            status[key] = dict(state="partial", reason="legacy-cache", checked=kept[key]["checked"],
                               figures=kept[key]["figures"], sourceKey=_source_key(row))
        else:
            status[key] = dict(state="pending", reason="not-attempted", figures=0, sourceKey=_source_key(row))
    attempts = {k: stamp0 for k, stamp0 in previous.get("attempts", {}).items() if k in unchanged}
    refreshed, skipped = {}, []
    for r in rows:
        k = r["id"]
        attempts[k] = stamp
        skipped.extend(r["skipped"])
        item = _status(eligible[k], r, today)
        if k in kept and item["reason"] == "awaiting-pixels":
            status[k] = dict(status[k], files=item["files"])
            continue
        if k in kept and item["reason"] in RETRYABLE:
            # Failed refreshes do not overwrite the original successful observation date.
            status[k] = dict(status[k], state="partial", reason=item["reason"])
            skipped.append(dict(id=k, label="", reason="partial-refresh-retained"))
            continue
        status[k] = item
        refreshed[k] = r
        kept.pop(k, None)
    result = dict(schema=SCHEMA, status=status, attempts=attempts, skipped=skipped, updated=stamp,
                  attempted=len(rows), eligible=len(eligible), sourceHashes=hashes)
    index = [e for e in previous.get("index", []) if e["id"] in kept]
    result["records"] = [*kept.values(), *(record for r in refreshed.values() for record in r["records"])]
    for category in ("matches", "explained"):
        result[category] = [m for m in previous.get(category, [])
                            if m["left"]["id"] in kept and m["right"]["id"] in kept]
        result[category].extend(m for r in refreshed.values() for m in r.get(category, []))
    result["scanned"] = sum(r["checked"] for r in refreshed.values())
    index.extend(e for r in refreshed.values() for e in r["index"])
    candidates = {}
    for pair in _candidate_pairs(index, refreshed):
        candidates.setdefault(frozenset(pair), pair)
    if candidates and pool is None:
        raise ValueError("pixel verification required for new candidates")
    if candidates:
        for pair, (match, misses) in zip(candidates.values(), pool.map(
                lambda p: _verify(eligible, p), candidates.values())):
            if match:
                result["matches"].append(match)
            skipped.extend(misses)
            if any(m["reason"] in RETRYABLE for m in misses):
                key = pair[0][0]
                status[key] = dict(status[key], state="partial", reason="image-unavailable")
    result["index"] = [{k: v for k, v in e.items() if k != "views"} for e in index]
    result["checked"] = len(index)
    result["digestMatches"] = _digest_pairs(status)
    result["summary"] = dict(_coverage(status, eligible, totals), digestPairs=len(result["digestMatches"]),
                             pairs=len(result["matches"]), explained=len(result["explained"]))
    return result


def _queue(eligible, previous, maximum, priority, new_only, day):
    attempts, status = previous.get("attempts", {}), previous.get("status", {})
    # A PMC correction can replace images without changing the article identifier.
    # Leave a 15-day margin before the gate's 90-day evidence cutoff.
    refresh_before = (date.fromisoformat(day) - timedelta(days=75)).isoformat()
    def rank(k):
        s = status.get(k, {})
        if k in priority:
            return 0
        if not s or s.get("sourceKey") != _source_key(eligible[k]) or s.get("state") == "pending":
            return 1
        if s.get("state") == "digestOnly" or s.get("reason") == "legacy-cache":
            return 2
        if s.get("reason") in RETRYABLE:
            if maximum is None:
                return 1
            if attempts.get(k, "")[:10] < day:
                return 3
        elif (eligible[k].get("pmcid") and s.get("state") in ("checked", "partial")
              and s.get("checked") and s["checked"] <= refresh_before):
            return 3
        return 4
    ordered = sorted(eligible, key=lambda k: (rank(k), attempts.get(k, ""),
                     eligible[k].get("scope") != "core", k))
    if new_only:
        # All new/changed sources bypass the old backlog budget, including explicit priority IDs.
        urgent = [k for k in ordered if rank(k) <= 1]
        backlog = [k for k in ordered if 2 <= rank(k) <= 3]
        return urgent + backlog[:maximum]
    return ordered[:maximum]


def scan_archive(eligible, previous, maximum=None, *, totals=None, hashes=None, workers=8,
                 new_only=False, offline=False, priority=(), checkpoint=None, catalog_only=False):
    if (maximum is not None and maximum < 0) or not 1 <= workers <= 24:
        raise ValueError("use a nonnegative work budget and 1–24 workers")
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _validate_previous(previous, stamp[:10])
    selected = [] if offline else _queue(eligible, previous, maximum, set(priority), new_only, stamp[:10])
    result = _merge(eligible, previous, [], totals or {}, stamp, hashes or {})
    attempted = scanned = 0
    skipped = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for start in range(0, len(selected), 64):
            batch = selected[start:start + 64]
            rows = list(pool.map(lambda k: _scan_one(eligible[k], catalog_only=catalog_only), batch))
            result = _merge(eligible, result, rows, totals or {}, stamp, hashes or {}, pool)
            attempted += len(rows)
            scanned += result["scanned"]
            skipped.extend(result["skipped"])
            result.update(attempted=attempted, scanned=scanned, skipped=skipped)
            if checkpoint and attempted < len(selected):
                _write(checkpoint, result)
    return result


def _write(path, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False)
    try:
        with temp:
            json.dump(result, temp, separators=(",", ":"), ensure_ascii=False)
            temp.write("\n")
        Path(temp.name).replace(path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def _priority(path):
    if not path:
        return set()
    content = path.read_text(encoding="utf-8").strip()
    ids = json.loads(content) if content.startswith("[") else content.splitlines()
    if not all(isinstance(key, str) and key.strip() for key in ids):
        raise ValueError("expected a list of work IDs")
    return set(ids)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", nargs="?", type=Path)
    parser.add_argument("--papers", type=Path, help="snapshot-cli export JSON")
    parser.add_argument("--data", type=Path, help="directory containing verified archive shards")
    parser.add_argument("--previous", type=Path, help="prior image evidence cache")
    parser.add_argument("--priority", type=Path, help="IDs as a JSON array or one ID per line")
    parser.add_argument("--new-only", action="store_true", help="all new or changed sources, then outstanding work")
    parser.add_argument("--all", action="store_true", help="no work budget unless --max-papers is specified")
    parser.add_argument("--offline", action="store_true", help="reconcile cached observations only")
    parser.add_argument("--catalog-only", action="store_true", help="compare all public PMC checksums before pixel retrieval")
    parser.add_argument("--max-papers", type=int)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    if bool(args.papers) == bool(args.manifest) or (args.previous and args.manifest):
        parser.error("choose a local manifest or --papers with optional --previous")
    if args.output and args.output.resolve() == (args.papers or args.manifest).resolve():
        parser.error("cannot overwrite a source snapshot or manifest")
    cv2.setNumThreads(1)
    if args.papers:
        hashes = _source_hashes(args.data)
        with args.papers.open(encoding="utf-8") as source:
            archive = json.load(source)
        papers = _eligible(archive)
        total = len(archive["papers"])
        _check_snapshot(args.data, archive["papers"])
        del archive
        projects, n = _projects(args.data)
        if set(projects) & set(papers):
            raise ValueError("paper and project IDs must be distinct")
        prior = json.loads(args.previous.read_text()) if args.previous and args.previous.exists() else {}
        maximum = args.max_papers if args.all or args.max_papers is not None else 8
        result = scan_archive({**papers, **projects}, prior, maximum, totals=dict(papers=total, projects=n),
                              hashes=hashes, workers=args.workers, new_only=args.new_only,
                              priority=_priority(args.priority), offline=args.offline, checkpoint=args.output,
                              catalog_only=args.catalog_only)
        if hashes != _source_hashes(args.data):
            raise ValueError("archive manifests changed during image checks")
    else:
        result = scan_images(json.loads(args.manifest.read_text()), args.manifest.parent)
    if args.output:
        _write(args.output, result)
        print(f'{result["checked"]} indexed figures, {len(result["matches"])} pairs for review')
        if "summary" in result:
            print(json.dumps(result["summary"]))
    else:
        print(json.dumps(result, separators=(",", ":"), ensure_ascii=False))


if __name__ == "__main__":
    main()
