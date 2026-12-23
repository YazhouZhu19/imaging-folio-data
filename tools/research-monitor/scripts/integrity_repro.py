"""Offline checks for reported metrics, linked repositories, and supplied evaluation records.

A match is specific to the claim being checked. Never run or import project code.
See docs/integrity-repro.md for the protocol and evidence requirements.
"""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import html
import json
import math
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit


METRIC = r'(?:accuracy|precision|recall|sensitivity|specificity|PPV|NPV|F1(?:[- ]score)?|Dice(?: (?:score|coefficient))?|DSC|IoU|AUROC|ROC[- ]AUC|AUC)'
VALUE = r'(?:\d{1,3}(?:\.\d{1,8})?|\.\d{1,8})(?:\s*%)?'
JOIN = r'\s*(?:(?:is|was|of|at|=|:|\()\s*){0,2}'
CLAIM = re.compile(
    rf'(?<![\w-])(?P<metric>{METRIC})\b{JOIN}(?P<value>{VALUE})(?![\w/%]|\.\d)'
    rf'|(?<![\w.+/−-])(?P<reverse>{VALUE})\s+(?P<name>{METRIC})\b', re.I)
COUNTS = re.compile(
    rf'\b(?P<metric>accuracy|precision|recall|sensitivity|specificity|PPV|NPV)\b'
    rf'(?: in (?:controls|patients|cases))?{JOIN}'
    r'(?:(?P<pct>\d{1,3}(?:\.\d{1,6})?\s*%)\s*[\[(]\s*(?P<n>\d{1,8})\s*/\s*(?P<d>\d{1,8})(?=[\]);])'
    r'|(?P<num>\d{1,8})\s*/\s*(?P<den>\d{1,8})\s*[\[(](?P<other>\d{1,3}(?:\.\d{1,6})?\s*%)[\])])', re.I)
MATRIX = re.compile(r'\b((?:(?:TP|TN|FP|FN)/){3}(?:TP|TN|FP|FN))\s*[:=]\s*'
                    r'((?:\d{1,8}/){3}\d{1,8})(?![\d/]|\.\d)', re.I)
AMBIGUOUS = re.compile(r'\b(?:estimat\w*|adjusted|mean|averag\w*|weighted|balanced|pooled|bootstrap\w*|'
                       r'cross[- ]validat\w*|macro|micro|folds?|median|increase\w*|improve\w*|gain\w*|'
                       r'not|example|illustrati\w*|hypothetical|simulat\w*|target|expected|baseline|vs|versus)\b', re.I)
REPO = re.compile(r'(?<![\w.])https?://(?:www\.)?github\.com/([a-z0-9-]+/[a-z0-9_.-]+)', re.I)
PUBLIC_ID = re.compile(r'https?://(?:(?:dx\.)?doi\.org/(10\.\d{4,9}/[^\s?#]+)|'
                       r'(?:www\.)?arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?)$', re.I)
DATASET = re.compile(r'\b(?:BraTS[- ]?20\d\d|ISIC[- ]?20\d\d|LUNA16|CheXpert|MIMIC-CXR|NIH ChestX-ray14|'
                     r'Synapse|KiTS(?:19|21|23)|ACDC|BUSI|CAMELYON(?:16|17)|DRIVE|ISLES[- ]?20\d\d)\b', re.I)


def clean(value):
    return ' '.join(html.unescape(re.sub('<[^<>]{1,100}>', ' ', value or '')).split())


def safe_url(value):
    try:
        parsed = urlsplit(value)
        if (parsed.scheme in ('https', 'http') and parsed.hostname and not parsed.username
                and not parsed.password and not re.search(r'[\x00-\x20\\]', value)):
            return value
    except (TypeError, ValueError, AttributeError):
        pass
    return ''


def repo_key(value):
    return re.sub(r'\.git$', '', value.rstrip('.').lower())


