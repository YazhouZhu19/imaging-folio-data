"""Replay the ten dated reviews with the Python standard library.

Run `python3 scripts/priority_number_checks.py` for arithmetic on published inputs.
Add `--sources DIRECTORY` to require the original files named in the evidence file.
This second mode checks every SHA-256 before reading the JATS and two workbooks.
PDF and figure values are manual transcriptions bound to the reviewed bytes.
The replay never runs third-party code, changes an admission or contacts a host.
"""
import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from statistics import mean
import xml.etree.ElementTree as ET
from zipfile import ZipFile

PROOF = Path(__file__).resolve().parents[1] / 'eval' / 'priority-numbers.json'
SHOULDER = 'doi:10.1002/ars2.70124'
PERFUSION = 'doi:10.3390/diagnostics16182979'
CARDIAC = 'doi:10.1016/j.ijcrp.2026.200712'
MIGRAINE = 'doi:10.3389/fneur.2026.1848551'
RADIOMICS = 'doi:10.1136/jitc-2026-015224'
REPORTS = 'doi:10.1109/tmi.2026.3735241'
BRAIN, GALA, DHA, DICE = ('arxiv:' + k for k in ('2609.23026', '2611.37515', '2612.24295', '2612.35162'))
IDS = {SHOULDER, PERFUSION, CARDIAC, MIGRAINE, RADIOMICS, REPORTS, BRAIN, GALA, DHA, DICE}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def shoulder(x):
    # No surgery is the positive class. Axes label rows as actual outcomes.
    (tp, fn), (fp, tn) = x['matrix']
    pct = lambda v: round(100 * v, 2)
    return {
        'overallPct': pct((tp + tn) / (tp + tn + fp + fn)),
        'axisBalancedPct': pct(mean((tp / (tp + fn), tn / (tn + fp)))),
        'captionBalancedPct': pct(mean((tp / (tp + fp), tn / (tn + fn)))),
        'captionSensitivityPct': pct(tp / (tp + fp)),
        'captionSpecificityPct': pct(tn / (tn + fn)),
        'f1Pct': pct(2 * tp / (2 * tp + fp + fn)),
        'roundsToReportedAsBalanced': round(50 * (tp / (tp + fn) + tn / (tn + fp))) == x['reportedGlobalPct']
    }


def perfusion(x):
    """Crude infarction OR. Do not apply to the adjusted or continuous models."""
    first, second = x['groups']
    a, c = x['events']
    missing = first + second - x['evaluated']
    require(0 <= missing <= 50 and min(a, c, first - a - missing, second - c - missing) > 0,
            'Unexpected group margins')
    observed, exclusions, hypothetical = [], [], []
    for lost in range(missing + 1):
        n, m = first - lost, second - (missing - lost)
        odds = a * (m - c) / (c * (n - a))
        exclusions.append(odds)
        if all(abs(100 * count / size - pct) <= 0.0500001
               for count, size, pct in zip([a, c], [n, m], x['ratesPct'])):
            observed.append(([n, m], odds))
        # Sensitivity analysis only. The methods explicitly exclude these cases.
        for i in range(lost + 1):
            for j in range(missing - lost + 1):
                hypothetical.append((a + i) * (second - c - j) / ((c + j) * (first - a - i)))
    require(len(observed) == 1, 'Published percentages do not identify unique group sizes')
    sizes, odds = observed[0]
    def limits(series):
        return [round(min(series), 2), round(max(series), 2)]
    possible = exclusions + hypothetical
    return dict(evaluable=sizes, oddsRatio=round(odds, 2), exclusionSplits=len(exclusions),
                exclusionRange=limits(exclusions), hypotheticalSplits=len(hypothetical),
                imputationRange=limits(hypothetical),
                anyMatch=any(abs(y - x['reportedUnadjustedOR']) <= 0.005001
                             for v in possible for y in (v, 1/v)))


def check_metrics(values, n):
    """Compare five threshold metrics only. AUC needs predictions at multiple thresholds."""
    _, sensitivity, specificity, accuracy, ppv, npv = values
    neg, pos = n
    tp, tn = round(sensitivity * pos), round(specificity * neg)
    ratios = [tp / pos, tn / neg, (tp + tn) / (pos + neg), tp / (tp + neg - tn), tn / (tn + pos - tp)]
    require(all(abs(a - b) <= .000005001 for a, b in zip(ratios, values[1:])), 'Metric mismatch')
    return [tp, tn]


