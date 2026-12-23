"""Build a small, offline publication notice cache from Crossref's Retraction Watch CSV."""
import argparse
import csv
import hashlib
from datetime import date, datetime, timezone
import json
from pathlib import Path
import re
import tempfile


# A download cut exactly between rows can still be perfectly valid CSV.
FULL_EXPORT_FLOOR = 74_876  # Complete Crossref export checked 2026-12-23.
FIELDS = {
    'Record ID', 'OriginalPaperDOI', 'OriginalPaperPubMedID', 'RetractionDOI',
    'RetractionPubMedID', 'RetractionDate', 'RetractionNature',
}
TYPES = {
    'retraction': 'retraction', 'expression of concern': 'concern',
    'correction': 'correction', 'reinstatement': 'reinstatement',
}


def doi(value):
    value = str(value or '').strip().lower()
    value = re.sub(r'^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)', '', value).strip()
    return value if re.fullmatch(r'10\.[0-9]{4,9}/[^\s\x00-\x1f\x7f]+', value) else ''


def pmid(value):
    value = str(value or '').strip()
    return value if re.fullmatch(r'[1-9][0-9]*', value) else ''


def paper_identifiers(path):
    with path.open(encoding='utf-8') as source:
        archive = json.load(source)
    papers = archive.get('papers') if isinstance(archive, dict) else None
    if not isinstance(papers, list) or not papers or archive.get('totalStored', len(papers)) != len(papers):
        raise ValueError('Expected a complete, nonempty snapshot-cli export')
    ids, dois, pmids = set(), set(), set()
    for paper in papers:
        key = paper.get('id') if isinstance(paper, dict) else None
        if not isinstance(key, str) or not key.strip() or key in ids:
            raise ValueError('Missing or duplicate paper ID')
        ids.add(key)
        # A related DOI can name another version. Only the original identifiers count.
        if key.lower().startswith('arxiv:'):
            continue  # May carry a journal version's DOI.
        if identifier := doi(paper.get('doi')):
            dois.add(identifier)
        if identifier := pmid(paper.get('pmid')):
            pmids.add(identifier)
    return dois, pmids


def identity_hash(papers):
    # Sort with a stable byte encoding independent of the platform locale.
    rows = sorted([p['id'], doi(p.get('doi')), pmid(p.get('pmid'))] for p in papers
                  if not p['id'].lower().startswith('arxiv:'))
    return hashlib.sha256(json.dumps(rows, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def build_cache(papers, csv_path, checked, minimum_records=FULL_EXPORT_FLOOR, ledger=()):
    if minimum_records < 1 or date.fromisoformat(checked).isoformat() != checked:
        raise ValueError('Expected a positive minimum record count and YYYY-MM-DD check date')
    dois, pmids = paper_identifiers(papers)
    for entry in ledger:
        if entry['kind'] == 'paper' and entry['reason'] != 'high-risk':
            if value := doi(entry.get('doi')):
                dois.add(value)
            if value := pmid(entry.get('pmid')):
                pmids.add(value)
    records, events = set(), []
    with csv_path.open(encoding='utf-8-sig', newline='') as source:
        reader = csv.DictReader(source, strict=True)
        fields = reader.fieldnames or []
        if len(set(fields)) != len(fields) or not FIELDS.issubset(fields):
            raise ValueError('Incorrect Retraction Watch CSV header')
        for row in reader:
            if None in row or any(value is None or '\x00' in value for value in row.values()):
                raise ValueError(f'Invalid or incomplete CSV row at line {reader.line_num}')
            record = row['Record ID'].strip()
            if not re.fullmatch(r'[1-9][0-9]*', record) or record in records:
                raise ValueError(f'Invalid or duplicate record at line {reader.line_num}')
            records.add(record)
            kind = TYPES.get(row['RetractionNature'].strip().lower())
            if not kind:
                raise ValueError(f'Unknown notice type in record {record}')
            day = datetime.strptime(row['RetractionDate'].strip(), '%m/%d/%Y %H:%M').date()
            original = doi(row['OriginalPaperDOI'])
            pubmed = pmid(row['OriginalPaperPubMedID'])
            if original in dois or pubmed in pmids:
                events.append({
                    'record': record, 'doi': original, 'pmid': pubmed,
                    'noticeDoi': doi(row['RetractionDOI']), 'noticePmid': pmid(row['RetractionPubMedID']),
                    'date': day.isoformat(), 'type': kind,
                })
    if len(records) < minimum_records:
        raise ValueError(f'Incomplete Retraction Watch CSV ({len(records)} records, expected >= {minimum_records})')
    events.sort(key=lambda event: (event['date'], int(event['record'])))
    return {'checked': checked, 'total': len(records), 'events': events}


def write_cache(path, cache):
    path.parent.mkdir(parents=True, exist_ok=True)
    output = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False)
    temp = Path(output.name)
    try:
        with output:
            json.dump(cache, output, separators=(',', ':'), ensure_ascii=False)
            output.write('\n')
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--papers', required=True, type=Path, help='snapshot-cli export JSON')
    parser.add_argument('--csv', required=True, type=Path, help='Complete Retraction Watch CSV')
    parser.add_argument('--ledger', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--checked', default=datetime.now(timezone.utc).date().isoformat(), help='UTC YYYY-MM-DD')
    parser.add_argument('--minimum-records', type=int, default=FULL_EXPORT_FLOOR,
                        help='Known lower bound for the complete source export')
    args = parser.parse_args(argv)
    if args.output.resolve() in {args.csv.resolve(), args.papers.resolve()}:
        parser.error('Output must differ from both input files')
    try:
        ledger = json.loads(args.ledger.read_text()) if args.ledger else []
        cache = build_cache(args.papers, args.csv, args.checked, args.minimum_records, ledger)
        cache['identityHash'] = identity_hash(json.loads(args.papers.read_text())['papers'])
        write_cache(args.output, cache)
    except (ValueError, OSError, csv.Error) as error:
        parser.error(str(error))
    print(f"Checked {cache['total']} publication notices, matched {len(cache['events'])} by DOI or PMID")


if __name__ == '__main__':
    main()