def metric_name(name):
    key = re.split('[ -]', name.lower())[0]
    return {'ppv': 'precision', 'sensitivity': 'recall', 'dsc': 'dice', 'auroc': 'auc', 'roc': 'auc'}.get(key, key)


@dataclass(frozen=True)
class Claim:
    metric: str
    value: float
    rounding: float
    start: int
    end: int


def claim(name, raw, match):
    scale = 100 if '%' in raw else 1
    token = raw.strip('% ')
    value = float(token) / scale
    if value > 1 or (scale == 1 and '.' not in token):
        return None  # No implicit percent units or ambiguous integer scores.
    rounding = 0.5 * 10 ** (-len(token.partition('.')[2])) / scale
    return Claim(metric_name(name), value, rounding, match.start(), match.end())


def extract(text):
    for m in CLAIM.finditer(text):
        if re.match(r'\s*(?:[–—-]\s*\d|percentage points|points|\+/-|±|/|[eE][+−-]?\d)', text[m.end():]):
            continue
        c = claim(m['metric'] or m['name'], m['value'] or m['reverse'], m)
        if c:
            yield c


def recompute(counts):
    if not isinstance(counts, dict) or set(counts) != {'tp', 'tn', 'fp', 'fn'} or not all(
            type(n) is int and 0 <= n < 10**10 for n in counts.values()):
        return {}
    tp, tn, fp, fn = (counts[key] for key in ('tp', 'tn', 'fp', 'fn'))
    fractions = {
        'accuracy': (tp + tn, tp + tn + fp + fn), 'specificity': (tn, tn + fp),
        'recall': (tp, tp + fn), 'precision': (tp, tp + fp), 'npv': (tn, tn + fn),
        'f1': (2 * tp, 2 * tp + fp + fn), 'dice': (2 * tp, 2 * tp + fp + fn),
        'iou': (tp, tp + fp + fn),
    }
    return {key: n / d for key, (n, d) in fractions.items() if d}


def check_text(text, summary, emit):
    claims = list(extract(text))
    for m in COUNTS.finditer(text):
        c = claim(m['metric'], m['pct'] or m['other'], m)
        n, d = int(m['n'] or m['num']), int(m['d'] or m['den'])
        if not c or not d or (1 <= n <= 12 and 1900 <= d <= 2100):
            continue  # Ambiguous month/year.
        if AMBIGUOUS.search(text[max(0, m.start() - 42):m.start()]):
            continue
        summary['fractionChecks'] += 1
        gap = abs(c.value - n / d) - c.rounding
        if gap > 1e-10:
            direct = not AMBIGUOUS.search(text[max(0, m.start() - 120):m.end() + 65])
            severity = 'strong' if direct and d >= 20 and gap >= .05 - 1e-10 else 'review'
            emit('repro_fraction', severity,
                 f'{m["metric"]} {c.value:.6g} vs {n}/{d} = {n / d:.6g} after allowing for rounding.')
    for i in range(len(claims) - 2):
        group = claims[i:i + 3]
        scores = {c.metric: c for c in group}
        if set(scores) != {'precision', 'recall', 'f1'} or any(
                not re.fullmatch(r'[ ,|/]*(?:and\s+)?', text[a.end:b.start], re.I)
                for a, b in zip(group, group[1:])):
            continue
        # For the same weights the arithmetic mean is an upper bound even
        # when averaging per-class F1s. Different class/threshold choices
        # can explain a gap, so this test is always advisory.
        p, r, f = (scores[k] for k in ('precision', 'recall', 'f1'))
        limit = (p.value + r.value + p.rounding + r.rounding) / 2
        summary['f1Checks'] += 1
        if f.value - f.rounding > limit + 1e-10:
            emit('repro_f1', 'review',
                 f'Precision {p.value:.6g} and recall {r.value:.6g} bound F1 at {limit:.6g} for shared weights. '
                 f'Reported F1 {f.value:.6g}. Check averaging, thresholds and cohort.')
    for m in MATRIX.finditer(text):
        counts = dict(zip(m[1].lower().split('/'), map(int, m[2].split('/'))))
        values = recompute(counts)
        for c in claims:
            if c.metric not in values:
                continue
            gap = text[c.end:m.start()] if c.end <= m.start() else text[m.end():c.start]
            if len(gap) > 65 or re.search(r'(?<!\d)\.(?!\d)|\b(?:vs|versus)\b', gap, re.I):
                continue
            summary['matrixChecks'] += 1
            score = values[c.metric]
            if abs(c.value - score) > c.rounding + 1e-10:
                emit('repro_matrix', 'review',
                     f'{m[1]} = {m[2]} implies binary {c.metric} {score:.6g}, reported {c.value:.6g}. Check scope.')
    return claims


