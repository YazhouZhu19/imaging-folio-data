"""Recompute diagnostic metrics and inspect JATS evidence, without running third-party code.

Inputs are local JATS files and an optional, separately reviewed repository evidence
ledger (keyed by DOI). Only the latter can assert that a code file was inspected.
All metric and denominator checks are descriptive. None can trigger removal.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

if __package__:
    from .integrity_repro import recompute
else:
    from integrity_repro import recompute


def words(element):
    return ' '.join(''.join(element.itertext()).split()) if element is not None else ''


def prose(element):
    """Skip floats, bibliography, TeX, captions and supplementary links."""
    if element is None or element.tag in ('fig', 'table-wrap', 'ref-list', 'supplementary-material',
                                          'disp-formula', 'tex-math', 'caption', 'inline-formula'):
        return ''
    if element.tag == 'p':
        return ' '.join(((element.text or '') + ''.join(
            ('' if c.tag in ('fig', 'table-wrap', 'disp-formula', 'inline-formula') else words(c))
            + (c.tail or '') for c in element)).split())
    return ' '.join(prose(c) for c in element)


def table_rows(table):
    # Fill rowspan cells before aligning a value with its metric label.
    spans = {}
    for row in table.iter('tr'):
        if any(cell.get('colspan', '1') != '1' for cell in row):
            spans.clear()
            continue
        cells = []
        for cell in row:
            if cell.tag not in ('th', 'td'):
                continue
            while len(cells) in spans:
                cells.append(spans[len(cells)][0])
            n = cell.get('rowspan', '1')
            value = re.split(r'\\documentclass', words(cell))[0].strip()
            if n.isdigit() and 1 < int(n) <= 1000:
                spans[len(cells)] = value, int(n)
            cells.append(value)
        spans = {k: (v, n-1) for k, (v, n) in spans.items() if n > 1}
        if cells:
            yield cells


def heading(text):
    if re.match(r'^(FP|FN),', text):
        return 'rate'
    text = re.sub(r'[.,(\[↑↓±%].*', '', text.lower())
    text = re.sub(r'[-\s]+', ' ', text).strip()
    text = re.sub(r'^(?:number of (?:ai correctly detect )?|oof |macro |mean |micro )', '', text)
    return {'ppv': 'precision', 'sensitivity': 'recall', 'dsc': 'dice', 'f1 score': 'f1',
            'bal': 'ba', 'overall accuracy': 'accuracy', 'number of ai correctly detect': 'tp',
            'ai correctly detect': 'tp'}.get(text, text)


def score(value, header):
    m = re.match(r'^(\d+(?:\.\d+)?|\.\d+)\s*(%)?(?:$|\s*[\[(±])', value)
    if not m:
        return
    v = float(m[1])
    pct = m[2] or ('%' in header.split('(')[0] or '(%)' in header)
    if not pct and 1 < v < 2:
        return  # Ambiguous unit
    scale = 100 if pct or v > 1 else 1
    if v <= scale:
        return v / scale, .5 * 10**-len(m[1].partition('.')[2]) / scale


def tests_for_rows(table, caption=''):
    """Yield family, human-readable example and whether manual follow-up may be useful."""
    rows = list(table_rows(table))
    if len(rows) < 2:
        return
    h = [heading(t) for t in rows[0]]
    keys = {k for k in h if h.count(k) == 1}
    for j, row in enumerate(rows[1:], 1):
        if len(row) != len(h):
            continue
        raw = dict(zip(h, row))
        scores = {k: score(raw[k], rows[0][h.index(k)]) for k in keys}
        def compare(family, detail, k, target, margin=0, upper=False):
            value, rounding = scores[k]
            op = '≤' if upper else '='
            gap = (value-target if upper else abs(value-target)) - rounding - margin
            return family, (f'row {j}, {detail} gives {k.upper()} {op} {target:.4f} '
                            f'(reported {value:.4f})'), gap > .0010001
        if {'tp', 'fp', 'fn'} <= keys and all(raw[k].isdigit() for k in ('tp','fp','fn')):
            counts = {k: int(raw[k]) for k in ('tp','fp','fn','tn') if k in keys and raw[k].isdigit()}
            if not counts['tp'] + counts['fn']:
                continue
            result = recompute(dict(counts, tn=counts.get('tn', 0)))
            if 'tn' in counts:
                result['prevalence'] = (counts['tp'] + counts['fn']) / sum(counts.values())
            else:
                result = {k:v for k,v in result.items() if k in ('precision','recall','f1')}
            detail = '/'.join(counts).upper() + ' ' + '/'.join(map(str, counts.values()))
            for k in ('f1', 'accuracy', 'precision', 'recall', 'specificity', 'npv', 'prevalence'):
                if scores.get(k) and k in result:
                    yield compare('count-derived metrics', detail, k, result[k])
            if not any(scores.get(k) for k in result):
                cap = caption or words(table.find('caption'))
                m = re.search(r'(\d+)[- ]record evaluation', cap)
                if m and 'tn' in counts:
                    yield 'matrix totals', f'row {j}, {detail} sums to {sum(counts.values())} (N={m[1]})', sum(counts.values()) != int(m[1])
            continue
        # Concavity makes these upper bounds for means with the same weights.
        # Different classes, subsets, thresholds, or soft vs hard masks can break the relation.
        if all(scores.get(k) for k in ('precision','recall','f1')):
            (p, dp), (r, dr) = scores['precision'], scores['recall']
            if p+r > 0:
                yield compare('F1 bounds', f'P/R {p:g}/{r:g}', 'f1', 2*p*r/(p+r), 2*(dp+dr), True)
        if all(scores.get(k) for k in ('ba','recall','specificity')):
            (r, dr), (s, ds) = scores['recall'], scores['specificity']
            yield compare('balanced accuracies', f'sensitivity/specificity {r:g}/{s:g}', 'ba', (r+s)/2, (dr+ds)/2)
        for prefix in ('', 'cup ', 'disc '):
            dice, iou = prefix+'dice', prefix+'iou'
            if scores.get(dice) and scores.get(iou):
                x, dx = scores[iou]
                yield compare('Dice bounds', f'{iou} {x:g}', dice, 2*x/(1+x), 2*dx, True)
        for key, cell in zip(rows[0], row):
            denom = re.search(r'\bn\s*=\s*([0-9,]+)', key, re.I)
            part = re.fullmatch(r'([0-9,]+)\s*\(\s*([0-9]+(?:\.\d+)?)\s*%\s*\)', cell)
            if part and denom:
                yield from percentage(part[1], denom[1], part[2], f'row {j}, ')


def percentage(n, d, pct, detail=''):
    if not all(x.replace(',', '').isdigit() for x in (n, d)):
        return
    n, d = [int(x.replace(',', '')) for x in (n, d)]
    if d and n <= d and float(pct) <= 100:
        gap = abs(100*n/d - float(pct)) - .5*10**-len(pct.partition('.')[2])
        yield 'percentages', f'{detail}{n}/{d} = {100*n/d:.2f}% (reported {pct}%)', gap > .1


def paired_percentages(text):
    count = r'([0-9]{1,3}(?:,\d{3})+|\d{1,9})'
    rate = r'(\d{1,3}(?:\.\d+)?)\s*%(?!\s*(?:CI|confidence|CrI|credible))'
    join = r'\s*[/]\s*'
    for m in re.finditer(r'(?<![\d,./])'+count+join+count+r'\s*[(;,:]\s*'+rate, text):
        yield from percentage(*m.groups())
    for m in re.finditer(r'(?<![\d.])'+rate+r'\s*\(\s*'+count+join+count+r'\s*\)', text):
        yield from percentage(m[2], m[3], m[1])


def interval_tests(text):
    # Restrict checks to cells that actually contain a point and a pair of limits.
    # A bootstrap estimate can legitimately be outside its interval.
    val = r'([-−]?(?:\d+\.\d+|\.\d+))'
    m = re.fullmatch(val+r'\s*%?\s*[(\[]\s*'+val+r'\s*%?\s*(?:–|-|to|,)\s*'+val+r'\s*%?\s*[)\]]', text)
    if m:
        x, lo, hi = (float(k.replace('−','-')) for k in m.groups())
        yield 'interval checks', f'point {x:g} and limits {lo:g} to {hi:g}', not lo <= x <= hi


def findings(article):
    for wrap in article.iter('table-wrap'):
        label = words(wrap.find('label')).strip('. ').title() or 'Table'
        cap = words(wrap.find('caption'))
        if re.search(r'literature|previously published|prior work', cap, re.I):
            continue
        for t in wrap.iter('table'):
            for x in tests_for_rows(t, cap):
                yield label, wrap.get('id'), x
            for cell in t.iter('td'):
                for x in paired_percentages(words(cell)):
                    yield label, wrap.get('id'), x
                for x in interval_tests(words(cell)):
                    yield label, wrap.get('id'), x
    for x in paired_percentages(prose(article.find('body'))):
        yield 'Text', None, x


def describe_checks(article):
    tests = list(findings(article))
    if not tests:
        return '', 0, None, False
    order = ['count-derived metrics', 'matrix totals', 'balanced accuracies', 'F1 bounds',
             'Dice bounds', 'percentages', 'interval checks']
    counts = Counter(x[2][0] for x in tests)
    overview = ', '.join(f'{k} ({counts[k]})' for k in order if counts[k])
    # Highlight every discrepancy type, preferring direct counts to weaker mean relationships.
    followups = [x for x in tests if x[2][2]]
    sample = min(followups or tests, key=lambda x: order.index(x[2][0]))
    table, anchor, (family, detail, _) = sample
    suffix = (f'{len(followups)} outside the screening tolerance.' if followups
              else 'No discrepancy in these checks.')
    summary = f'Checked {overview}. {table}, {detail}. {suffix}'
    if counts['Dice bounds'] or counts['F1 bounds']:
        summary += ' Bounds assume the same masks or decisions and averaging weights.'
    if counts['interval checks'] and counts['interval checks'] == len(tests):
        summary += ' This checks ordering only.'
    return summary, len(tests), anchor, any(x[2][0] in ['count-derived metrics', 'matrix totals'] for x in followups)


def check_article(record, data, note):
    a = ET.fromstring(data)
    doi = words(a.find('.//article-id[@pub-id-type="doi"]')).lower()
    if doi and record.get('doi') and doi != record['doi'].lower():
        raise ValueError(f'Unexpected article DOI for {record["id"]}')
    root = 'https://pmc.ncbi.nlm.nih.gov/articles/' + record['pmcid'] + '/'
    is_abstract = a.get('article-type') == 'abstract' or not words(a.find('body'))
    descriptive = a.get('article-type','').startswith('case') or note.get('descriptive')
    synthesis = a.get('article-type') == 'review-article'
    intro = 'Conference abstract only. ' if is_abstract else ''
    tables = len(a.findall('.//table-wrap'))
    supplements = len(a.findall('.//supplementary-material'))
    if not is_abstract:
        intro = (f'Full text with {tables} table{"s" if tables != 1 else ""} and '
                 f'{supplements} listed supplementary item{"s" if supplements != 1 else ""}. ')
    detail = note.get('scope', '')
    if not detail:
        sec = [words(s.find('title')) for s in a.findall('./body/sec') if words(s.find('title'))]
        detail = ', '.join(s[:48] for s in sec[:4]) + '.' if sec else record['title']
    cp = prose(a.find('body'))+' '+prose(a.find('back'))
    code = 'No study implementation identified in the article links.'
    if is_abstract:
        code = 'No implementation or prediction file identified in the abstract.'
    elif descriptive:
        code = 'Clinical account without a separate model implementation to test.'
    elif synthesis:
        code = 'Evidence synthesis. Evaluation would require the underlying studies.'
    elif re.search(r'(?:code|scripts)\b.{0,95}\brequest', cp, re.I):
        code = 'The authors indicate that code can be requested. No source files were obtained through that route.'
    elif re.search(rb'(?:github\.com/|gitlab\.com/)', data, re.I):
        code = 'Repository links appear in the text. A complete study implementation was not verified.'
    elif re.search(rb'kaggle\.com|figshare\.com|zenodo\.org|huggingface\.co', data, re.I):
        code = 'External data or models are cited. A complete analysis pipeline was not verified.'
    summary, checks, anchor, flag = describe_checks(a)
    if note.get('replace'):
        summary, checks, anchor = '', 0, None
    if note.get('reproduction'):
        summary = (note['reproduction'] + ' ' + summary).strip()
        checks += int(note.get('calculations', 0))
    if not summary:
        if is_abstract:
            summary = 'No complete methods or analysis inputs in this abstract.'
        elif descriptive:
            summary = 'This case narrative has no independently repeatable model benchmark.'
        elif synthesis:
            summary = 'No new experimental run identified in this review.'
        else:
            summary = 'No direct recomputation from the available counts or predictions. Independent rerun unverified.'
    elif not is_abstract and not descriptive and not synthesis:
        summary += ' No model rerun.'
    links = list(note.get('links', []))
    if anchor:
        links.append({'label':'Checked table', 'url':root + '#' + anchor})
    return {'fullText':intro + detail, 'code':note.get('code', code),
            'reproduction':summary, 'calculations':checks,
            'recommendation':'review' if flag or note.get('review') else 'retain', 'links':links}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('records', type=Path)
    parser.add_argument('xml_dir', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--notes', type=Path, help='Reviewed notes keyed by lowercase DOI')
    args = parser.parse_args()
    notes = json.loads(args.notes.read_text()) if args.notes else {}
    out = {}
    for record in json.loads(args.records.read_text()):
        if record.get('kind') != 'paper' or not re.fullmatch(r'PMC\d+', record.get('pmcid') or ''):
            continue
        data = (args.xml_dir / (record['pmcid'] + '.xml')).read_bytes()
        out[record['id']] = check_article(record, data, notes.get((record.get('doi') or '').lower(), {}))
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
