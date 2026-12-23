"""Independent arithmetic on exported scores, count matrices and partition manifests.

Accept only already-read text, never import repository code, unpack pickles, or load
weights. Returned diagnostics contain aggregate counts only.
"""
from collections import Counter
import re
from statistics import mean, median


def slice_scores(rows):
    """Binary foreground slice metrics from saved TP, FP and FN pixel counts."""
    dice, iou, recall, precision = [], [], [], []
    for row in rows:
        tp, fp, fn = (int(row[name + '_pixels']) for name in
                      ('true_positive', 'false_positive', 'false_negative'))
        if min(tp, fp, fn) < 0 or tp+fn != int(row['gt_pixels']) or tp+fp != int(row['predicted_pixels']):
            raise ValueError('Pixel count totals do not reconcile')
        if tp+fn:
            dice.append(2 * tp / (2 * tp + fp + fn))
            iou.append(tp / (tp + fp + fn))
            recall.append(tp / (tp+fn))
            precision.append(tp / (tp+fp) if tp+fp else 0.)
    if not dice:
        raise ValueError('No foreground slices')
    return {'n_positive_test_slices': len(dice), 'mean_dice': mean(dice), 'median_dice': median(dice),
            'mean_iou': mean(iou), 'mean_recall': mean(recall), 'mean_precision': mean(precision),
            'detected_slices': sum(d > 0 for d in dice)}


def confusion_metrics(matrix):
    """Rows are reference classes. Macro values use the union of present classes."""
    if (not matrix or any(len(row) != len(matrix) for row in matrix) or
            any(type(n) is not int or n < 0 for row in matrix for n in row)):
        raise ValueError('Expected square matrix of nonnegative integers')
    p, r, f1 = [], [], []
    total = correct = 0
    for j, row in enumerate(matrix):
        observed, predicted, tp = sum(row), sum(col[j] for col in matrix), row[j]
        if observed + predicted:
            p.append(tp / predicted if predicted else 0.)
            r.append(tp / observed if observed else 0.)
            f1.append(2 * tp / (observed + predicted))
        correct += tp
        total += observed
    if total == 0:
        raise ValueError('Empty test set')
    return total, correct, (correct/total, mean(p), mean(r), mean(f1))


def classifier_logs(text):
    """Parse the published classification report format without evaluating expressions."""
    text = text.replace('\0', '')
    for m in re.finditer(r'Accuracy: ([.\d]+) \| Precision: ([.\d]+) \| Recall: ([.\d]+) \| F1: ([.\d]+)'
                         r'.*?Confusion Matrix:\s*\[\[([\[\]\d\s]+?)\]\]', text, re.S):
        matrix = [[int(k) for k in row.split()] for row in re.split(r'\]\s*\[', m[5])]
        n, correct, metrics = confusion_metrics(matrix)
        printed = tuple(map(float, m.groups()[:4]))
        yield n, correct, metrics, max(abs(a-b) for a,b in zip(printed, metrics))


def paired_errors(rows):
    """Mean language error rates and paired mean differences, in percentage points."""
    results = {}
    for category in sorted({r['category'] for r in rows}):
        selection = [r for r in rows if r['category'] == category]
        if len(selection) != len({r['case_id'] for r in selection}):
            raise ValueError('Duplicate case')
        en, ja = [], []
        for row in selection:
            x, y, d = map(int, (row['en_errors'], row['ja_errors'], row['denominator']))
            if not d or not 0 <= min(x,y) <= max(x,y) <= d:
                raise ValueError('Inconsistent error counts')
            en.append(100*x/d)
            ja.append(100*y/d)
        results[category] = (len(selection), mean(en), mean(ja), mean(en)-mean(ja))
    return results


def partition_counts(rows, column, role='split'):
    membership = {}
    for r in rows:
        if not r[column] or not r[role]:
            raise ValueError('Missing identifier or split')
        if membership.setdefault(r[column], r[role]) != r[role]:
            raise ValueError('Identifier present in more than one split')
    return Counter(membership.values())


def fold_coverage(folds):
    test_counts = Counter()
    cohort = None
    counts = []
    for fold in folds:
        test = set(fold['test'])
        train = set(fold['train_val'])
        if cohort is None:
            cohort = train | test
        if (test & train or len(train) != len(fold['train_val']) or len(test) != len(fold['test'])
                or (train | test) != cohort):
            raise ValueError('Repeated or missing identifier in fold')
        test_counts.update(test)
        counts.append(len(test))
    if not cohort or set(test_counts) != cohort or max(test_counts.values()) != 1:
        raise ValueError('Not exactly one test appearance per item')
    return counts


def paired_agreement(first, second):
    """Paired mean, sample deviation, 95% limits of agreement and Pearson correlation."""
    from statistics import stdev
    if len(first) != len(second) or len(first) < 2:
        raise ValueError('Expected matching pairs')
    diffs = [a-b for a,b in zip(first, second)]
    bias, sd = mean(diffs), stdev(diffs)
    m1, m2 = mean(first), mean(second)
    denom = (len(diffs)-1) * stdev(first) * stdev(second)
    if not denom:
        raise ValueError('Correlation undefined for constant observations')
    corr = sum((a-m1)*(b-m2) for a,b in zip(first, second)) / denom
    return bias, sd, bias-1.96*sd, bias+1.96*sd, corr


def patient_accuracy_feasible(n, percentage):
    """Only valid for a single unweighted decision per subject. Keep displayed decimals."""
    if not re.fullmatch(r'\d{1,3}(?:\.\d+)?', percentage) or n <= 0 or float(percentage) > 100:
        raise ValueError('Invalid denominator or percentage')
    rate = float(percentage)
    nearest = round(rate*n/100)
    tolerance = .5 * 10**-len(percentage.partition('.')[2])
    return abs(100*nearest/n - rate) <= tolerance + 1e-10