def unique_matrix(totals):
    """Recover counts from aggregate binary metrics, omitting ambiguous inversions."""
    if not isinstance(totals, dict) or set(totals) != {'n', 'accuracy', 'f1', 'precision'}:
        return {}
    n = totals['n']
    if type(n) is not int or not 0 < n < 10**10:
        return {}
    ranges = {}
    for name in ('accuracy', 'f1', 'precision'):
        raw = totals[name]
        if not isinstance(raw, str) or not re.fullmatch(r'[01]\.\d{1,18}', raw):
            return {}
        # Include displayed rounding and floating-point export noise.
        radius = Fraction(1, 2 * 10 ** len(raw.partition('.')[2])) + Fraction(1, 10**12)
        lo, hi = Fraction(raw) - radius, Fraction(raw) + radius
        if not 0 < lo < hi < 1:
            return {}
        ranges[name] = (lo, hi)

    def unique(lower, upper):
        return math.ceil(lower) if math.ceil(lower) == math.floor(upper) else None

    correct = unique(*(n * x for x in ranges['accuracy']))
    if correct is None or correct == n:
        return {}
    errors = n - correct
    tp = unique(*(errors * x / (2 * (1 - x)) for x in ranges['f1']))
    if tp is None or not 0 < tp <= correct:
        return {}
    predicted = unique(*(tp / x for x in reversed(ranges['precision'])))
    if predicted is None or not tp <= predicted <= tp + errors:
        return {}
    return {'tp': tp, 'tn': correct - tp, 'fp': predicted - tp, 'fn': errors - predicted + tp}


def compatible_protocol(protocol, independent):
    if not isinstance(protocol, dict) or protocol.get('aggregation') != 'binary':
        return False
    if not all(isinstance(protocol.get(key), str) and protocol[key].strip()
               for key in ('dataset', 'model', 'unit', 'positiveClass', 'revision', 'split')):
        return False
    digest = protocol.get('splitSha256')
    if independent or digest is not None:
        if not isinstance(digest, str) or not re.fullmatch('[a-fA-F0-9]{64}', digest):
            return False
    return (re.fullmatch('(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})', protocol['revision']) and
            type(protocol.get('threshold')) in (float, int) and 0 <= protocol['threshold'] <= 1)


