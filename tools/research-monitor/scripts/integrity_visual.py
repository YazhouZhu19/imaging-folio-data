"""Offline-first follow-up for the image evidence archive.

Use the existing scanner for discovery and first-pass pixel evidence. Compare all
active indexed works here, then re-read candidate originals for localized checks.
No finding establishes intent. Never download a URL supplied by the archive.
"""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
from http.client import HTTPException, HTTPSConnection
import itertools
import json
from pathlib import Path
import re
import tempfile
import time
import xml.etree.ElementTree as ET

if __package__:
    from . import integrity_images as im
    from .integrity_repro import archive_rows, check_text
    from .deep_figure_checks import original_label
else:
    import integrity_images as im
    from integrity_repro import archive_rows, check_text
    from deep_figure_checks import original_label

cv, np = im.cv2, im.np
SCHEMA = "folio-visual-1"
RULES = ("image-manipulation", "image-reuse", "image-result")


def read(path, default=None):
    return json.loads(path.read_bytes()) if path and path.exists() else default


def fingerprint(row):
    parts = [row.get(k) for k in ("title", "version", "originalAbstract", "abstract", "summary",
                                  "readmeExcerpt", "pushedAt", "doi", "pmid")]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def archive(data, label):
    if label != "papers":
        yield from archive_rows(data, label)
        return
    # A v3 compact paper with flag 1 shares both abstracts. Restore the field
    # before comparing the exact review fingerprint used in integrity-policy.ts.
    manifest = read(data / "papers.json")
    count = 0
    for shard in manifest["shards"]:
        src = (data / shard["path"]).resolve()
        if src.parent != (data / label).resolve():
            raise ValueError("Unexpected shard location")
        body = src.read_bytes()
        if hashlib.sha256(body).hexdigest() != shard["sha256"]:
            raise ValueError("Paper shard changed")
        items = json.loads(body)
        if len(items) != shard["count"]:
            raise ValueError("Incomplete paper shard")
        for item in items:
            count += 1
            if isinstance(item, list):
                flag, item = item
                if flag not in (0, 1):
                    raise ValueError("Unsupported archive flag")
                if flag:
                    item["originalAbstract"] = item["abstract"]
            yield item
    if count != manifest["totalStored"]:
        raise ValueError("Incomplete paper archive")


def active(data):
    """Read and verify the current sharded snapshots. Reduce rows before retaining them."""
    result = {}
    for label in ("papers", "research-signals"):
        for item in archive(data, label):
            if label == "research-signals" and (item.get("kind") != "github"
                                                or item.get("sourceId") != "github-public"):
                continue
            key = item["id"]
            if key in result:
                raise ValueError("Duplicate record in source archive")
            row = {k: item[k] for k in ("doi", "pmid", "pmcid", "fullName", "pushedAt", "license", "url")
                   if k in item}
            row["kind"] = "paper" if label == "papers" else "github"
            row["id"] = key
            row["revision"] = fingerprint(item)
            result[key] = row
    return result


def current(rows, ledger):
    valid, index = {}, {}
    for key, s in ledger.get("status", {}).items():
        if key in rows and s.get("sourceKey") == im._source_key(rows[key]):
            valid[key] = s
    for x in ledger.get("index", []):
        k = x["id"]
        if (k not in valid or x["pmcid"] != rows[k].get("pmcid", "")
                or not re.fullmatch("[a-f0-9]{64}", x["phash"])):
            continue
        ref = k, x["label"]
        if ref in index:
            raise ValueError("Duplicate figure in evidence index")
        index[ref] = x["phash"]
    return valid, index


def geometric_candidates(index):
    """All unordered pairs, including eight approximate DCT rotations/reflections.

    Sign changes and transposition commute with a 2D DCT. Sign inversion of a
    median-thresholded bit is approximate, so this only nominates comparisons.
    """
    if not index:
        return
    refs = list(index)
    raw = np.frombuffer(bytes.fromhex("".join(index.values())), np.uint8)
    dct = np.unpackbits(raw).reshape(-1, 16, 16)
    base = raw.view(np.uint64).reshape(-1, 4)
    y, x = np.indices((16, 16))
    found = set()
    for switch, flip_x, flip_y in itertools.product((0, 1), repeat=3):
        mask = ((x * flip_x + y * flip_y) % 2).astype(np.uint8)
        transformed = (dct.transpose(0, 2, 1) if switch else dct) ^ mask
        query = np.packbits(transformed, axis=-1).reshape(-1, 32).view(np.uint64)
        # 256 bits, median-thresholded. The verification step requires real pixels.
        for i, probe in enumerate(query[:-1]):
            distance = np.bitwise_count(base[i + 1:] ^ probe).sum(axis=1, dtype=np.uint16)
            for j in np.flatnonzero(distance <= 32):
                pair = refs[i], refs[int(j) + i + 1]
                if pair not in found:
                    found.add(pair)
                    yield pair