def compute(key, x):
    if 'conflicts' in x:
        require(all(total != a + b for total, a, b in x['conflicts']), 'Resolved conflict in fixture')
    if key == SHOULDER:
        return shoulder(x)
    if key == PERFUSION:
        return perfusion(x)
    if key == CARDIAC:
        rows = x['totalGroup1Group2TotalPct']
        start, excluded = x['flow']
        low, high = x['endpointGroups']
        fn, tp = x['primaryEvents']
        require(start - excluded == low + high, 'Primary group counts disagree')
        return dict(cohort=low + high, inconsistent=sum(t != a + b for t, a, b, p in rows),
                    fits=[d for d in range(1, start + 1) if all(abs(t * 100/d-p) <= .0500001
                                                                for t, a, b, p in rows)],
                    deathSubtotal=sum(x['deathCounts'][1:]), deathAtRisk=sum(x['figureDeathGroups']),
                    sensitivityPct=round(100 * tp / (fn + tp), 1),
                    specificityPct=round(100 * (low - fn) / (low + high - fn - tp), 1))
    if key == MIGRAINE:
        a, b = x['groups']
        total, first, second = x['conflicts'][1]
        return dict(diagnosisPct=round(100 * a / (a + b), 1), observedPct=round(first * 100/a, 1),
                    hypotheticalCount=total - second, hypotheticalPct=round((total - second) * 100/a, 1))
    if key == RADIOMICS:
        pair = x['negativePositive'][1]
        tp, tn = check_metrics(x['finalValidation'], pair)
        return dict(truePositive=tp, trueNegative=tn, validationPct=round(100 * (tp + tn) / sum(pair), 2))
    if key in (BRAIN, DHA):
        a, b = ('online', 'noOnline') if key == BRAIN else ('dha', 'tir')
        return dict(deltas=[round(p-q, 2) for p, q in zip(x[a], x[b])])
    if key == GALA:
        return dict(means=[round(mean(x[k]), 3) for k in ('galaS', 'galaB')])
    if key == DICE:
        return dict(deltas=[round(x['randomInherited'] - x['randomScratch'], 3),
                            round(x['taylor'] - x['randomInherited'], 3)])
    require(key == REPORTS, 'Unknown priority case')
    return {'reportedOnly': x, 'rerun': False}


def read_source(root, source):
    name = source['file']
    require(re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_.-]+', name), 'Invalid source name')
    f = root / name
    require(not f.is_symlink() and 0 < f.stat().st_size <= 30_000_000, 'Invalid local source')
    raw = f.read_bytes()
    require(sha256(raw).hexdigest() == source['sha256'], 'Source differs from reviewed file ' + name)
    return raw


def article_tables(raw, doi):
    require(b'<!ENTITY' not in raw, 'Unexpected entity')
    a = ET.fromstring(raw)
    require(a.findtext('./front/article-meta/article-id[@pub-id-type="doi"]', '').lower() == doi,
            'Unexpected article DOI')
    return [[[' '.join(''.join(e.itertext()).split()) for e in row] for row in t.findall('.//tr')]
            for t in a.findall('.//table-wrap')]


def extract_counts(rows, total_last=False):
    out = []
    for row in rows:
        if len(row) < 4:
            continue
        cells = [row[3], row[1], row[2]] if total_last else row[1:4]
        matches = [re.fullmatch(r'([\d,]+) \(([\d.]+)%?\)', c) for c in cells]
        if all(matches):
            out.append([*(int(m[1].replace(',', '')) for m in matches), float(matches[0][2])])
    return out


def sheet(raw):
    with ZipFile(BytesIO(raw)) as book:
        require(sum(i.file_size for i in book.infolist()) <= 2_000_000, 'Unexpected workbook size')
        def xml(file):
            data = book.read('xl/' + file)
            require(b'<!ENTITY' not in data, 'Unexpected entity')
            return ET.fromstring(data)
        strings = [''.join(node.itertext()) for node in xml('sharedStrings.xml')]
        data = xml('worksheets/sheet1.xml')
        require(data.find('.//{*}f') is None, 'Worksheet contains formulas')
        cells = {}
        for c in data.findall('.//{*}c'):
            v = c.findtext('{*}v')
            if v is not None:
                cells[c.get('r')] = strings[int(v)] if c.get('t') == 's' else v
        return cells


