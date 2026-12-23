"""Inspect public tabular supplements without executing spreadsheets or retaining cell data."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import math
from pathlib import Path
import re
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

if __package__:
    from .integrity_fulltext import HOST, archive_rows, digest_for
else:
    from integrity_fulltext import HOST, archive_rows, digest_for

LIMIT = 48 * 1024 * 1024
PART = re.compile(r'([a-zA-Z0-9_.-]{1,200}\.(?:csv|tsv|xlsx))\?md5=([a-f0-9]{32})$', re.I)
RAND = re.compile(r'\bRAND(?:ARRAY|BETWEEN)?\s*\(', re.I)
ANNOTATOR = re.compile(r'\b(?:annotator|reviewer|reader|rater|radiologist|expert|observer|grader)[ _-]*([a-z]|\d+)\b', re.I)


def sources(row, meta):
    pmc = row['pmcid']
    if not digest_for(row, meta):
        return {}
    prefix = f's3://pmc-oa-opendata/{pmc}.1/'
    out = {}
    for s in meta.get('media_urls') or []:
        if isinstance(s, str) and s.startswith(prefix) and (m := PART.fullmatch(s[len(prefix):])):
            out[m[2].lower()] = (m[1], f'https://{HOST}/{pmc}.1/{m[1]}')
    return out


def get_file(checksum, source, cache, offline):
    target = cache / checksum
    if target.is_file():
        raw = target.read_bytes()
    else:
        if offline:
            return None
        with urllib.request.urlopen(urllib.request.Request(source, headers={
                'User-Agent': 'ImagingFolio/1.0 (open supplementary tables)'}), timeout=95) as r:
            if r.status != 200 or r.geturl() != source or int(r.headers.get('content-length') or 0) > LIMIT:
                return None
            raw = r.read(LIMIT + 1)
    if len(raw) > LIMIT or hashlib.md5(raw).hexdigest() != checksum:
        return None
    if not target.exists():
        target.write_bytes(raw)
    return raw


def sheet_rows(book, name, strings, stats):
    with book.open(name) as f:
        for _, row in ET.iterparse(f, events=('end',)):
            if row.tag.rsplit('}', 1)[-1] != 'row':
                continue
            cells = {}
            for c in row.findall('{*}c'):
                key = re.match('[A-Z]{1,3}', c.get('r', ''))
                if key is None:
                    continue
                key = key[0]
                if RAND.search(c.findtext('{*}f') or ''):
                    stats['randomFormulas'] += 1
                v = c.findtext('{*}v') or c.findtext('{*}is/{*}t') or ''
                if c.get('t') == 's' and v.isdigit():
                    v = strings[int(v)] if int(v) < len(strings) else ''
                if v:
                    cells[key] = v
            row.clear()
            yield cells


def tables(raw, name, stats):
    if name.lower().endswith('.xlsx'):
        with zipfile.ZipFile(io.BytesIO(raw)) as book:
            paths = book.namelist()
            if len(paths) > 2000 or sum(a.file_size for a in book.infolist()) > 512 * 1024 * 1024:
                raise ValueError('Workbook outside resource budget')
            strings = []
            if 'xl/sharedStrings.xml' in paths:
                buf = book.read('xl/sharedStrings.xml')
                if b'<!ENTITY' in buf or len(buf) > 8 * 1024 * 1024:
                    raise ValueError('Unsupported string table')
                strings = [''.join(s.itertext())[:192] for s in ET.fromstring(buf)]
            for file in paths:
                if re.fullmatch('xl/worksheets/sheet[0-9]+[.]xml', file):
                    with book.open(file) as f:
                        if b'<!ENTITY' in f.read(65536):
                            raise ValueError('Unsupported XML')
                    yield sheet_rows(book, file, strings, stats)
    else:
        text = raw.decode('utf-8-sig')
        if '\x00' in text:
            raise ValueError('Unsupported CSV')
        sep = max([',', '\t', ';'], key=lambda c: text[:4096].count(c))
        yield ({i: x for i, x in enumerate(row) if x} for row in csv.reader(io.StringIO(text), delimiter=sep))


def measure(rows, stats):
    # High-dimensional row sequences only. Ignore categorical and low-precision ties.
    recent = {}
    numeric = defaultdict(list)
    ids = {}
    sequence = defaultdict(int)
    last = {}
    for i, row in enumerate(rows):
        if i > 1100000 or len(row) > 2000:
            stats['truncatedTables'] += 1
            break
        if i < 4:
            for k, text in row.items():
                if len(text) < 75 and (m := ANNOTATOR.search(text.replace('_', ' '))):
                    ids[k] = m.group(1).lower()
        nums = []
        for k, v in row.items():
            try:
                x = float(v)
            except (ValueError, TypeError, OverflowError):
                continue
            if not math.isfinite(x):
                continue
            if k in ids and len(numeric[k]) < 50000:
                numeric[k].append((i, x))
            if abs(x - round(x, 3)) > 1e-8:
                nums.append((k, x))
        if row:
            stats['rows'] += 1
        if len(nums) < 4 or len({x for _, x in nums}) < 4:
            continue
        stats['preciseRows'] += 1
        key = hashlib.sha256(repr(nums).encode()).digest()
        if key in recent:
            lag = i - recent[key]
            if lag >= 8:
                sequence[lag] = (sequence[lag] if last.get(lag) == i - 1 else 0) + 1
                last[lag] = i
                if sequence[lag] == 8:
                    stats['repeatedBlocks'] += 1
        recent[key] = i
    if ids:
        stats['raterColumns'] += len(ids)
    previous = {}
    for k, values in numeric.items():
        if len(values) < 50 or len({v for _, v in values}) < 40:
            continue
        key = hashlib.sha256(repr(values).encode()).digest()
        if key in previous and previous[key] != ids[k]:
            stats['matchingReaders'] += 1
        previous[key] = ids[k]


def examine(name, raw):
    stats = Counter()
    for table in tables(raw, name, stats):
        stats['sheets'] += 1
        measure(table, stats)
    return dict(stats)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data', type=Path, default=Path('data'))
    p.add_argument('--metadata', type=Path, required=True)
    p.add_argument('--cache', type=Path, required=True)
    p.add_argument('--previous', type=Path)
    p.add_argument('--offline', action='store_true')
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--workers', type=int, default=6)
    a = p.parse_args()
    a.cache.mkdir(parents=True, exist_ok=True)
    old = json.loads(a.previous.read_bytes())['records'] if a.previous and a.previous.is_file() else {}
    papers = list(archive_rows(a.data, 'papers'))
    projects = sum(x.get('kind') == 'github' for x in archive_rows(a.data, 'research-signals'))
    records, files, counters, findings = {}, [], Counter(), []
    for row in papers:
        pmc = row.get('pmcid') or ''
        if not re.fullmatch(r'PMC[0-9]+', pmc) or row['id'].startswith('arxiv:'):
            continue
        key = row['id']
        path = a.metadata / (pmc + '.json')
        prior = old.get(key, {})
        if not path.is_file():
            if prior.get('pmcid') == pmc and prior.get('identity') == [row.get('doi'), row.get('pmid')]:
                records[key] = prior
            continue
        assets = sources(row, json.loads(path.read_bytes()))
        if assets:
            records[key] = {'pmcid': pmc, 'identity': [row.get('doi'), row.get('pmid')], 'tables': {}}
        for checksum, (name, url) in assets.items():
            if checksum in prior.get('tables', {}) and prior.get('pmcid') == pmc:
                records[key]['tables'][checksum] = prior['tables'][checksum]
            else:
                files.append((key, checksum, name, url))
    def worker(task):
        key, checksum, name, url = task
        try:
            data = get_file(checksum, url, a.cache, a.offline)
            if data:
                return key, checksum, {'name': name, 'url': url, **examine(name, data)}
        except (OSError, ValueError, zipfile.BadZipFile, ET.ParseError, csv.Error, RuntimeError, EOFError):
            pass
        return key, checksum, None
    print('Planned supplementary checks', len(files), flush=True)
    with ThreadPoolExecutor(min(12, a.workers)) as pool:
        for i, (key, checksum, outcome) in enumerate(pool.map(worker, files), 1):
            if outcome:
                records[key]['tables'][checksum] = outcome
            else:
                counters['unavailableFiles'] += 1
            if i % 50 == 0:
                print('Completed', i, flush=True)
    for key, record in records.items():
        for checksum, result in record['tables'].items():
            counters.update({k: v for k, v in result.items() if isinstance(v, int)})
            counters['files'] += 1
            for field, rule, reason in [
                    ('repeatedBlocks', 'data-generation', 'Repeated blocks of eight rows share at least four distinct high-precision values per row. Check for copied records or intentionally reused controls.'),
                    ('randomFormulas', 'data-generation', 'Spreadsheet formulas draw random values. Verify whether they implement a simulation, assignment or imputation step, or populate reported measurements.'),
                    ('matchingReaders', 'annotation', 'Two named reader columns coincide across at least 50 aligned measurements with at least 40 distinct values. Check for consensus labels or exported duplicates.')]:
                if not result.get(field):
                    continue
                if field == 'repeatedBlocks' and (key, checksum) == (
                        'doi:10.1371/journal.pone.0354506', '5f508cba33d2691f113a20a2140807ce'):
                    # S2c 8348–8355 and 9543–9550 use the same slice grid at
                    # thresholds 0.35 and 0.40. Limit this explanation to these bytes.
                    counters['thresholdRepeats'] += result[field]
                    continue
                if field == 'repeatedBlocks' and (key, checksum) == (
                        'doi:10.1136/jitc-2026-015224', '05b28ae715e7b580fb39c7007f9a89c4'):
                    reason = ('Supplementary Table 3, rows 138–161 and 170–193. All 144 metric cells '
                              'repeat between TL1 and TL2 for ExtraTrees, LightGBM, MLP and RandomForest '
                              'across six cohorts. The XGBoost rows differ. Verify feature selection, '
                              'prediction exports and workbook assembly. This concerns secondary benchmarks.')
                findings.append(dict(id=key, rule=rule, url=result['url'],
                                     detail=f"{result['name']} · {reason}"))
    checked = sum(any(t.get('rows') for t in r['tables'].values()) for r in records.values())
    checks = [dict(id='public-tables', kind='paper', label='Public spreadsheet and CSV checks',
                   checked=checked, units=counters['files'],
                   note=f"{len(records):,} papers identified with direct PMC tabular supplements. {counters['rows']:,} nonempty rows read. {counters['preciseRows']:,} eligible for high-precision block checks. {counters['raterColumns']:,} named reader columns. {counters['truncatedTables']} tables hit size limits. {counters['unavailableFiles']} files unavailable. {counters['thresholdRepeats']} repeated blocks were explained by a threshold sweep. No spreadsheet formula was executed.")]
    result = dict(checked=datetime.now(timezone.utc).date().isoformat(), records=records,
                  summary=dict(papers=len(papers), projects=projects, checks=checks, **counters), findings=findings)
    result['sourceHashes'] = {k: hashlib.sha256((a.data / path).read_bytes()).hexdigest()
                              for k, path in [('papers', 'papers.json'), ('signals', 'research-signals.json')]}
    a.output.write_text(json.dumps(result, separators=(',', ':')))
    print(result['summary'], len(findings))


if __name__ == '__main__':
    main()
