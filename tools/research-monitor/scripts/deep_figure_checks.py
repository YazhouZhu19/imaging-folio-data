"""Recheck publication figures against the PMC open-access source, then bind them to JATS captions.

The input report is the ORIGINAL screening report, not a later report with revised decisions.
Only measurements, labels and links may leave the local working directory. No raw pixels
are required by the published report. Network access is limited to public PMC media.
"""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import md5, sha256
from http.client import HTTPException
from pathlib import Path
import argparse
import json
import re
import xml.etree.ElementTree as ET

if __package__:
    from .integrity_images import (MEDIA, PMC_ID, MAX_BYTES, SOURCE, Figure, _compare,
                                   _correlation, _fetch, _phash, cv2, np)
else:
    from integrity_images import (MEDIA, PMC_ID, MAX_BYTES, SOURCE, Figure, _compare,
                                  _correlation, _fetch, _phash, cv2, np)


def load_json(path):
    return json.loads(Path(path).read_bytes())


def save_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def selected(report):
    records = [p for p in report["records"] if p["state"] == "review" and p["kind"] == "paper"]
    by_id = {p["id"]: p for p in records}
    if len(records) != len(by_id) or len(records) != report["counts"]["paper"]["review"]:
        raise ValueError("Inconsistent paper count")
    return by_id


def original_label(label):
    return re.sub(r"_(?:lr|small)(?=\.(?:webp|png|jpe?g)$)", "", label, flags=re.I)


def eligible_pairs(report, ledger):
    queue = defaultdict(list)
    works = selected(report)
    for hit in ledger["matches"]:
        a, b = hit["left"], hit["right"]
        if a["id"] not in works or a["id"] != b["id"]:
            continue
        if a["label"] != b["label"] and original_label(a["label"]) == original_label(b["label"]):
            continue
        if a["source"] != b["source"] or not re.fullmatch(
                r"https://pmc\.ncbi\.nlm\.nih\.gov/articles/PMC[1-9]\d{0,9}/", a["source"]):
            raise ValueError("Expected a single PMC source")
        queue[a["id"]].append(hit)
    for key, paper in works.items():
        expected = sum(f["family"] == "image" for f in paper["evidence"])
        if expected != len(queue[key]):
            raise ValueError("Source matches and report differ for " + key)
    return queue


def authorize(work, pmc, meta):
    if (not PMC_ID.fullmatch(pmc) or meta["pmcid"] != pmc or meta.get("version") != 1
            or meta.get("is_pmc_openaccess") is not True or meta.get("is_retracted") is not False
            or meta.get("is_manuscript") or meta.get("license_code") not in {"CC BY", "CC BY-SA", "CC0"}):
        raise ValueError("Unlicensed or withdrawn record")
    keys = [field for field in ("doi", "pmid") if work.get(field) and meta.get(field)]
    if not keys or not all(str(work[k]).lower() == str(meta[k]).lower() for k in keys):
        raise ValueError("Mismatched source identifiers")
    files = {}
    for url in meta.get("media_urls", []):
        match = re.fullmatch(r"s3://pmc-oa-opendata/" + pmc + r"\.1/([^/]+)\?md5=([0-9a-f]{32})", url)
        if match and MEDIA.fullmatch(match[1]):
            files[match[1]] = match[2]
    return files


def targets(report, ledger, metadata):
    works = selected(report)
    index = {(f["id"], f["label"]): f for f in ledger["index"]}
    out = {}
    for key, matches in eligible_pairs(report, ledger).items():
        if not matches:
            continue
        pmc = matches[0]["left"]["source"].split("/")[-2]
        meta = load_json(metadata / (pmc + ".json"))
        files = authorize(works[key], pmc, meta)
        labels = set(m[k]["label"] for m in matches for k in ("left", "right"))
        labels.update(original_label(n) for n in list(labels) if original_label(n) in files)
        for name in sorted(labels):
            previous = index.get((key, name))
            if previous and previous["pmcid"] != pmc:
                raise ValueError("Mismatched source in screening index")
            if files[name] != ledger["status"][key]["files"][name]:
                raise ValueError("Source object changed since screening")
            out[(pmc, name)] = dict(id=key, pmc=pmc, label=name, md5=files[name],
                                    phash=previous and previous["phash"], license=meta["license_code"])
    return list(out.values())


