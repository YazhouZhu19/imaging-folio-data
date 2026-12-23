"""Replay aggregate consistency checks from the priority review evidence JSON.

Only Python's standard library is required. Inputs are published numbers,
observed repository outputs and source measurements. Default replay executes no repository code. The optional macOS probe uses only a pinned, reviewed metric function in a deny-default sandbox.
The checks report inconsistencies, without inferring intent or refitting models.
"""

import argparse
import itertools
import json
import math
from pathlib import Path
import statistics


def lens_scores(matrices, reference):
    panels = []
    for matrix in matrices:
        rows = list(map(sum, matrix))
        cols = list(map(sum, zip(*matrix)))
        n = sum(rows)
        diag = [matrix[i][i] for i in range(3)]
        accuracy = sum(diag) / n
        agreement = sum(x * y for x, y in zip(rows, cols))
        scale = math.sqrt((n**2 - sum(x**2 for x in rows)) * (n**2 - sum(y**2 for y in cols)))
        rates = []
        for r, c, tp in zip(rows, cols, diag):
            tn = n - r - c + tp
            rates.append([tp / r, tn / (n - r), tn / (n - c), tp / c])
        panels.append(dict(accuracy=accuracy, mcc=(n * sum(diag) - agreement) / scale,
                           macroF1=statistics.mean(2 * t / (r + c) for t, r, c in zip(diag, rows, cols)),
                           rates=[round(100 * v, 1) for group in zip(*rates) for v in group]))
    matches = {
        ''.join(names): sum(
            x == y for panel, name in zip(panels, names)
            for x, y in zip(panel['rates'], reference[name])
        ) for names in itertools.permutations('TSB')
    }
    return dict(panels=panels, matchedOf36=matches)


