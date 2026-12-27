"""Export only public, eligible catalog entries for hosted topic analysis.

Run after the publisher finalizes deployment.json. The browser and server use
the same cloud_search.mjs scorer. No model access or private files are needed.
"""

from __future__ import annotations

import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .catalog import Catalog, _Entry, _GROUPS, _STOP

SHARDS = 32
MAX_RAW = 12 * 1024**2
MAX_GZIP = 6 * 1024**2
FIELDS = (
    'id',
    'kind',
    'title',
    'url',
    'snippet',
    'day',
    'review',
    'title_text',
    'full_text',
    'evidence',
    'points',
    'recency',
)


def _json(data):
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def shard_for(identifier: str) -> int:
    return int.from_bytes(sha256(identifier.encode()).digest()[:4], 'big') % SHARDS


def export(catalog: Catalog, output: Path) -> dict:
    """Build deterministically and switch the manifest last to fail closed during refresh."""
    catalog._check_edition()
    if _Entry._fields != FIELDS:
        raise ValueError('Update the browser format for the new catalog schema')
    output = Path(output)
    if output.is_symlink() or output.resolve() == catalog._root:
        raise ValueError('Use a separate catalog directory')
    output.parent.mkdir(exist_ok=True, parents=True)
    evidence = sorted({v for row in catalog._entries for v in row.evidence})
    codes = {label: n for n, label in enumerate(evidence)}
    parts = [[] for _ in range(SHARDS)]
    for entry in catalog._entries:
        parts[shard_for(entry.id)].append(entry)
    descriptors = []
    with TemporaryDirectory(dir=output.parent, prefix='.cloud-catalog-') as work:
        stage = Path(work)
        for i, entries in enumerate(parts):
            rows = []
            for entry in entries:
                row = list(entry)
                row[9] = [codes[label] for label in entry.evidence]
                rows.append(row)
            raw = _json(rows)
            compressed = gzip.compress(raw, compresslevel=6, mtime=0)
            if len(raw) > MAX_RAW or len(compressed) > MAX_GZIP:
                raise ValueError('Catalog shard too large. Update the shard format before publishing.')
            name = f'{i:02}.json.gz'
            (stage / name).write_bytes(compressed)
            descriptors.append(
                dict(
                    path=name,
                    sha256=sha256(compressed).hexdigest(),
                    bytes=len(compressed),
                    rawBytes=len(raw),
                    count=len(rows),
                )
            )
        manifest = dict(
            version=1,
            edition=catalog.edition,
            counts=catalog.counts,
            indexed=len(catalog._entries),
            deploymentSha256=sha256(catalog._deployment).hexdigest(),
            aliases={k: list(v[1:]) for k, v in _GROUPS.items()},
            stop=sorted(_STOP),
            evidence=evidence,
            shards=descriptors,
        )
        (stage / 'manifest.json').write_bytes(_json(manifest))
        catalog._check_edition()
        if not output.exists():
            stage.rename(output)
        else:
            names = [d['path'] for d in descriptors] + ['manifest.json']
            for name in names:
                path = output / name
                if path.is_symlink() or (path.exists() and not path.is_file()):
                    raise ValueError('Unexpected output path')
            for name in names:
                (stage / name).replace(output / name)
        return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--published', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    manifest = export(Catalog(args.published), args.output)
    print(
        'Verified',
        manifest['edition'],
        manifest['indexed'],
        'eligible records,',
        sum(shard['bytes'] for shard in manifest['shards']),
        'compressed bytes',
    )


if __name__ == '__main__':
    main()