def pair_of(match):
    return tuple((match[k]["id"], match[k]["label"]) for k in ("left", "right"))


def candidates(ledger, valid, index):
    hits = {}
    for match in ledger.get("matches", []) + ledger.get("explained", []):
        left, right = pair_of(match)
        if left in index and right in index:
            hits[tuple(sorted((left, right)))] = match
    for x in im._digest_pairs(valid):
        hits.setdefault(tuple(sorted(pair_of(x))), {"method": "digest"})
    for pair in geometric_candidates(index):
        hits.setdefault(tuple(sorted(pair)), {"method": "fingerprint"})
    return hits


def project_images(folder, row, labels):
    """Validate locally retained project evidence against Git blob IDs."""
    if not folder:
        return []
    found = []
    for meta in folder.glob("*/meta.json"):
        if (read(meta).get("full_name") or "").lower() != row["fullName"].lower():
            continue
        hashes = {entry["path"]: entry["sha"] for entry in
                  read(meta.parent / "tree.json", {}).get("tree", []) if entry.get("type") == "blob"}
        base = (meta.parent / "checked").resolve()
        if not base.is_relative_to(folder.resolve()):
            continue
        for name in sorted(labels):
            path = name.removeprefix("HEAD/")
            file = (base / path).resolve()
            if (path not in hashes or not file.is_relative_to(base) or not file.is_file()
                    or file.stat().st_size > im.MAX_BYTES):
                continue
            body = file.read_bytes()
            blob = b"blob " + str(len(body)).encode() + bytes([0]) + body
            if hashlib.sha1(blob, usedforsecurity=False).hexdigest() != hashes[path]:
                continue
            try:
                found.append(im.Figure(dict(id=row["id"], label=name, source=row["url"]), body))
            except (ValueError, cv.error):
                continue
    return found


def load_figures(row, labels, status, index, offline=False, cache=None, metadata=None, projects=None):
    """Return only originals associated with the indexed source and approved license."""
    key = row["id"]
    if row["kind"] == "github":
        repo = row.get("fullName") or ""
        if (not im.PROJECT_PATH.fullmatch(repo) or row.get("license") not in im.PROJECT_LICENSES
                or "github:" + repo.lower() != key or row.get("url", "").lower() != "https://github.com/" + repo.lower()):
            return {}
        figures = project_images(projects, row, labels)
        missing = set(labels) - {f.ref["label"] for f in figures}
        if missing and not offline:
            fetched, _ = im._load_project(row, missing)
            figures.extend(fetched)
        return {f.ref["label"]: f for f in figures
                if index.get((key, f.ref["label"])) == f"{im._phash(f.gray):064x}"}
    pmc = row["pmcid"]
    if not im.PMC_ID.fullmatch(pmc) or status.get("reason") in {"ineligible-metadata", "identity-conflict"}:
        return {}
    try:
        catalog = read(metadata / (pmc + ".json")) if metadata else None
        if catalog is None:
            if offline:
                return {}
            catalog = json.loads(im._fetch(pmc, pmc + ".1.json", 512000))
        if __package__:
            from .deep_figure_checks import authorize
        else:
            from deep_figure_checks import authorize
        allowed = authorize(row, pmc, catalog)
    except (ValueError, KeyError, OSError, HTTPException):
        return {}
    result = {}
    for name in sorted(labels):
        if name not in allowed or allowed[name] != status["files"].get(name):
            continue
        try:
            file = cache / pmc / name if cache else None
            if file and file.is_file() and file.stat().st_size <= im.MAX_BYTES:
                body = file.read_bytes()
            elif offline:
                continue
            else:
                body = im._fetch(pmc, name, im.MAX_BYTES)
            if hashlib.md5(body, usedforsecurity=False).hexdigest() != allowed[name]:
                continue
            ref = dict(id=key, label=name, source=im.SOURCE.format(pmc))
            fig = im.Figure(ref, body)
            previous = index.get((key, name))
            if previous and (int(previous, 16) ^ im._phash(fig.gray)).bit_count() > 4:
                continue
            result[name] = fig
        except (OSError, ValueError, HTTPException, cv.error):
            continue
    return result