def acquire(row, cache):
    name, pmc = row["label"], row["pmc"]
    dst = cache / pmc / name
    try:
        if dst.is_symlink() or dst.parent.is_symlink():
            raise ValueError("Untrusted destination")
        dst.parent.mkdir(mode=0o700, exist_ok=True)
        data = dst.read_bytes() if dst.exists() else _fetch(pmc, name, MAX_BYTES)
        if md5(data, usedforsecurity=False).hexdigest() != row["md5"]:
            raise ValueError("Source checksum mismatch")
        fig = Figure({}, data)
        # JPEG decode and DCT libraries can round on different sides of the
        # median by one or two bits. Never waive the catalog file checksum.
        distance = (int(row["phash"], 16) ^ _phash(fig.gray)).bit_count() if row["phash"] else None
        if distance is not None and distance > 4:
            raise ValueError("Pixel fingerprint changed")
        if not dst.exists():
            dst.write_bytes(data)
        image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        h, w = image.shape[:2]
        return dict(**row, sha256=sha256(data).hexdigest(), width=w, height=h, hashDistance=distance)
    except (OSError, HTTPException, ValueError, cv2.error) as e:
        return dict(**row, error=str(e)[:90])


def fetch_all(report, ledger, metadata, cache, workers):
    if not 1 <= workers <= 20:
        raise ValueError("Expected 1 to 20 workers")
    cache.mkdir(mode=0o700, exist_ok=True)
    rows = targets(report, ledger, metadata)
    print(len(rows), "published source files", flush=True)
    results = []
    with ThreadPoolExecutor(workers) as pool:
        for row in pool.map(lambda item: acquire(item, cache), rows):
            results.append(row)
            if len(results) % 25 == 0 or row.get("error"):
                print(len(results), "completed", row.get("error", ""), flush=True)
    save_json(cache / "inventory.json", results)
    print(len(results), "files checked,", sum("error" in r for r in results), "incomplete")


JATS_NS = "{http://www.w3.org/1999/xlink}href"


def text_of(element):
    return " ".join("".join(element.itertext()).split()) if element is not None else ""


def jats_figures(pmc, work, path):
    document = path.read_bytes()
    if len(document) > 16_000_000 or b"<!entity" in document.lower():
        raise ValueError("Unsafe JATS document")
    root = ET.fromstring(document)
    identifiers = {e.get("pub-id-type"): text_of(e) for e in root.findall("./front/article-meta/article-id")}
    if (identifiers.get("pmc", "").removeprefix("PMC") != pmc[3:] and
            identifiers.get("pmcid", "").removeprefix("PMC") != pmc[3:]):
        raise ValueError("JATS and image source disagree for " + pmc)
    for key in ("doi", "pmid"):
        if work.get(key) and identifiers.get(key) and str(work[key]).lower() != identifiers[key].lower():
            raise ValueError("Conflicting JATS identifier")
    figures = {}
    for fig in root.iter("fig"):
        identifier = fig.get("id")
        label = text_of(fig.find("label")).rstrip(".")
        caption = text_of(fig.find("caption"))
        source = SOURCE.format(pmc)
        if identifier and re.fullmatch(r"[A-Za-z_0-9.-]+", identifier):
            source += "figure/" + identifier + "/"
        refs = [text_of(p) for p in root.findall(".//body//p")
                if identifier and any(identifier in (a.get("rid") or "").split() for a in p.iter("xref"))]
        for asset in fig.iter("graphic"):
            file = asset.get(JATS_NS)
            if file:
                figures[file] = dict(label=label, caption=caption, url=source, mentions=refs)
    for abstract in root.findall("./front/article-meta/abstract"):
        for asset in abstract.iter("graphic"):
            figures.setdefault(asset.get(JATS_NS), dict(label="graphical abstract",
                               caption="", url=SOURCE.format(pmc), mentions=[]))
    for table in root.iter("table-wrap"):
        for row in table.iter("tr"):
            for asset in row.iter("inline-graphic"):
                figures.setdefault(asset.get(JATS_NS), dict(label=text_of(table.find("label")),
                                   caption=text_of(table.find("caption")), url=SOURCE.format(pmc),
                                   mentions=[text_of(row)]))
    body = root.find("body")
    if body is not None:
        for i, asset in enumerate(body.iter("graphic"), 1):
            figures.setdefault(asset.get(JATS_NS), dict(label="inline graphic " + str(i),
                               caption="", url=SOURCE.format(pmc), mentions=[]))
    return figures