def check_run(run, texts, summary, emit):
    """A curated record must identify the exact claim and comparable protocols."""
    quote = run.get('claim')
    source = safe_url(run.get('source'))
    protocol = run.get('claimProtocol')
    mode = run.get('mode')
    independent = mode == 'independent'
    if (not source or not isinstance(quote, str) or not quote or
            sum(t.count(quote) for t in texts) != 1 or not compatible_protocol(protocol, independent)
            or run.get('runProtocol') != protocol or not compatible_protocol(run.get('runProtocol'), independent)):
        return
    # Resolve against the original text too, preventing substring matches
    # such as 'accuracy 0.9' against 'accuracy 0.99'.
    scores = [c for t in texts if quote in t for c in extract(t)
              if t.index(quote) <= c.start and c.end <= t.index(quote) + len(quote)]
    inferred = 'totals' in run
    if inferred and ('counts' in run or independent or len(scores) != 1 or scores[0].metric not in ('recall', 'specificity')):
        return  # Never check a claim against the numbers used to derive it.
    counts = unique_matrix(run['totals']) if inferred else run.get('counts')
    values = recompute(counts)
    if len(scores) != 1 or scores[0].metric not in values:
        return
    c = scores[0]
    tolerance = run.get('tolerance') if independent else 0
    if independent:
        if not isinstance(run.get('operator'), str) or not run['operator'].strip():
            return
        if type(tolerance) not in (int, float) or not 0 <= tolerance <= .1:
            return
    elif mode != 'artifact':
        return
    score = values[c.metric]
    summary['runChecks'] += 1
    summary['independentChecks' if independent else 'artifactChecks'] += 1
    diff = abs(score - c.value) - c.rounding - tolerance
    evidence = (f'{"Imported independent run" if independent else "Supplied artifact"} for {c.metric} '
                f'gave {score:.6g}, reported {c.value:.6g}, tolerance {tolerance:.6g} plus rounding.')
    if inferred:
        evidence += f' Implied TP/TN/FP/FN = {counts["tp"]}/{counts["tn"]}/{counts["fp"]}/{counts["fn"]}.'
    if diff <= 1e-10:
        summary['runAgreements'] += 1
        emit('repro_rerun_match' if independent else 'repro_artifact_match', 'info', evidence, source)
    else:
        emit('repro_rerun_gap' if independent else 'repro_artifact_gap', 'review', evidence, source)


def match_claims(paper, texts, claims, summary, emit):
    # Repository descriptions can refer to another model, release or
    # partition. Compare only a shared named benchmark and a unique score.
    left, numbers = paper
    a = {v.lower() for v in DATASET.findall(left)}
    b = {v.lower() for t in texts for v in DATASET.findall(t)}
    if len(a) != 1 or b != a:
        return
    for c in claims:
        counterparts = [v for v in numbers if v.metric == c.metric]
        if len(counterparts) != 1 or sum(v.metric == c.metric for v in claims) != 1:
            continue
        actual = counterparts[0]
        summary['linkedMetricChecks'] += 1
        if abs(actual.value - c.value) > .05 + c.rounding + actual.rounding:
            emit('repro_link_gap', 'review',
                 f'{next(iter(a))} {c.metric} is {actual.value:.6g} in the abstract and {c.value:.6g} '
                 'in the linked project. Check run, split and version.')