def paired_bounds(first, second):
    """All feasible correctness overlaps by class on the same images."""
    gain = low = high = 0
    for i, (left, right) in enumerate(zip(first, second)):
        assert sum(left) == sum(right)
        a, b = left[i], right[i]
        gain += b - a
        low += abs(b - a)
        high += min(a + b, 2 * sum(left) - a - b)
    pvalues = []
    for k in range(low, high + 1, 2):
        tail = sum(math.comb(k, x) for x in range((k - abs(gain)) // 2 + 1))
        pvalues.append(min(1, 2 * tail / 2**k))
    return dict(netGain=gain, discordant=[low, high], exactTwoSided=[min(pvalues), max(pvalues)])


def cutpoint_matches(rates, n):
    """All integer 2x2 tables compatible with four percentages to one decimal."""
    out = []
    for positives in range(1, n):
        negatives = n - positives
        # With n < 1000 each rounded rate permits at most one numerator.
        tp = round(positives * rates[0] / 100)
        tn = round(negatives * rates[1] / 100)
        if not (tp + negatives - tn) or not (tn + positives - tp):
            continue
        counts = [(tp, positives), (tn, negatives), (tp, tp + negatives - tn), (tn, tn + positives - tp)]
        if all(abs(100 * x / d - p) <= 0.05000001 for (x, d), p in zip(counts, rates)):
            out.append(dict(n=n, events=positives, tp=tp, tn=tn))
    return out


def laci(data):
    actual = data['screened'] - sum(data['exclusions'])
    totals = data['baseline']
    fits = {
        n: sum(abs(row[0] * 100 / n - row[1]) <= 0.05000001 for row in totals.values())
        for n in range(max(row[0] for row in totals.values()), data['screened'] + 1)
    }
    results = {}
    for name, rates in data['supplement'].items():
        events, low, low_n, high, high_n = data['main'][name]
        assert low_n + high_n == actual
        results[name] = dict(
            totalEvents=events, strataEvents=low + high,
            derivedPercentages=[100 * high / (low + high), 100 * (low_n - low) / (actual - low - high),
                                100 * high / high_n, 100 * (low_n - low) / low_n],
            possibleAtDeclaredN=cutpoint_matches(rates, actual),
        )
    return dict(studyN=actual, totalRows=len(totals),
                disagreesWithSum=sum(row[0] != row[2] + row[3] for row in totals.values()),
                agreesWithStudyN=fits[actual], fitsEveryRow=[n for n, score in fits.items() if score == len(totals)],
                outcomes=results)


def jitc(data):
    failed, bounds, selected = [], [], []
    for row, group, auc, sen, spe, acc, ppv, npv in data['rows']:
        n, p = data['negPos'][group]
        tp, tn = round(sen * p), round(spe * n)
        metrics = [tp / p, tn / n, (tp + tn) / (p + n),
                   tp / (tp + n - tn) if tp + n - tn else None,
                   tn / (tn + p - tp) if tn + p - tp else None]
        bad = [i for i, (x, y) in enumerate(zip(metrics, [sen, spe, acc, ppv, npv]))
               if x is not None and abs(x - y) > 0.00000501]
        if bad:
            failed.append([row, bad])
        lo, hi = tp * tn / (n * p), 1 - (p - tp) * (n - tn) / (n * p)
        if not lo - 0.0005 <= auc <= hi + 0.0005:
            bounds.append([row, lo, hi])
        if 260 <= row <= 265:
            selected.append([row, tp, tn, p - tp, n - tn])
    return dict(tested=len(data['rows']), thresholdMetricMismatches=failed,
                aucBoundViolations=bounds, selectedTP_TN_FN_FP=selected)


def replay(d):
    ct = d['ct']
    ab = ct['abdomen']
    ct_delta = [x - y for x, y in zip(ab[0], ab[1])]
    busi = d['busi']
    images = sum(busi['histogram'].values())
    masks = sum(int(k) * count for k, count in busi['histogram'].items())
    success = sum(row[i] for i, row in enumerate(busi['figure8']))
    m = d['adni']
    a, b, c, e = d['shoulder']
    per = d['migraine']
    bh = d['brain']
    pet = d['pet']
    weights = [[(psma - pooled + err) / (psma - fdg) for err in (-0.001, 0.001)]
               for pooled, fdg, psma in pet]
    return {
        'ct': dict(n=len(ct['r2']), r2Range=[min(ct['r2']), max(ct['r2'])],
                   abdomenMAE=statistics.mean(map(abs, ct_delta)), abdomenMax=max(map(abs, ct_delta))),
        'lens': lens_scores(d['lens']['matrices'], d['lens']['reference']),
        'busi': dict(images=images, masks=masks, multiMask=images - busi['histogram']['1'],
                     correct=success, onePerImageAccuracy=[(success - masks + images) / images, success / images]),
        'adni': [paired_bounds(*m[:2]), paired_bounds(*m[2:])],
        'operative': d['measuredCropCorrelations'],
        'brainProject': {name: dict(epochs=len(rows), best=max(rows, key=lambda row: row[1], default=None),
                                   infeasibleOverlapEpochs=[i for i, dice, iou in rows if
                                       dice + 0.0001 < iou or dice - 0.0001 > 2 * iou / (1 + iou)])
                         for name, rows in d['notebookLogs'].items()},
        'shoulder': dict(positiveF1=2 * a / (2 * a + b + c), negativeF1=2 * e / (2 * e + b + c),
                         accuracy=(a + e) / (a + b + c + e), majorityAccuracy=(a + b) / (a + b + c + e),
                         balancedRows=(a / (a + b) + e / (e + c)) / 2,
                         balancedColumns=(a / (a + c) + e / (e + b)) / 2),
        'laci': laci(d['laci']),
        'migraine': dict(rows=len(per), inconsistentTotals=[k for k, (x, y, tot) in per.items() if x + y != tot]),
        'jitc': jitc(d['jitc']),
        'brain': dict(derivedCounts=[round(x * bh['n']) for x in bh['means']],
                      allFeasible=all(abs(round(x * bh['n']) / bh['n'] - x) <= 0.005 for x in bh['means'])),
        'gala': dict(recomputedMeans=[(a + b) / 2 for a, b, _ in d['gala']],
                     consistentToRounding=all(abs((a + b) / 2 - c) <= 0.1000001 for a, b, c in d['gala'])),
        'dha': {k: dict(globalFromIoU=200 * gi / (100 + gi),
                        fitsRounding=200 * (gi - .005) / (100 + gi - .005) <= gd + .005 and
                                     200 * (gi + .005) / (100 + gi + .005) >= gd - .005,
                        sampleFits=mi <= md <= 200 * mi / (100 + mi)) for k, (md, mi, gd, gi) in d['dha'].items()},
        'pet': dict(fdgWeightIntervals=weights, sharedInterval=[max(v[0] for v in weights), min(v[1] for v in weights)]),
        'hycorg': d['hycorg']
    }


# The only supported notebook contents are the three reviewed files at f78ff6c.
# Never import the project or run a cell. Extract the one reviewed function,
# verify its hash again in a restricted child and send only synthetic masks.
PINNED_NOTEBOOKS = {
    'baseline.ipynb': (28, '49878cc73100255fe60dbb114286722af8ecff3d245b8efda0a717e929cbe143'),
    'EfficientNet.ipynb': (32, '1b00995bfa840932f3b70c82d8bed6cef0dd7526d086b0234cb80d0815011aa3'),
    'AttentionEfficientNet.ipynb': (37, '7671ba4aff8812ae201bfd3d767f770d8796f75e85bdc5feb96b1be0863c1028'),
}
PINNED_METRIC = '1cd910497292bc535632f6ce812df410eecfd56b650df50ec41c4c903b0c2ccb'
PINNED_PROFILE = '1f2b0e10d80b1fa17b8a65dba92cabbb5cbaa1e132f2447f5a61bf30d36a355b'
MASKS = {
    'identical': [[1, 2, 0, 0, 3, 0, 0, 0], [1, 2, 0, 0, 3, 0, 0, 0]],
    'permutedSubclasses': [[2, 3, 0, 0, 1, 0, 0, 0], [1, 2, 0, 0, 3, 0, 0, 0]],
    'disjoint': [[1, 2, 0, 0, 0, 0, 0, 0], [0, 0, 1, 2, 0, 0, 0, 0]],
    'partial': [[1, 0, 1, 0, 0, 0, 0, 0], [1, 1, 0, 0, 0, 0, 0, 0]],
    'asymmetric': [[1, 2, 3, 0, 0, 0, 0, 0], [1, 2, 0, 1, 2, 0, 0, 0]],
    'emptyPair': [[0] * 8, [0] * 8],
}
METRIC_WORKER = """
import hashlib, json, resource, signal, sys
resource.setrlimit(resource.RLIMIT_CPU, (4, 5))
resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
signal.alarm(7)
payload = json.load(sys.stdin)
source = payload['metric']
if hashlib.sha256(source.encode()).hexdigest() != '1cd910497292bc535632f6ce812df410eecfd56b650df50ec41c4c903b0c2ccb':
    raise SystemExit('Unexpected function')
sys.path.append('/opt/anaconda3/lib/python3.12/site-packages')
import numpy as np
scope = {'__builtins__': {}, 'np': np}
exec(compile(source, '<pinned-segmentation-metric>', 'exec', dont_inherit=True), scope)
values = {}
for k, pair in payload['masks'].items():
    arrays = [np.asarray(x, dtype=np.int64).reshape(2,2,2) for x in pair]
    output = scope['segmentation_metrics'](*arrays)
    values[k] = {key: float(v) for key, v in output.items()}
print(json.dumps(dict(python=sys.version.split()[0], numpy=np.__version__, values=values), allow_nan=False))
"""


def check_synthetic(runs):
    """Recalculate reference outputs via foreground set operations."""
    expected = {}
    for name, (pred, true) in MASKS.items():
        a = {i for i, v in enumerate(pred) if v}
        b = {i for i, v in enumerate(true) if v}
        hit = len(a & b)
        expected[name] = dict(dice=2 * hit / (len(a) + len(b) + 1e-8),
                              iou=hit / (len(a | b) + 1e-8),
                              precision=hit / (len(a) + 1e-8), recall=hit / (len(b) + 1e-8))
    if sorted(runs) != sorted(PINNED_NOTEBOOKS):
        raise ValueError('Unexpected notebook set')
    for name, run in runs.items():
        if run['values'] != expected or run['functionSha256'] != PINNED_METRIC:
            raise ValueError(f'Unexpected synthetic result in {name}')
    return dict(calls=len(runs) * len(expected), outputsPerCall=4, independentValues=expected)


def notebook_probe(directory):
    import hashlib
    import subprocess
    from ast import parse, get_source_segment, FunctionDef

    profile = Path(__file__).with_name('integrity_runtime.sb').read_bytes()
    if hashlib.sha256(profile).hexdigest() != PINNED_PROFILE:
        raise ValueError('Sandbox profile changed. Reassess it before use.')
    command = ['/usr/bin/sandbox-exec', '-p', profile.decode(),
               '/opt/anaconda3/bin/python3.12', '-I', '-S', '-B', '-c', METRIC_WORKER]
    runs = {}
    for name, (cell_no, digest) in PINNED_NOTEBOOKS.items():
        path = directory / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 500000:
            raise ValueError(f'Invalid reviewed file {name}')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError(f'Unexpected notebook hash for {name}')
        cell = ''.join(json.loads(raw)['cells'][cell_no - 1]['source'])
        fn = next(item for item in parse(cell).body
                  if isinstance(item, FunctionDef) and item.name == 'segmentation_metrics')
        metric = get_source_segment(cell, fn)
        if hashlib.sha256(metric.encode()).hexdigest() != PINNED_METRIC:
            raise ValueError('Reviewed function changed')
        run = subprocess.run(command, cwd='/private/tmp', capture_output=True, timeout=10,
                             input=json.dumps(dict(metric=metric, masks=MASKS)).encode(),
                             env={'PATH': '/usr/bin', 'HOME': '/nonexistent',
                                  'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1'})
        if run.returncode:
            raise RuntimeError('Isolated metric probe failed. ' + run.stderr.decode(errors='replace')[-600:])
        runs[name] = dict(json.loads(run.stdout), cell=cell_no, sha256=digest, functionSha256=PINNED_METRIC)
    check_synthetic(runs)
    return runs


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('proof', type=Path)
    parser.add_argument('--notebooks', type=Path, help='Rerun the pinned synthetic metric tests on macOS')
    args = parser.parse_args()
    proof = json.loads(args.proof.read_text(encoding='utf-8'))
    if 'metricProbe' in proof:
        run = proof['metricProbe']
        if run['masks'] != MASKS or check_synthetic(run['runs']) != run['summary']:
            raise SystemExit('Synthetic check mismatch')
        if args.notebooks:
            fresh = notebook_probe(args.notebooks)
            if check_synthetic(fresh) != run['summary']:
                raise SystemExit('Synthetic run mismatch')
            print('Reran 18 isolated metric calls on synthetic masks.')
    output = replay(proof['inputs'])
    if json.dumps(output, sort_keys=True) != json.dumps(proof['results'], sort_keys=True):
        raise SystemExit('Replay differs from recorded aggregate checks.')
    print(f"Replayed {len(output)} cases. Independent training runs are outside this check.")