def context(report, ledger, xml):
    works = selected(report)
    rows = {}
    for key, matches in eligible_pairs(report, ledger).items():
        if not matches:
            continue
        pmc = matches[0]["left"]["source"].split("/")[-2]
        captions = jats_figures(pmc, works[key], xml / (pmc + ".xml"))
        files = {}
        for m in matches:
            for side in ("left", "right"):
                file = m[side]["label"]
                files[file] = captions.get(file) or captions.get(original_label(file)) or {}
        rows[key] = dict(pmc=pmc, title=works[key]["title"], files=files, pairs=matches)
    return rows


def replay(pairs, pmc, source_files, inventory, cache):
    figures, missing, checks = {}, [], []
    for label in source_files:
        if not PMC_ID.fullmatch(pmc) or not MEDIA.fullmatch(label):
            raise ValueError("Invalid source name")
        provenance = inventory.get((pmc, label))
        if not provenance or not provenance.get("sha256"):
            missing.append(label)
            continue
        data = (cache / pmc / label).read_bytes()
        if sha256(data).hexdigest() != provenance["sha256"]:
            raise ValueError("Open media changed after identity check")
        figures[label] = Figure({}, data)
    for hit in pairs:
        a, b = hit["left"]["label"], hit["right"]["label"]
        if a not in figures or b not in figures:
            continue
        result = _compare(figures[a], figures[b])
        checks.append(dict(left=a, right=b, archivedMethod=hit["method"],
                           archivedScore=hit["similarity"], rerun=result))
    return dict(verified=len(figures), missing=missing, pairChecks=checks)


def analyze(report, ledger, cache, xml):
    contexts = context(report, ledger, xml)
    inventory = {(f["pmc"], f["label"]): f for f in load_json(cache / "inventory.json")}
    for key, row in contexts.items():
        row.update(replay(row["pairs"], row["pmc"], row["files"], inventory, cache))
    return contexts


def align(a, b):
    """Report geometric support and correlation, with an independent high-pass comparison.

    Keep all possible panel pairings for review. An alignment alone says nothing
    about whether the authors described the comparison accurately.
    """
    sift = cv2.SIFT_create()
    ka, da = sift.detectAndCompute(a, None)
    kb, db = sift.detectAndCompute(b, None)
    if min(len(ka), len(kb)) < 10:
        return None
    pairs = [m for m, n in cv2.BFMatcher().knnMatch(da, db, k=2) if m.distance < .72 * n.distance]
    if len(pairs) < 10:
        return None
    x = np.float32([ka[p.queryIdx].pt for p in pairs])
    y = np.float32([kb[p.trainIdx].pt for p in pairs])
    affine, valid = cv2.estimateAffine2D(x, y, method=cv2.RANSAC, ransacReprojThreshold=2)
    if affine is None or int(valid.sum()) < 8:
        return None
    size = b.shape[::-1]
    projected = cv2.warpAffine(a, affine, size)
    overlap = cv2.warpAffine(np.ones_like(a), affine, size).astype(bool)
    mask = overlap & (projected > 12) & (b > 12)
    if mask.sum() < 3000:
        return None
    details = [cv2.subtract(p, cv2.GaussianBlur(p, (0, 0), 2), dtype=cv2.CV_32F)
               for p in (projected, b)]
    return dict(inliers=int(valid.sum()), matchedPixels=int(mask.sum()),
                correlation=round(_correlation(projected[mask], b[mask]), 5),
                detailCorrelation=round(_correlation(details[0][mask], details[1][mask]), 5))