def audit_repro(papers, projects, runs=()):
    """Scan raw papers + research signals, using bounded memory for project rows."""
    findings = []
    summary = Counter(dict.fromkeys((
        'papers', 'abstracts', 'projects', 'projectDescriptions', 'readmeExcerpts', 'papersWithScores',
        'projectsWithScores', 'explicitPairs', 'linkedMetricChecks', 'fractionChecks', 'matrixChecks',
        'f1Checks', 'runRecords', 'runChecks', 'independentChecks', 'artifactChecks', 'runAgreements',
        'strong', 'review', 'info', 
        'paperRecomputed', 'githubRecomputed', 'paperChecks', 'githubChecks', 'projectMaterials',
    ), 0))
    supplied = defaultdict(list)
    for run in runs:
        summary['runRecords'] += 1
        if isinstance(run, dict) and isinstance(run.get('id'), str):
            supplied[run['id']].append(run)
    index = defaultdict(set)
    evidence = {}
    def operations():
        return sum(summary[k] for k in ('fractionChecks', 'matrixChecks', 'f1Checks', 'linkedMetricChecks', 'runChecks'))

    for kind, rows in [('paper', papers), ('github', projects)]:
        for row in rows:
            if kind == 'github' and row.get('kind') != 'github':
                continue
            key = row['id']
            related = None

            def emit(rule, severity, message, source=None):
                finding = dict(id=key, kind=kind, rule=rule, severity=severity, evidence=message,
                               source=source or safe_url(row.get('url')))
                if related:
                    finding['relatedId'] = related
                findings.append(finding)
                summary[severity] += 1

            if kind == 'paper':
                summary['papers'] += 1
                texts = [clean(row.get('originalAbstract') or row.get('abstract'))]
                summary['abstracts'] += bool(texts[0])
            else:
                summary['projects'] += 1
                texts = [clean(row.get('summary')), clean(row.get('readmeExcerpt'))]
                summary['projectDescriptions'] += bool(texts[0])
                summary['readmeExcerpts'] += bool(texts[1])
                summary['projectMaterials'] += bool(any(texts))
            before = operations()
            claims = [c for t in dict.fromkeys(texts) if t for c in check_text(t, summary, emit)]
            for run in supplied.get(key, ()):
                check_run(run, texts, summary, emit)
            if kind == 'paper':
                summary['papersWithScores'] += bool(claims)
                summary['paperChecks'] += operations() - before
                summary['paperRecomputed'] += operations() > before
                for name in REPO.findall(texts[0]):
                    index['github:' + repo_key(name)].add(key)
                if (row.get('doi') and not key.lower().startswith('arxiv:')):
                    index['doi:' + row['doi'].lower()].add(key)
                if key.lower().startswith('arxiv:'):
                    index[re.sub('v[0-9]+$', '', key.lower())].add(key)
                if claims:
                    evidence[key] = (texts[0], claims)
                continue
            summary['projectsWithScores'] += bool(claims)
            links = set(index.get(key.lower(), ()))
            for url in row.get('relatedUrls') or ():
                m = PUBLIC_ID.fullmatch(url) if isinstance(url, str) else None
                if m:
                    links.update(index.get('doi:' + m[1].lower() if m[1] else 'arxiv:' + m[2], ()))
            summary['explicitPairs'] += len(links)
            for related in sorted(links):
                if claims and related in evidence:
                    match_claims(evidence[related], texts, claims, summary, emit)
            summary['githubChecks'] += operations() - before
            summary['githubRecomputed'] += operations() > before
    summary['unverifiedRuns'] = summary['runRecords'] - summary['runChecks']
    findings.sort(key=lambda v: (v['id'], v['rule'], v['source'], v['evidence']))
    return {'summary': dict(summary), 'findings': findings}


def archive_rows(root, label):
    manifest = json.loads((root / (label + '.json')).read_text(encoding='utf-8'))
    count = 0
    for shard in manifest['shards']:
        path = (root / shard['path']).resolve()
        if path.parent != (root / label).resolve():
            raise ValueError('Unexpected archive path')
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != shard['sha256']:
            raise ValueError(f'Incorrect checksum for {path}')
        records = json.loads(data)
        if len(records) != shard['count']:
            raise ValueError(f'Incomplete shard {path}')
        for record in records:
            count += 1
            yield record[1] if isinstance(record, list) else record
    if count != manifest['totalStored' if label == 'papers' else 'totalRecords']:
        raise ValueError(f'Incomplete {label} archive')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=Path('data'))
    parser.add_argument('--runs', type=Path, help='JSON array of reviewed evaluation records')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.output.resolve()
    labels = ('papers', 'research-signals')
    if (output in {(args.data / (label + '.json')).resolve() for label in labels}
            or output.parent in {(args.data / label).resolve() for label in labels}
            or (args.runs and output == args.runs.resolve())):
        parser.error('Output must differ from inputs')
    runs = json.loads(args.runs.read_text(encoding='utf-8')) if args.runs else []
    if not isinstance(runs, list):
        parser.error('--runs must hold an array')
    result = audit_repro(archive_rows(args.data, 'papers'), archive_rows(args.data, 'research-signals'), runs)
    result['sourceHashes'] = {key: hashlib.sha256((args.data / (name + '.json')).read_bytes()).hexdigest()
                              for key, name in zip(('papers', 'signals'), labels)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    f = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=args.output.parent, delete=False)
    try:
        with f:
            json.dump(result, f, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            f.write('\n')
        Path(f.name).replace(args.output)
    finally:
        Path(f.name).unlink(missing_ok=True)
    print(json.dumps(result['summary'], sort_keys=True))


if __name__ == '__main__':
    main()
