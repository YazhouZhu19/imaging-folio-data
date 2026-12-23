"""Cache verified public PMC text for screening. Never publish source articles."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import ssl
import threading
import time
import xml.etree.ElementTree as ET

if __package__:
    from .integrity_repro import archive_rows
else:
    from integrity_repro import archive_rows

HOST = 'pmc-oa-opendata.s3.amazonaws.com'
local = threading.local()
context = ssl.create_default_context()


def get(pmc, extension, limit):
    if not re.fullmatch(r'PMC[0-9]+', pmc) or extension not in ('json', 'xml'):
        raise ValueError('Invalid PMC request')
    for attempt in range(3):
        try:
            if not getattr(local, 'http', None):
                local.http = http.client.HTTPSConnection(HOST, timeout=15, context=context)
            local.http.request('GET', f'/{pmc}.1/{pmc}.1.{extension}',
                               headers={'User-Agent': 'ImagingFolio/1.0 (open literature checks)'})
            response = local.http.getresponse()
            data = response.read(limit + 1)
            if response.status in (403, 404):
                return None
            if response.status != 200 or len(data) > limit:
                raise OSError('Unavailable PMC object')
            return data
        except (OSError, http.client.HTTPException):
            if getattr(local, 'http', None):
                local.http.close()
            local.http = None
            if attempt == 2:
                raise
            time.sleep(1 + attempt)


def compatible(row, info):
    shared = [k for k in ('doi', 'pmid') if row.get(k) and info.get(k)]
    return bool(shared and all(str(row[k]).lower() == str(info[k]).lower() for k in shared))


def digest_for(row, metadata):
    pmc = row['pmcid']
    if (metadata.get('pmcid') != pmc or metadata.get('version') != 1 or
            metadata.get('is_pmc_openaccess') is not True or metadata.get('is_retracted') is not False
            or not compatible(row, metadata)):
        return None
    prefix = f's3://pmc-oa-opendata/{pmc}.1/{pmc}.1.xml?md5='
    url = metadata.get('xml_url') or ''
    digest = url[len(prefix):] if url.startswith(prefix) else ''
    return digest if re.fullmatch('[0-9a-f]{32}', digest) else None


def verify(row, raw, checksum):
    if not raw or len(raw) > 18000000 or b'<!ENTITY' in raw or hashlib.md5(raw).hexdigest() != checksum:
        return False
    root = ET.fromstring(raw)
    meta = root.find('front/article-meta')
    if meta is None or root.find('body') is None:
        return False
    return compatible(row, {a.get('pub-id-type'): a.text for a in meta.findall('article-id')})


def args_owned(directory):
    return (directory / '.ephemeral').is_file()


def download(row, directory, cached):
    pmc = row['pmcid']
    path = directory / (pmc + '.xml')
    info = cached / (pmc + '.json') if cached else None
    try:
        fresh = info and info.is_file() and time.time() - info.stat().st_mtime < 86400
        meta = info.read_bytes() if fresh else get(pmc, 'json', 512000)
        if info and meta and not fresh:
            info.write_bytes(meta)
        checksum = digest_for(row, json.loads(meta)) if meta else None
        if not checksum:
            # This is a private ephemeral cache, not the input archive.
            if path.exists() and args_owned(directory):
                path.unlink()
            return 'unavailable'
        if path.exists() and verify(row, path.read_bytes(), checksum):
            return 'verified'
        raw = get(pmc, 'xml', 18000000)
        if not verify(row, raw, checksum):
            if path.exists() and args_owned(directory):
                path.unlink()
            return 'unverified'
        stage = path.with_suffix('.part')
        stage.write_bytes(raw)
        os.replace(stage, path)
        return 'verified'
    except (OSError, http.client.HTTPException, ValueError, ET.ParseError):
        if path.exists() and args_owned(directory):
            path.unlink()
        return 'error'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=Path('data'))
    parser.add_argument('--xml', type=Path, required=True)
    parser.add_argument('--metadata', type=Path)
    parser.add_argument('--priority', type=Path)
    parser.add_argument('--workers', type=int, default=10)
    parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    args.xml.mkdir(parents=True, exist_ok=True)
    if args.metadata:
        args.metadata.mkdir(parents=True, exist_ok=True)
    rows = {p['pmcid']: p for p in archive_rows(args.data, 'papers')
            if re.fullmatch(r'PMC[0-9]+', str(p.get('pmcid') or '')) and
            not p['id'].startswith('arxiv:') and (p.get('pmid') or p.get('doi'))}
    priority = set(json.loads(args.priority.read_text())) if args.priority else set()
    ordered = sorted(rows.values(), key=lambda r: (r['id'] not in priority, r['pmcid']))
    if args.limit is not None:
        ordered = [r for i, r in enumerate(ordered) if i < args.limit or r['id'] in priority]
    print('Active PMC identities', len(rows), 'scheduled', len(ordered), flush=True)
    counts = Counter()
    with ThreadPoolExecutor(min(max(args.workers, 1), 24)) as pool:
        for i, status in enumerate(pool.map(lambda r: download(r, args.xml, args.metadata), ordered), 1):
            counts[status] += 1
            if i % 250 == 0:
                print(i, dict(counts), flush=True)
    print('Completed', dict(counts), flush=True)


if __name__ == '__main__':
    main()