def collect(hits, rows, valid, index, *, offline=False, cache=None, metadata=None, projects=None, workers=8):
    wanted = defaultdict(set)
    for key, name in set(itertools.chain.from_iterable(hits)):
        wanted[key].add(name)

    def work(item):
        k, names = item
        return k, load_figures(rows[k], names, valid[k], index, offline, cache, metadata, projects)

    loaded = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for key, found in pool.map(work, sorted(wanted.items())):
            loaded.update({(key, name): fig for name, fig in found.items()})
    return loaded


def cloned_texture(gray):
    """Independent copy-move test. Require many separated, identical textured patches.

    Exact windows are deliberately conservative. JPEG recompression can erase
    the signal. Do not interpret matching rows of a montage or text as a splice.
    """
    points = cv.goodFeaturesToTrack(gray, 1200, .008, 9, blockSize=5)
    if points is None:
        return None
    by_block, shifts = {}, defaultdict(list)
    for px, py in np.rint(points.reshape(-1, 2)).astype(int):
        x, y = int(px), int(py)
        if x < 9 or y < 9 or x >= gray.shape[1]-9 or y >= gray.shape[0]-9:
            continue
        block = gray[y-8:y+8, x-8:x+8]
        token = block.tobytes()
        if token not in by_block:
            by_block[token] = x, y
            continue
        ox, oy = by_block[token]
        dx, dy = x-ox, y-oy
        if min(abs(dx), abs(dy)) < 12 or max(abs(dx), abs(dy)) < 45:
            continue
        if (np.unique(block).size < 60 or block.std() < 13 or
                np.mean((block < 8) | (block > 247)) > .20):
            continue
        shifts[dx, dy].append((x, y))
    for shift, group in sorted(shifts.items(), key=lambda x: -len(x[1])):
        if len(group) < 9:
            break
        hull = cv.convexHull(np.int32(group))
        if cv.contourArea(hull) >= 900:
            return {"blocks": len(group), "displacement": list(shift)}
    return None


def caption_context(row, xml):
    pmc = row.get("pmcid") or ""
    if not xml or not im.PMC_ID.fullmatch(pmc):
        return None
    path = xml / (pmc + ".xml")
    if not path.is_file() or path.stat().st_size > 16_000_000:
        return None
    try:
        body = path.read_bytes()
        if b"<!entity" in body.lower():
            return None
        root = ET.fromstring(body)
    except (ET.ParseError, OSError):
        return None
    def clean(node):
        return " ".join("".join(node.itertext()).split()) if node is not None else ""
    ids = {x.get("pub-id-type"): clean(x) for x in root.findall("./front/article-meta/article-id")}
    if not any(ids.get(k, "").removeprefix("PMC") == pmc[3:] for k in ("pmc", "pmcid")):
        return None
    common = [k for k in ("pmid", "doi") if row.get(k) and ids.get(k)]
    if not common or any(str(row[k]).lower() != ids[k].lower() for k in common):
        return None
    captions, result, counters = {}, [], Counter()
    for f in root.iter("fig"):
        label = clean(f.find("label")).rstrip(".")[:60]
        caption = clean(f.find("caption"))
        if not caption:
            continue
        counters["captions"] += 1
        check_text(caption, counters, lambda _, severity, detail:
                   result.append(label + ". " + detail) if severity == "strong" or "implies binary" in detail else None)
        for asset in f.iter("graphic"):
            name = asset.get("{http://www.w3.org/1999/xlink}href", "")
            captions[name] = (label, caption)
    return dict(captions=captions, results=result, counts=dict(counters))


def verify(hits, figures):
    # A checksum or DCT hit alone must never turn into a publication finding.
    results, clones = {}, {}
    for ref, fig in figures.items():
        if signal := cloned_texture(fig.gray):
            clones[ref] = signal
    for pair in hits:
        if not all(ref in figures for ref in pair):
            continue
        a, b = (figures[x] for x in pair)
        results[pair] = im._compare(a, b)
    return results, clones


