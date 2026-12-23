"""Verify the pinned skin-lesion benchmark without loading or executing project code."""
import argparse
import hashlib
import json
from pathlib import Path
from statistics import mean


def overlap(dataset):
    def images(split):
        for path in sorted((dataset / split).glob('*/*')):
            if path.is_symlink() or not path.is_file() or path.suffix.lower() not in {'.jpg', '.jpeg', '.png'}:
                continue
            with path.open('rb') as stream:
                yield path.parent.name, hashlib.file_digest(stream, 'sha256').digest()
    training = set(images('Train'))
    train_bytes = {key for label, key in training}
    test = list(images('Test'))
    if not training or not test:
        raise ValueError('Expected Dataset/Train and Dataset/Test with class subdirectories')
    duplicate = [(label, key) for label, key in test if key in train_bytes]
    return dict(test=len(test), shared=len(duplicate), same_class=sum(x in training for x in duplicate),
                classes=len({label for label, key in duplicate}))


def metrics(rows):
    if not rows or any(len(row) != len(rows) or any(type(n) is not int or n < 0 for n in row) for row in rows):
        raise ValueError('Expected a square count matrix')
    size = sum(map(sum, rows))
    values = []
    for i, col in enumerate(zip(*rows)):
        true = col[i]
        fp = sum(col) - true
        pos = sum(rows[i])
        if not sum(col) or not size - pos:
            raise ValueError('Undefined precision or specificity')
        values.append((true, true / sum(col), 1 - fp / (size - pos), 2 * true / (sum(col) + pos)))
    tp, precision, specificity, f1 = zip(*values)
    return dict(examples=size, correct=sum(tp), accuracy=sum(tp) / size, precision=mean(precision),
                specificity=mean(specificity), f1=mean(f1))


def digitize(source):
    from PIL import Image
    plan = json.loads(Path('eval/deep-project-matrix.json').read_text())
    if hashlib.sha256(source.read_bytes()).hexdigest() != plan['sha256']:
        raise ValueError('The source figure has changed. Recalibrate grid and colors.')
    with Image.open(source) as im:
        def cell(i, j):
            return im.getpixel((round(288 + 28.54 * j), round(11 + 27.79 * i)))
        palette = {cell(i, j): value for i, j, value in plan['anchors']}
        rows = [[palette[cell(i, j)] for j in range(39)] for i in range(39)]
    if not all(sum(row) == 20 for row in rows) or any(rows[i][j] != value for i, j, value in plan['anchors']):
        raise ValueError('Confusion matrix totals or labeled anchors differ')
    return metrics(rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path)
    parser.add_argument('--matrix', type=Path)
    args = parser.parse_args()
    if not (args.dataset or args.matrix):
        parser.error('Provide the local Dataset directory or original Figure 7')
    if args.dataset:
        print(json.dumps(overlap(args.dataset)))
    if args.matrix:
        print(json.dumps(digitize(args.matrix)))