def panel_parts(raster, plan):
    result = {}
    for label, box in plan["boxes"].items():
        x1, y1, x2, y2 = (round(c * raster.shape[1] / plan["displayWidth"]) for c in box)
        if not (0 <= x1 < x2 <= raster.shape[1] and 0 <= y1 < y2 <= raster.shape[0]):
            raise ValueError("Panel coordinates outside the source")
        result[label] = raster[y1:y2, x1:x2]
    return result


def audit_panels(plan, cache, fetch=False):
    """Replay reviewer-defined crops on checksum-pinned publication figures."""
    pmc = plan["pmc"]
    if not PMC_ID.fullmatch(pmc):
        raise ValueError("Invalid PMC identifier")
    if fetch:
        meta = json.loads(_fetch(pmc, f"{pmc}.1.json", 512000))
        files = authorize(plan, pmc, meta)
    groups = []
    for src in (plan["left"], plan["right"]):
        name = src["label"]
        if not MEDIA.fullmatch(name):
            raise ValueError("Invalid PMC figure")
        if fetch:
            data = _fetch(pmc, name, MAX_BYTES)
            if md5(data, usedforsecurity=False).hexdigest() != files[name]:
                raise ValueError("Source checksum mismatch")
        else:
            data = (cache / pmc / name).read_bytes()
        if sha256(data).hexdigest() != src["sha256"]:
            raise ValueError("Figure changed since panel selection")
        raster = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
        if raster is None:
            raise ValueError("Unreadable raster")
        groups.append(panel_parts(raster, src))
    return dict(pmc=pmc, doi=plan["doi"], source=SOURCE.format(pmc),
                comparisons=[dict(left=k, right=m, alignment=align(a, b))
                             for k, a in groups[0].items() for m, b in groups[1].items()])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--report", type=Path)
    mode.add_argument("--panel-plan", type=Path, help="Compare all panel pairings in a reviewed crop list")
    p.add_argument("--images", type=Path, default=Path("data/integrity/images.json"))
    p.add_argument("--metadata", type=Path)
    p.add_argument("--cache", type=Path)
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--xml", type=Path, help="Verified public article XML directory")
    p.add_argument("--output", type=Path, help="Local replay output. Do not publish caption text.")
    args = p.parse_args()
    cv2.setNumThreads(1)
    if args.panel_plan:
        if not args.fetch and not args.cache:
            p.error("Panel replay needs --fetch or --cache")
        output = audit_panels(load_json(args.panel_plan), args.cache, args.fetch)
        if args.output:
            save_json(args.output, output)
        else:
            print(json.dumps(output, indent=2))
        return
    if not args.metadata or not args.cache:
        p.error("Report replay needs --metadata and --cache")
    if bool(args.xml) != bool(args.output):
        p.error("Specify --xml and --output together")
    report, ledger = load_json(args.report), load_json(args.images)
    if args.fetch:
        fetch_all(report, ledger, args.metadata, args.cache, args.workers)
    if args.xml and args.output:
        rows = analyze(report, ledger, args.cache, args.xml)
        save_json(args.output, rows)
        print(len(rows), "works,", sum(r["verified"] for r in rows.values()), "verified assets")
    elif not args.fetch:
        print(len(targets(report, ledger, args.metadata)), "source files requested")


if __name__ == "__main__":
    main()