def workbook_checks(files, table, x):
    cohorts = sheet(files['jitc-14-9-s002.xlsx'])
    values = sheet(files['jitc-14-9-s006.xlsx'])
    counts = [int(re.search(r'n\s*=\s*(\d+)', cohorts[col+'3'])[1]) for col in 'BCEFHIKLNOQR']
    groups = [counts[i:i+2] for i in range(0, len(counts), 2)]
    require(groups == x['negativePositive'], 'Supplementary cohort margins differ')
    def row(i):
        return [float(values[c+str(i)]) for c in 'CDEFGH']
    require(row(261) == x['finalValidation'], 'Validation row changed')
    for i in range(9):
        for j in range(5):
            for k, group in enumerate(groups):
                metrics = row(4 + 32*i + 6*j + k)
                check_metrics(metrics, group)
                if j == 0:
                    printed = table[1 + 6*i + k][-6:]
                    require(all(abs(v - float(w)) <= .00050001 for v, w in zip(metrics, printed)),
                            'XGBoost table differs from supplement')
    blocks = [[v for i in range(start, end+1) for v in row(i)] for start, end in x['repeatRows']]
    require(blocks[0] == blocks[1] and len(blocks[0]) == 144, 'Repeated benchmark changed')
    require(all(a != b for k in range(6) for a, b in zip(row(132+k), row(164+k))),
            'The XGBoost contrast changed')
    return dict(repeatedCells=144, xgboostDifferences=36, thresholdChecks=1350, tableComparisons=324)


def inspect_sources(root, key, record):
    files = {s['file']: read_source(root, s) for s in record['sources']}
    x = record['inputs']
    if 'pmcid' not in record:
        if key == REPORTS:
            item = json.loads(files['tmi-epmc.json'])['resultList']['result'][0]
            require(item['doi'].lower() == record['doi'] and record['repository'] in item['abstractText'],
                    'Abstract or repository differs')
        return {}
    tables = article_tables(files[record['pmcid'] + '.xml'], record['doi'])
    if key == RADIOMICS:
        return workbook_checks(files, tables[0], x)
    counts = extract_counts(tables[2] if key == MIGRAINE else tables[0], key == MIGRAINE)
    if key == CARDIAC:
        require(counts == x['totalGroup1Group2TotalPct'], 'Cohort table changed')
    else:
        conflicts = [v[:3] for v in counts if v[0] != v[1] + v[2]]
        require(conflicts == x['conflicts'], 'Group partitions changed')
    if key == PERFUSION:
        header, *rows = tables[0]
        group = [int(re.search(r'n = (\d+)', cell)[1]) for cell in header[2:4]]
        outcome = next(r for r in rows if r[0] == 'New infarction at discharge')
        effect = next(r for r in tables[2] if r[0] == 'Dichotomized perfusion deficit')
        require(group == x['groups'] and float(effect[1].split()[0]) == x['reportedUnadjustedOR'],
                'Perfusion estimate changed')
        require(outcome[2:4] == [f'{n} ({p}%)' for n, p in zip(x['events'], x['ratesPct'])],
                'Infarction table changed')
    return dict(partitionRows=len(counts))


def replay(proof, sources=None):
    records = proof['records']
    require(proof['version'] == 1 and set(records) == IDS, 'Expected ten dated reviews')
    out = {}
    for key, item in records.items():
        require(item['outcome'] == ('removed' if key == PERFUSION else 'review'), 'Unexpected disposition')
        require(item['sources'] and all(re.fullmatch(r'[a-f0-9]{64}', s['sha256'])
                and s['url'].startswith('https://') for s in item['sources']), 'Invalid proof source')
        values = compute(key, item['inputs'])
        if key == PERFUSION:
            require(not values['anyMatch'] and len(item['inputs']['conflicts']) >= 2,
                    'High-risk basis needs re-evaluation')
        if sources is not None:
            values.update(inspect_sources(sources, key, item))
        out[key] = values
    return {'checked': proof['checked'], 'sourceFilesChecked': sum(len(v['sources']) for v in records.values())
            if sources is not None else 0, 'calculations': out}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sources', type=Path, help='Directory of exact original bytes for all 15 named files')
    args = parser.parse_args()
    print(json.dumps(replay(json.loads(PROOF.read_bytes()), args.sources), indent=2))
