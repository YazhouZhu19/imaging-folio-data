"""Build signed-input verification shards from pinned repository inspection exports.

The directory supplied on the command line is a private, temporary collection.
Only digests, summaries, evidence URLs and decisions leave that directory.
"""

from pathlib import Path
import argparse
from collections import Counter
import hashlib
import json
import re
from urllib.parse import quote, urlparse

if __package__:
    from . import integrity_source_review as rules
else:
    import integrity_source_review as rules


def sha(b):
    return hashlib.sha256(b).hexdigest()


def encoded(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def read(path):
    return json.loads(path.read_bytes())


def collect(args):
    folder = args.directory
    data = args.data
    base = data / "integrity"
    prefix = args.prefix

    def source(s):
        return folder / (prefix + s)

    def lines(k):
        return rules.structured(map(json.loads, source(k + ".jsonl").open()))

    prior_path = base / "implementation-pass.json"
    old = read(prior_path)
    original = {}
    for part in old["shards"]:
        f = base / "implementation-pass" / part["path"]
        rules.need(sha(f.read_bytes()) == part["sha256"], "Damaged baseline")
        original.update(rules.structured(read(f)))
    access = lines("access")
    cases = lines("cases-evidence")
    large = lines("large-detailed")
    refs = lines("refs")
    run = lines("runtime")
    js = lines("js")
    repeat = read(source("confirm.json"))
    supplementary = read(source("supplement.json"))
    histories = lines("cases/removals-proof")
    for file in ("attest", "attest-second", "attest-risk"):
        for key, raw_history in lines("cases/" + file).items():
            if key not in histories:
                continue
            records = raw_history["history"]["defaultBranchRef"]["target"]["history"]["nodes"]
            inspected = histories[key]["history"]
            rules.need(
                {v["tree"]["oid"] for v in records} == {entry[1] for entry in inspected},
                "Unreviewed historical tree",
            )
            histories[key]["history"] = [[v["oid"], v["tree"]["oid"]] for v in records]
    metadata = read(source("metadata.json"))
    rules.need(
        set(cases)
        == {k for k, r in original.items() if r["state"] in ("materials", "inconclusive", "partial")}
        and len(cases) == 1092,
        "Case cohort mismatch",
    )
    rules.need(
        set(large) == {k for k, r in original.items() if r.get("omitted")} and len(large) == 789,
        "Tree cohort mismatch",
    )
    rules.need(
        set(access) == {k for k, r in original.items() if r["state"] == "unavailable"}
        and len(access) == 881,
        "Availability cohort mismatch",
    )
    rules.need(
        set(refs) == set(run) == set(cases) | set(large) and len(refs) == 1871 and set(js) <= set(run),
        "Public cohort mismatch",
    )
    projects = {
        r["id"][7:]: r
        for r in rules.code.archive_rows(data, "research-signals")
        if r["id"].startswith("github:") and r["id"][7:] in repeat
    }
    alternate = {}
    for r in lines("cases/alt-plan").values():
        for path, oid, _, _, head, *_ in r["files"]:
            alternate.setdefault((r["name"], path, oid), head)
    for case in cases.values():
        for path, oid, _, _, _, rev in case["alternativeObjects"]:
            alternate.setdefault((case["name"], path, oid), rev)
    cache = source("objects")
    verified = set()

    def verify(o):
        path, oid, digest, size, kind = o[:5]
        key = (oid, digest, size)
        if key not in verified:
            rules.need(bool(re.fullmatch("[a-f0-9]{40}", oid)), "Invalid Git object")
            raw = (cache / oid).read_bytes()
            rules.need(
                len(raw) == size and sha(raw) == digest and rules.analyzer.git_hash(raw, oid) == oid,
                "Source hash mismatch: " + path,
            )
            verified.add(key)

    result = []
    for name in sorted(set(access) | set(refs)):
        prior = original[name]
        meta = dict(previous=prior["state"], large=name in large, run="not-run", links=[])
        item = {
            k: prior[k]
            for k in (
                "name",
                "canonical",
                "head",
                "tree",
                "sig",
                "blobs",
                "source",
                "complete",
                "state",
                "path",
                "oid",
                "exampleHead",
            )
        }
        item.update(verification=meta, trees=prior.get("trees", 0))
        if name in access:
            a = access[name]
            rules.need(a["http"] == 404 and a["graphQL"] == "NOT_FOUND", "Unexpected access response")
            item.update(
                access=a,
                stamp=a["stamp"],
                objects=[],
                read=0,
                meaningful=0,
                concern=True,
                detail=f"GitHub GraphQL returned NOT_FOUND at {a['queryAt']}. A separate repository request returned HTTP 404 at {a['stamp']}. No source was available to inspect or execute. Retained for review because private, renamed or deleted projects may all return this response.",
            )
            result.append(item)
            continue
        ref = refs[name]
        item.update(ref=ref, stamp=ref["stamp"], concern=False)
        links = []
        details = []
        objects = {}

        def add(o):
            verify(o)
            objects.setdefault(tuple(o[:2]), o[:5])

        if name in cases:
            r = cases[name]
            rules.need(rules.same_target(prior, r), "Stale case data " + name)
            item.update(
                state=r["state"],
                concern=r["concern"],
                path=r["examplePath"],
                oid=r["exampleBlob"],
                exampleHead=r["exampleHead"] if r["exampleHead"] != r["head"] else None,
                stamp=max(r["checked"], item["stamp"]),
            )
            details.append(
                r["detail"]
                .replace("Reviewed 1 files ", "Reviewed 1 file ")
                .replace(" Static source evidence only.", "")
            )
            links += r["links"]
            for o in r["objects"] + r["alternativeObjects"]:
                add(o)
            if r["alternativeObjects"]:
                item["alternateRevisions"] = [[o[0], o[1], o[5]] for o in r["alternativeObjects"]]
            if r["lfsObjects"]:
                for o in r["lfsObjects"]:
                    pointer = (cache / o[1]).read_text()
                    rules.need(
                        "oid sha256:" + o[2] in pointer
                        and "size " + str(o[3]) in pointer
                        and sha((source("cases") / o[2]).read_bytes()) == o[2],
                        "Bad LFS payload",
                    )
                item["lfs"] = r["lfsObjects"]
        if name in large:
            a = large[name]
            rules.need(
                rules.same_target(prior, a) and a["complete"] and not a["dropped"] and not a["missing"],
                "Incomplete inventory",
            )
            item.update(
                inventory={
                    k: a[k]
                    for k in (
                        "candidateDigest",
                        "totalCandidates",
                        "sourceCandidates",
                        "previousCandidates",
                        "newCandidates",
                        "newSourceCandidates",
                        "treeComplete",
                        "dropped",
                        "errors",
                    )
                },
                complete=True,
                trees=a["trees"],
                stamp=max(item["stamp"], a["stamp"]),
            )
            details.append(
                f"Enumerated {a['totalCandidates']:,} candidates without a path count limit, including {a['newCandidates']:,} beyond the previous list."
            )
            for o in a["inspected"]:
                add([o[k] for k in ("path", "oid", "sha256", "bytes", "kind")])
            if a["errors"]:
                details.append(f"{len(a['errors'])} additional path(s) could not be read.")
            if name not in cases:
                witness = next(o for o in a["inspected"] if o["kind"] == "logic" and o["role"] == "source")
                item.update(
                    path=witness["path"], oid=witness["oid"], exampleHead=None, state="implementation"
                )
                details.append(witness["info"] + ".")
                if not witness["priorListed"]:
                    details.append("The linked code was outside the original list.")
        if not rules.same_target(prior, ref):
            current = read(source("current-" + name.replace("/", "_") + ".json"))["receipt"]
            rules.need(
                rules.same_target(current, ref) and current["state"] == item["state"] == "implementation",
                "Unverified new commit",
            )
            item.update(updated=current, stamp=max(item["stamp"], current["stamp"]))
            details.append(
                "The default branch advanced after the pinned check. Independently found code on "
                + current["head"][:12]
                + "."
            )
            links.append(
                "https://github.com/"
                + current["canonical"]
                + "/blob/"
                + current["head"]
                + "/"
                + quote(current["path"])
            )
        probes = sorted(
            [s for s in (run[name], js.get(name)) if s and s.get("status") != "not-run"],
            key=lambda s: ["executed", "attempted", "syntax-only"].index(s["status"]),
        )
        if probes:
            item["probes"] = []
            for probe in probes:
                path, oid = probe["path"], probe["oid"]
                revision = (
                    alternate.get((name, path, oid), prior["head"])
                    if (path, oid) not in {(o[0], o[1]) for o in cases.get(name, {}).get("objects", [])}
                    else prior["head"]
                )
                proof = {k: probe[k] for k in ("language", "path", "oid", "sha256")}
                proof["revision"] = revision
                add([path, oid, probe["sha256"], probe["bytes"], "runtime-source"])
                item["probes"].append(dict(probe, revision=revision))
                if probe is probes[0]:
                    meta.update(run=probe["status"], runtime=proof)
                    details.append(probe["detail"])
                elif probe["status"] == "executed":
                    details.append(probe["detail"])
                    links.append(
                        "https://github.com/" + prior["canonical"] + "/blob/" + revision + "/" + quote(path)
                    )
        else:
            details.append("No eligible isolated function was run on the inspected sources.")
        if item["state"] == "no-implementation":
            history = histories[name]
            rules.need(
                rules.same_target(prior, history)
                and [ref["head"], ref["tree"]] in history["history"]
                and len(history["history"]) == history["historicalCommits"],
                "Unmatched history " + name,
            )
            item["history"] = history["history"]
            check = repeat[name]
            tree = check["tree"]
            fresh = check["ref"]
            rules.need(
                name not in large
                and fresh["nodeId"] == ref["nodeId"]
                and rules.same_target(prior, tree)
                and fresh["stamp"] > ref["stamp"]
                and meta["run"] not in ("attempted", "executed"),
                "Cannot establish absence " + name,
            )
            for o in supplementary[name]:
                objects.setdefault(tuple(o[:2]), o)
            for path, oid in tree["files"]:
                if (path, oid) in objects:
                    continue
                b = (cache / oid).read_bytes()
                rules.need(not b.strip() or rules.AUXILIARY.search(path), "Missed content " + path)
                add([path, oid, sha(b), len(b), "support" if b.strip() else "stub"])
            rules.need(
                set(objects)
                == set(map(tuple, tree["files"]))
                | {tuple(o[:2]) for o in cases[name]["alternativeObjects"]},
                "Incomplete proof inventory " + name,
            )
            if tree.get("lfsCandidates"):
                # A .gitattributes file by itself is a possible LFS signal. Resolve
                # just that signal when every suspect file was read and verified.
                attributes = [
                    (p, oid) for p, oid in objects if p.lower().split("/")[-1] == ".gitattributes"
                ]
                pointers = [
                    (p, oid)
                    for (p, oid), n in zip(tree["files"], tree["sizes"])
                    if 110 <= n <= 180 and (p, oid) not in attributes
                ]
                rules.need(
                    len(attributes) + len(pointers) >= tree["lfsCandidates"]
                    and not tree["packages"]
                    and not tree["binaries"]
                    and not any(p.endswith(".lfsconfig") for p, h in objects),
                    "Unresolved possible LFS content",
                )
                for path, oid in pointers:
                    raw = (cache / oid).read_bytes()
                    rules.need(
                        sha(raw) == objects[path, oid][2] and b"git-lfs" not in raw.lower(),
                        "Unresolved LFS pointer",
                    )
                for path, oid in attributes:
                    raw = (cache / oid).read_bytes()
                    rules.need(
                        sha(raw) == objects[path, oid][2]
                        and b"lfs" not in raw.lower()
                        and b"filter=" not in raw.lower(),
                        "Unresolved filter in attributes",
                    )
                item["verifiedAttributes"] = attributes + pointers
                tree = dict(tree, lfsCandidates=0)
            if tree.get("binaries"):
                verified_metadata = metadata.get(name, [])
                rules.need(
                    len(verified_metadata) == tree["binaries"]
                    and all(
                        o[0].split("/")[-1] == ".DS_Store" and o[4] == "Finder metadata"
                        for o in verified_metadata
                    ),
                    "Unresolved binary distribution",
                )
                for o in verified_metadata:
                    objects[o[0], o[1]] = o
                tree = dict(tree, binaries=0)
            notes = [dict(path=o[0], kind=o[4]) for o in objects.values()]
            manual = dict(
                prior,
                detail=cases[name]["detail"],
                links=[l for l in links if l.startswith("https://github.com/")],
            )
            proof = rules.negative(tree, projects[name], fresh, notes, manual)
            rules.need(bool(proof), "Insufficient absence evidence for " + name)
            item.update(proof=proof, stamp=fresh["stamp"], complete=True)
            details.append(
                "A separate GitHub lookup confirmed one branch, no tags and no releases. Excluded for missing public implementation."
            )
        meta["links"] = list(
            dict.fromkeys(
                l
                for l in links
                if urlparse(l).scheme == "https"
                and urlparse(l).hostname == "github.com"
                and not urlparse(l).username
                and len(l) <= 4096
            )
        )
        item["objects"] = list(objects.values())
        item.update(
            read=len(objects),
            meaningful=(
                sum(o[4] == "logic" for o in objects.values()) if item["state"] == "implementation" else 0
            ),
            detail=" ".join(details),
        )
        rules.need(item["read"] and len(item["detail"]) <= 1700, "Missing evidence or long note " + name)
        rules.need(
            (item["path"], item["oid"]) in objects
            and (
                item["state"] != "implementation"
                or (item["meaningful"] and objects[item["path"], item["oid"]][4] == "logic")
            ),
            "Unmatched witness " + name,
        )
        result.append(item)
    target = base / "verification-pass"
    target.mkdir(exist_ok=True)
    manifest = dict(
        total=len(result),
        sourceHashes=rules.input_hashes(data),
        prior=sha(prior_path.read_bytes()),
        shards=[],
    )
    rules.need(
        manifest["sourceHashes"] == read(base / "admission.json")["binding"]["source"],
        "Wrong starting archive",
    )
    for i in range(0, len(result), 250):
        batch = result[i : i + 250]
        content = encoded(batch)
        name = f"{i//250:02}.json"
        (target / name).write_bytes(content)
        manifest["shards"].append(dict(path=name, count=len(batch), sha256=sha(content)))
    (base / "verification-pass.json").write_bytes(encoded(manifest))
    print(
        "Verification receipts",
        len(result),
        "files",
        sum(r["read"] for r in result),
        "unique verified Git objects",
        len(verified),
    )
    print(Counter(v["state"] for v in result), Counter(v["verification"]["run"] for v in result))
    print("Exclusions:", [v["name"] for v in result if v["state"] == "no-implementation"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--prefix", default="")
    parser.add_argument("--data", type=Path, default=Path("data"))
    collect(parser.parse_args())