def row_url(row):
    if row["kind"] == "github":
        return "https://github.com/" + row["fullName"]
    if im.PMC_ID.fullmatch(row.get("pmcid") or ""):
        return im.SOURCE.format(row["pmcid"])
    return "https://doi.org/" + (row.get("doi") or "")


# Only explicit unresolved concerns from the version-matched review, never the
# review status by itself. A paper can remain in review for unrelated reasons.
def manual_result(review):
    if review.get("outcome") != "review":
        return None
    message = review.get("figures", "")
    if re.search(r"verify (?:model labels|axis and class labels)|check the predictions|"
                 r"misplaced Figure|chart labels Dice", message, re.I):
        return "image-result"
    if re.search(r"duplicate dataset entries|check the different specimen descriptions", message, re.I):
        return "image-reuse"
    return None


def assess(pair, hit, captions, reviewed):
    """Separate editorial/context signals from plausible duplicate controls."""
    (a, x), (b, y) = pair
    if not hit or x != y and a == b and original_label(x) == original_label(y):
        return None
    score = hit["similarity"]
    if a != b:
        if hit["method"] == "exact" or score >= .995 and hit["method"] == "near":
            return "image-reuse", f"The result file {x} matches {y} in {b}. Verify shared provenance."
        return None
    if reviewed:
        return None
    lx, cx = captions.get(original_label(x), (x, ""))
    ly, cy = captions.get(original_label(y), (y, ""))
    notes = cx + " " + cy
    if re.search(r"same (?:patient|case|image|slice|field)|overlay|annotat|magnif|schematic|"
                 r"registration|illustrati|manual and|reference and|ground.truth|original and|"
                 r"reconstruct|workflow|comparison of (?:different|various)", notes, re.I):
        return None
    if hit.get("mirrored") and score >= .99 and hit.get("inliers", 99) >= 24:
        return "image-manipulation", f"{lx} and {ly} align after reflection ({score:.3f}). Check orientation."
    if x != y and cx and cy and cx != cy and score >= .995 and hit["method"] in ("near", "exact"):
        if re.search(r"heatmap|performance|model|confusion matrix|accuracy|survival", notes, re.I):
            return "image-result", f"{lx} and {ly} have different legends and nearly identical graphics ({score:.4f}). Check the plotted values."
        if hit["method"] == "exact":
            return "image-reuse", f"{lx} and {ly} show identical decoded pixels under different captions. Verify source identity."
    return None


def publisher_headers(doi, name):
    """Metadata only. Accept the Springer Nature CDN and its numbered figure path."""
    article = re.fullmatch(r"10\.1186/s(\d{5})-\d{3}-\d{5}-[a-z0-9]", doi)
    figure = re.fullmatch(r"(\d{5})_\d{4}_\d+_Fig\d+_HTML\.webp", name)
    if not (article and figure and article[1] == figure[1]):
        return None
    path = ("/full/springer-static/image/art%3A" + doi.replace("/", "%2F")
            + "/MediaObjects/" + name[:-5] + ".png")
    connection = HTTPSConnection("media.springernature.com", timeout=10)
    try:
        connection.request("HEAD", path, headers={"User-Agent": "ImagingFolio/1.0 (metadata review)"})
        response = connection.getresponse()
        tag = (response.getheader("ETag") or "").strip('"')
        length = int(response.getheader("Content-Length") or 0)
        if (response.status == 200 and response.getheader("Content-Type") == "image/png"
                and re.fullmatch("[0-9a-f]{32}", tag) and length >= 10000):
            return dict(etag=tag, length=length)
    except (OSError, HTTPException, ValueError):
        return None
    finally:
        connection.close()
    return None


def duplicate_metadata(pair, row, captions, offline=False):
    """A catalog checksum alone cannot identify a disputed result."""
    (a, x), (b, y) = pair
    if a != b or x == y or offline or x not in captions or y not in captions:
        return None
    lx, cx = captions[x]
    ly, cy = captions[y]
    if (not lx or not ly or lx == ly or cx == cy or
            re.search(r"same |reproduc|illustration|schematic|overlay|adapted from", cx + " " + cy, re.I)):
        return None
    if not re.search(r"comparison|linear fit|heatmap|accuracy|correlation|results?", cx + " " + cy, re.I):
        return None
    doi = row.get("doi") or ""
    left = publisher_headers(doi, x)
    if not left or left != publisher_headers(doi, y):
        return None
    return dict(**left, left=lx, right=ly)


