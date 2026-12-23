"""Compare material, not popularity or collection timestamps, before prioritizing online work."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from integrity_repro import archive_rows


def identities(root, label):
    fields = (('title', 'doi', 'pmid', 'version', 'abstract', 'originalAbstract') if label == 'papers'
              else ('title', 'summary', 'readmeExcerpt', 'relatedUrls', 'license', 'pushedAt',
                    'language', 'releaseUrl', 'publishedAt'))
    for row in archive_rows(root, label):
        if row.get('kind') != 'news':
            yield row['id'], sha256(json.dumps([row.get(k) for k in fields],
                                                sort_keys=True, ensure_ascii=False).encode()).digest()


def changed(previous, current, label):
    before = dict(identities(previous, label))
    return [key for key, material in identities(current, label) if before.get(key) != material]


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('papers', 'signals', 'data', 'output'):
        p.add_argument('--' + name, type=Path, required=True)
    args = p.parse_args()
    ids = changed(args.papers, args.data, 'papers') + changed(args.signals, args.data, 'research-signals')
    args.output.write_text(json.dumps(ids))
    print(f'Prioritizing {len(ids)} new or changed papers and projects')
