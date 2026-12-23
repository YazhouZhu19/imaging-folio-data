"""Offline validation of the two high-reporting-risk findings in proof.json.

Run with python3 -B scripts/followup_checks.py eval/followup-proof.json. Input values were transcribed from
the linked primary sources, with their SHA-256 digests in the proof.
"""

from fractions import Fraction
from pathlib import Path
import json
import math
import sys


def ensure(ok):
    if not ok:
        raise ValueError("Published arithmetic check failed")


def signed(a, b):
    diff = [x - y for x, y in zip(a, b) if x != y]
    ranks = []
    for x in diff:
        below = sum(abs(y) < abs(x) for y in diff)
        tied = sum(abs(y) == abs(x) for y in diff)
        ranks.append(2 * below + tied + 1)
    weight = sum(r for r, d in zip(ranks, diff) if d > 0)
    lower = min(weight, sum(ranks) - weight)
    ways = [1] + [0] * sum(ranks)
    for r in ranks:
        for i in range(len(ways) - 1, r - 1, -1):
            ways[i] += ways[i - r]
    ensure(sum(ways) == 2 ** len(diff))
    return lower / 2, min(1, 2 * sum(ways[: lower + 1]) / sum(ways))


def bio(checks):
    cohort = checks["table2"]
    ensure(cohort["development"] != [n * cohort["folds"] for n in cohort["validationEachFold"]])
    table = checks["table5and12"]
    ensure(len(table["counts"]) == 40)
    for key, f1 in [
        ("raw", [Fraction(2 * tp, 2 * tp + fp + fn) for tp, tn, fp, fn in table["counts"]]),
        ("rounded", [Fraction(str(x)) for x in table["printed"]]),
    ]:
        pairs = [(i, j) for i in range(1, 4) for j in range(i)]
        results = [signed(f1[10 * i : 10 * i + 10], f1[10 * j : 10 * j + 10]) for i, j in pairs]
        running = 0
        significant = 0
        for n, k in enumerate(sorted(range(6), key=lambda q: results[q][1])):
            w, p = results[k]
            running = max(running, min(1, p * (6 - n)))
            row = table[key][k]
            ensure((w, p, running) == (min(row["plus"], row["minus"]), row["p"], row["holm"]))
            significant += running < 0.05
        ensure(significant == 3 and results[-1] == (27, 1))
        print("Bioengineering", key, "significant pairs", significant, "W and p", results[-1])


def surgery(checks):
    tests = checks["table1"]
    ensure(len(tests) == 6)
    for t in tests:
        counts = t["counts"]
        centers = [sum(column) for column in zip(*counts)]
        ensure(centers == [150, 80, 70])
        expected = [
            (n, center * sum(row) / sum(centers)) for row in counts for n, center in zip(row, centers)
        ]
        df = (len(counts) - 1) * (len(centers) - 1)
        ensure(df == t["df"] and df % 2 == 0)
        for key, chi in [
            ("Pearson", sum((n - e) ** 2 / e for n, e in expected)),
            ("likelihoodRatio", sum(2 * n * math.log(n / e) for n, e in expected)),
        ]:
            p = math.exp(-chi / 2) * sum((chi / 2) ** i / math.factorial(i) for i in range(df // 2))
            ensure(abs(p - t[key]["p"]) < 1e-10 and abs(p - t["printedP"]) > 0.0005)
    ensure((938 - 914) - 1 > (876 - 857) + 1)
    for test in checks["tableS6"]["results"]:
        n, m = test["pos"], test["neg"]
        lower = 0.9075 * (0.9005 * n + 0.0745 * m) - 0.9005 * n
        upper = 0.0245 * (0.0285 * n + 0.0255 * m)
        ensure(lower > upper)
    print("Frontiers in Surgery, checked 6 categorical tests and separated generalization-gap ranges")


if __name__ == "__main__":
    path = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else Path(__file__).resolve().parents[1] / "eval" / "followup-proof.json"
    )
    cases = {r["id"]: r["checks"] for r in json.loads(path.read_bytes())["cases"]}
    bio(cases["doi:10.3390/bioengineering13080850"])
    surgery(cases["doi:10.3389/fsurg.2026.1840300"])
