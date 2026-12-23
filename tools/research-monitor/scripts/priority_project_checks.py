"""Replay the two reviewed repository snapshots without importing or running their code."""
import argparse
import csv
from hashlib import sha1, sha256
from io import StringIO
import json
from pathlib import Path
import re

MANIFEST = Path(__file__).resolve().parents[1] / 'eval' / 'priority-projects.json'
EPOCH = re.compile(r'Epoch \[(\d+)/\d+\] Loss: [\d.]+ \| Dice: ([\d.]+) \| IoU: ([\d.]+)')


def git_blob(data):
    return sha1(b'blob %d\0' % len(data) + data).hexdigest()


def measurements(raw):
    cells = json.loads(raw)['cells']
    saved = '\n'.join(''.join(output.get('text', [])) for cell in cells
                      for output in cell.get('outputs', []) if output.get('output_type') == 'stream')
    values = [(int(epoch), float(dice), float(iou)) for epoch, dice, iou in EPOCH.findall(saved)]
    if [v[0] for v in values] != list(range(1, len(values)+1)):
        raise ValueError('Missing or repeated saved epoch')
    result = dict(epochs=len(values), best=None)
    if values:
        epoch, dice, iou = max(values, key=lambda v: v[1])
        result['best'] = dict(epoch=epoch, dice=dice, iou=iou)
    # Keep typed annotations separate from output recorded by the notebook.
    source = '\n'.join(''.join(cell['source']) for cell in cells if cell['cell_type'] == 'code')
    annotation = re.search(r'"best_validation_dice"\s*:\s*(\d+\.\d+)', source)
    if annotation:
        result['literalDescription'] = dict(
            dice=float(annotation[1]),
            maxEpochs=int(re.search(r'"max_epochs"\s*:\s*(\d+)', source)[1]),
            trainingConstant=int(re.search(r'\bMAX_EPOCHS\s*=\s*(\d+)', source)[1]))
    return result


def replay(directories):
    proof = json.loads(MANIFEST.read_bytes())
    versions = {v['heads']['README.md']: v['commit'] for v in proof['versions'].values()}
    if len(directories) != 2 or len(versions) != 2 or len(proof['matches']) != 10:
        raise ValueError('Require the two distinct snapshots and ten comparisons')
    results = {}
    for folder in directories:
        readme = git_blob((folder / 'README.md').read_bytes())
        if readme not in versions:
            raise ValueError('Unexpected project version or repeated input')
        source = versions.pop(readme)
        notebooks = {}
        for match in proof['matches']:
            path = (folder / match['path']).resolve()
            if folder.resolve() not in path.parents or path.stat().st_size != match['size']:
                raise ValueError('Unexpected file or size')
            body = path.read_bytes()
            if git_blob(body) != match['gitBlob'] or sha256(body).hexdigest() != match['sha256']:
                raise ValueError('File differs from reviewed version')
            if path.suffix == '.ipynb':
                notebooks[path.stem] = measurements(body)
            if path.suffix == '.csv':
                table = list(csv.DictReader(StringIO(body.decode('utf-8-sig'))))
                if any([float(r[key]) for r in table] != column for key, column in proof['csv'].items()):
                    raise ValueError('CSV transcription mismatch')
        results[source] = notebooks
    if len(results) != 2 or list(results.values())[0] != list(results.values())[1]:
        raise ValueError('Inconsistent saved history')
    return dict(matchedFiles=10, chartTranscription=proof['chart'], csv=proof['csv'], saved=results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directories', nargs=2, type=Path)
    print(json.dumps(replay(parser.parse_args().directories), indent=2))