def revision(row, status, entries, review):
    content = [row["revision"], im._source_key(row), status, entries, review]
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def pixel_key(row, status, label, phash):
    # Bind results to this specific record revision AND this numbered asset.
    fields = ["copy-move-1", row["id"], row["revision"], status["sourceKey"], label,
              status.get("files", {}).get(label), phash]
    return hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()


def scan_archive(path, rows, valid, index, *, workers=8, offline=False, metadata=None,
                 cache=None, projects=None, seconds=0):
    """Resume every unfinished indexed asset. No raster crosses the worker boundary."""
    start = time.monotonic()
    hashes = {ref: pixel_key(rows[ref[0]], valid[ref[0]], ref[1], value)
              for ref, value in index.items()}
    by_hash = {v: k for k, v in hashes.items()}
    finished = {}
    today = datetime.now(timezone.utc).date().isoformat()
    if path.exists():
        with path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    # A cancelled run may leave a truncated final line.
                    continue
                if (entry.get("key") in by_hash and re.fullmatch("[0-9a-f]{64}", entry.get("pixels", ""))
                        and re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry.get("checked", ""))
                        and entry["checked"] <= today and "clone" in entry):
                    finished[by_hash[entry["key"]]] = entry
    wanted = defaultdict(list)
    for ref in sorted(index):
        if ref not in finished:
            wanted[ref[0]].append(ref[1])
    print("Pixel scan", len(finished), "cached of", len(index), "eligible", flush=True)
    def run(k):
        if seconds and time.monotonic() - start >= seconds:
            return {}, 0
        checked = {}
        try:
            result = load_figures(rows[k], wanted[k], valid[k], index, offline, cache, metadata, projects)
            for name, fig in result.items():
                ref = k, name
                checked[ref] = dict(key=hashes[ref], pixels=fig.digest,
                                    checked=datetime.now(timezone.utc).date().isoformat(),
                                    clone=cloned_texture(fig.gray))
        except (OSError, HTTPException, ValueError, cv.error):
            pass
        return checked, len(wanted[k])
    path.parent.mkdir(parents=True, exist_ok=True)
    attempted = 0
    started = len(finished)
    # Rewrite verified entries to prune obsolete revisions, then append per source.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        for ref in sorted(finished):
            tmp.write(json.dumps(finished[ref], separators=(",", ":")) + "\n")
    Path(tmp.name).replace(path)
    next_log = 25
    with path.open("a", encoding="utf-8") as out, ThreadPoolExecutor(max_workers=workers) as pool:
        for task in as_completed(pool.submit(run, k) for k in wanted):
            result, n = task.result()
            attempted += n
            for ref, entry in result.items():
                out.write(json.dumps(entry, separators=(",", ":")) + "\n")
                finished[ref] = entry
            out.flush()
            if attempted >= next_log:
                print("Pixel progress", attempted, "attempted,", len(finished)-started, "verified in",
                      round(time.monotonic()-start, 1), "seconds", flush=True)
                next_log = max(100, next_log//100 * 100 + 100)
    return finished


def audit(data, xml=None, previous=None, pixel_cache=None, pixel_seconds=0, **options):
    today = datetime.now(timezone.utc).date().isoformat()
    if not previous or previous.get("schema") != SCHEMA or previous.get("checked", "") > today:
        previous = {}
    rows = active(data)
    ledger = read(data / "integrity/images.json", {})
    valid, index = current(rows, ledger)
    reviews = {r["id"]: r for r in read(data / "integrity/deep-reviews.json", [])
               if r["id"] in rows and rows[r["id"]]["revision"] == r["fingerprint"]}
    by_id = defaultdict(list)
    for (k, label), value in index.items():
        by_id[k].append((label, value))
    print(len(rows), "active records,", len(index), "indexed assets", flush=True)
    measurements = (scan_archive(pixel_cache, rows, valid, index, seconds=pixel_seconds, **options)
                    if pixel_cache else {})
    hits = candidates(ledger, valid, index)
    tracked = set(valid) | set(reviews) | {k for k, row in rows.items() if row.get("pmcid")}
    versions = {k: revision(rows[k], valid.get(k), by_id[k], reviews.get(k)) for k in sorted(tracked)}
    same = {k for k in versions if previous.get("versions", {}).get(k) == versions[k]}
    old = {tuple(map(tuple, x["pair"])): x for x in previous.get("pairs", [])}
    fresh = {p for p in hits if not all(k in same for k, _ in p) or not old.get(p, {}).get("verified")}
    print(len(hits), "candidates,", len(fresh), "to verify", flush=True)
    figures = collect(fresh, rows, valid, index, **options)
    checks, clones = verify(fresh, figures)
    seen = set(figures) | set(measurements)
    clones.update({ref: r["clone"] for ref, r in measurements.items() if r["clone"]})
    outputs, records = {}, {}
    candidate_ids = {k for p in hits for k, _ in p} | {k for k, _ in clones}
    for pair in hits:
        if pair not in fresh:
            seen.update(pair)
    counts = Counter()
    def emit(k, rule, detail):
        outputs[k, rule, detail] = dict(id=k, rule=rule, detail=detail[:540], url=row_url(rows[k]))
    for key in sorted(tracked):
        row = rows[key]
        manual = reviews.get(key, {})
        if reason := manual_result(manual):
            emit(key, reason, manual["figures"])
        context = caption_context(row, xml)
        previous_context = previous.get("contexts", {}).get(key) if key in same else None
        if context:
            records[key] = dict(context["counts"], date=today, results=context["results"])
        elif previous_context:
            records[key] = dict(previous_context)
            counts["cachedContexts"] += 1
        for detail in records.get(key, {}).get("results", []):
            emit(key, "image-result", detail)
        if context:
            by_id[key] = context["captions"] if key in candidate_ids else {}
        else:
            by_id[key] = {}
    pairs = []
    for pair, hit in sorted(hits.items()):
        a, b = pair[0][0], pair[1][0]
        if pair not in fresh:
            entry = old[pair].copy()
        else:
            entry = dict(pair=pair, verified=pair in checks, measured=today, hit=checks.get(pair))
        finding = None
        if entry["verified"]:
            if a == b and not by_id[a] and pair not in fresh:
                finding = entry.get("finding")
            else:
                finding = assess(pair, entry["hit"], by_id[a], a in reviews and hit["method"] != "fingerprint")
        elif hit["method"] == "digest":
            retained = old[pair].get("publisher") if a in same and b in same and pair in old else None
            proof = retained or duplicate_metadata(pair, rows[a], by_id[a], options.get("offline", False))
            if proof:
                entry["publisher"] = proof
                finding = ("image-result",
                           f'{proof["left"]} and {proof["right"]} describe different results. '
                           f'PMC lists the same file checksum. Publisher PNGs have matching ETags and '
                           f'lengths ({proof["length"]:,} bytes). Check for a misplaced figure. '
                           'Metadata comparison only.')
        entry["finding"] = finding
        if finding:
            emit(a, *finding)
            if b != a:
                emit(b, finding[0], f"The result file {pair[1][1]} matches {pair[0][1]} in {a}. Verify shared provenance.")
        pairs.append(entry)
    for item in previous.get("clones", []):
        ref = tuple(item["ref"])
        if ref[0] in same and ref in seen and ref not in figures:
            clones[ref] = item["measurement"]
    for (key, name), value in clones.items():
        if not re.search(r"montage|annotat|ground.truth|overlay|reconstruction",
                         by_id[key].get(name, ("", ""))[1], re.I):
            emit(key, "image-manipulation", f'{name} has {value["blocks"]} repeated textured patches at a '
                 f'common offset {value["displacement"]}. Check the montage and source frames.')
    counts["rollingCache"] = len(measurements)
    counts["unverifiedPixels"] = len(set(index) - seen)
    counts["publisherPairs"] = sum(bool(p.get("publisher")) for p in pairs)
    counts["freshPixels"] = len(figures)
    counts["cachedPixels"] = len(seen - set(figures))
    counts["candidates"] = len(hits)
    counts["verifiedPairs"] = sum(bool(p["verified"]) for p in pairs)
    counts["positivePairs"] = sum(bool(p["hit"]) for p in pairs)
    report = coverage(rows, valid, index, seen, records, reviews, counts)
    return dict(schema=SCHEMA, checked=today, sourceHashes=im._source_hashes(data), **report, pairs=pairs,
                versions=versions, contexts=records,
                clones=[dict(ref=ref, measurement=x) for ref, x in sorted(clones.items())],
                findings=[outputs[k] for k in sorted(outputs)])


def coverage(rows, valid, index, seen, records, reviews, counts):
    totals = Counter(row["kind"] for row in rows.values())
    checks, groups = [], defaultdict(list)
    pixels = Counter(k for k, name in seen)
    indexed = Counter(k for k, name in index)
    defaults = {"paper": "No current eligible PMC image or caption evidence.",
                "github": "No eligible indexed GitHub result images. Check the source and image license."}
    for k in sorted(set(valid) | set(records) | set(reviews)):
        s = valid.get(k, {})
        detail = s.get("reason", "no-image-index")
        if s.get("files"):
            detail += " / publisher checksums"
        if indexed[k]:
            detail += " / indexed pixels"
        if pixels[k]:
            detail += " / duplicate-texture check"
        if indexed[k] > pixels[k]:
            detail += " / incomplete original scan"
        if records.get(k, {}).get("captions"):
            detail += " / captions"
        elif rows[k]["kind"] == "paper":
            detail += " / no readable captions"
        if k in reviews:
            detail += " / prior review"
        groups[detail].append(k)
    for kind in ("paper", "github"):
        def belongs(key):
            return rows[key]["kind"] == kind
        def add(rule, label, series, note):
            values = [n for k, n in series.items() if n and belongs(k)]
            checks.append(dict(id=rule, kind=kind, label=label, checked=len(values), units=sum(values), note=note))
        add("image-manipulation", "Repeated texture and reflected panels", pixels,
            "Exact repeated texture in accessible originals, plus reflected panel matches. Recompression can hide edits.")
        add("image-reuse", "Within- and cross-record image reuse", indexed,
            "Eight approximate orientations of every indexed fingerprint. Matches require pixel evidence.")
        results = {k: v.get("captions", 0) for k, v in records.items()}
        for k, review in reviews.items():
            if manual_result(review) == "image-result" and not results.get(k):
                results[k] = 1
        add("image-result", "Figure legends and reviewed result panels", results,
            "Caption screening and version-matched result checks. Embedded digits require a separate review.")
    counts["publisherDigests"] = sum(len(v.get("files", {})) for v in valid.values())
    counts["captionArithmetic"] = sum(v.get("matrixChecks", 0) + v.get("fractionChecks", 0)
                                      for v in records.values())
    counts["activeReviews"] = len(reviews)
    return dict(summary=dict(papers=totals["paper"], projects=totals["github"], checks=checks),
                coverage=dict(defaults=defaults, groups=dict(groups), counts=dict(counts)))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", required=True, type=Path, help="Active archive and integrity evidence directory")
    p.add_argument("--output", required=True, type=Path, help="JSON evidence and update cache")
    p.add_argument("--xml", type=Path, help="Directory of verified PMC JATS files")
    p.add_argument("--previous", type=Path, help="Previous report. Reuse only unchanged records.")
    p.add_argument("--offline", action="store_true", help="Prohibit all additional requests")
    p.add_argument("--cache", type=Path, help="Optional read-only local PMC image directory")
    p.add_argument("--metadata", type=Path, help="Optional matching PMC license and checksum metadata")
    p.add_argument("--projects", type=Path, help="Optional verified GitHub project cache")
    p.add_argument("--pixel-cache", type=Path, help="Resume a copy-move pass over every indexed figure")
    p.add_argument("--pixel-seconds", type=int, default=0, help="Budget for new work, 0 for a full pass")
    p.add_argument("--workers", type=int, default=8)
    args = p.parse_args()
    if not 1 <= args.workers <= 20 or args.pixel_seconds < 0:
        p.error("Expected 1–20 workers and a nonnegative pixel budget")
    if args.pixel_cache and args.pixel_cache.resolve() in {p.resolve() for p in (args.output, args.previous) if p}:
        p.error("The pixel cache and visual report must use separate paths")
    cv.setNumThreads(1)
    result = audit(args.data, args.xml, read(args.previous), offline=args.offline, cache=args.cache,
                   metadata=args.metadata, projects=args.projects, workers=args.workers,
                   pixel_cache=args.pixel_cache, pixel_seconds=args.pixel_seconds)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    im._write(args.output, result)
    print(result["coverage"]["counts"], len(result["findings"]), "findings")


if __name__ == "__main__":
    main()
