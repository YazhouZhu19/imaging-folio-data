"""Conservative public-evidence checks for data and annotation provenance.

Inputs are the active content-addressed archive and optional local JATS. This
module never downloads files, executes code from a project, or infers fraud.
"""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import tempfile
import xml.etree.ElementTree as ET

if __package__:
    from .integrity_repro import archive_rows, clean, safe_url
else:
    from integrity_repro import archive_rows, clean, safe_url


VERSION = 1
INT = r'(?:\d{1,3}(?:,\d{3}){1,3}|\d{1,9})'
N = re.compile(r'\bn\s*=\s*(' + INT + r')(?![.\d,])', re.I)
COUNT = re.compile(r'^(' + INT + r')\s*\(\s*(\d{1,3}(?:\.\d{1,4})?)\s*%\s*\)$')
TOTAL = re.compile(r'\b(?:overall|combined|total|all(?: patients| subjects| participants| cases)?)\b', re.I)
LABEL = r'(?:annotat(?:ed|ions?|ing)|label(?:l?ed|l?ing|s?)|segment(?:ed|ations?|ing)|delineat(?:ed|ions?|ing)|trac(?:ed|ings?)|contour(?:ed|s|ing))'
READER = r'(?:radiologists?|pathologists?|clinicians?|experts?|ophthalmologists?|physicians?|annotators?|readers?|raters?|observers?|dentists?|surgeons?)'
MANUAL = re.compile(r'\b(?:manual(?:ly)?|human|expert)(?:[ -]\w+){0,3}[ -]'+LABEL+r'\b|\b'+LABEL+
                    r'\s+(?:were |was )?(?:(?:manually|independently|performed|provided|created|assigned|drawn) ){0,3}by (?:[\w-]+ ){0,4}'+READER+
                    r'\b|\b'+READER+r'\s+(?:independently )?(?:annotated|labelled|labeled|delineated|contoured)\b')
MACHINE = re.compile(r'\b(?:automatically|automated|pseudo|weak|machine|ai|model)[ -](?:generated )?'+LABEL+r'\b|\b(?:pseudo[- ]?labels?|weak supervision)\b')
QUALITY = re.compile(r'\b(?:inter[- ]?(?:reader|rater|observer|annotator) (?:agreement|reliability|variability)|'
                     r'(?:disagreements?|discrepancies) (?:were )?resolved|consensus (?:annotation|review)|adjudication)\b')
NEGATIVE = re.compile(r'\b(?:without|no|eliminates? the need for|instead of|avoid(?:s|ing)?|does not require|rather than)(?: \w+){0,4}\s*$')
RANDOM = re.compile(r'\b(?:randomi[sz](?:ed|ation)|randomly (?:assign\w*|divid\w*|split|sampl\w*|select\w*|allocat\w*)|'
                    r'random (?:seed|split|sampl\w*|allocation)|permutation test)\b')
SYNTHETIC = re.compile(r'\b(?:synthetic|simulated|simulation|phantom|dummy|toy|mock|artificially generated|randomly generated|virtual cohort)\b')
GUARD = re.compile(r'\b(?:simulat\w*|synthetic|phantom|toy|mock|dummy|illustrativ\w*|example|tutorial|demo|negative control|sanity check|'
                   r'ablation|permutation|shuffl\w*|stress test|control experiment|baseline|randomi[sz]ation|label noise|noisy labels?|'
                   r'data augmentation|pseudo[- ]?labels?|pretrain\w*|corrupt\w*|hypothetical|sensitivity analysis|unit test|if|when|would|could|may)\b')
REAL = re.compile(r'\b(?:clinical|real[- ]world|patient|test (?:set|labels?)|ground[- ]truth|validation|reference standard|benchmark|evaluation)\b')
RANDOM_LABEL = re.compile(r'\b(?:labels?|annotations?|ground[- ]truth) (?:were|was|are|is) (?:all )?randomly (?:generated|fabricated|assigned|sampled|created)\b|'
                          r'\b(?:randomly generated|randomly assigned|fabricated) (?:ground[- ]truth |clinical |patient |test )?(?:labels?|annotations?|outcomes?)\b')
HUMAN_ONLY = re.compile(r'\b(?:all|every) (?:test |clinical |patient |ground[- ]truth )?(?:labels?|annotations?|masks?|images?) (?:are|were|was|is) '
                        r'(?:exclusively |independently )?(?:manually (?:annotated|drawn|labeled|labelled|segmented|created)|'
                        r'(?:assigned|annotated|labeled|labelled|delineated|drawn|created|provided) by (?:[\w-]+ ){0,3}'+READER+r')\b')
NO_HUMAN = re.compile(r'\b(?:no human (?:labels?|annotations?|annotators?) (?:were|was|are|is) used|'
                      r'(?:all|every) (?:test |clinical |patient |ground[- ]truth )?(?:labels?|annotations?|masks?|images?) (?:are|were|was|is) '
                      r'(?:fully |exclusively )?automatically (?:generated|labeled|labelled|annotated|segmented) (?:with no|without) human (?:review|input|intervention))\b')
# Require the article's own timing and resource claims. Never assume a typical annotation speed.
BUDGET = re.compile(r'\b(\d{1,3}|one|two|three|four|five|six) '+READER+
                    r' (?:manually )?(?:annotated|labeled|labelled|contoured|delineated) ('+INT+
                    r') (images?|scans?|slices?|cases?) in (\d+(?:\.\d+)?) (hours?|minutes?|days?)\b')
RATE = re.compile(r'\b(?:at least|minimum of|average of|mean of) (\d+(?:\.\d+)?) (seconds?|minutes?|hours?) (?:per|for each) (image|scan|slice|case)\b')
RATE_FRACTION = re.compile(r'(?<![./,\d])('+INT+r')\s*/\s*('+INT+r')\s*\(\s*(\d{1,3}(?:\.\d+)?)\s*%\s*\)')
SKIP_TOTAL = re.compile(r'\b(?:weighted|imputed|overlapping|non[- ]?exclusive|multiple responses|person[- ]years|missing|adjusted|matched pairs?|'
                        r'before and after|repeated measures|illustrative|meta-analysis)\b', re.I)


LABEL_COUNT = re.compile(r'(?<![.,\d])(' + INT + r') (?:out )?of (?:the )?(' + INT +
                         r') (images?|cases?|samples?|scans?|slides?|slices?|masks?) (?:were |was |are |is )?'
                         r'(?:independently )?manually (?:annotated|delineated|segmented|contoured|labeled|labelled)\b')
REAL_COHORT = re.compile(r'\ball (?:the )?(?:patient records|patient data|clinical records|clinical data|test images) '
                         r'(?:were|are) (?:directly )?(?:collected|acquired|extracted|obtained) from\b')
GENERATED_COHORT = re.compile(r'\b(?:patient records|patient data|clinical records|clinical data|test images) '
                              r'(?:are|were) (?:entirely |all )?(?:randomly generated|generated (?:at random|randomly)|fabricated)\b')
AGREEMENT = re.compile(r"\b(?:cohen|fleiss)(?:['’]s?)? (?:kappa|κ)(?: coefficient)? (?:=|was|of|is) ([-−]?\d+\.\d{1,6})(?![\d.]|\s*(?:%|percent))")
METRIC = re.compile(r'^(?:mean[ ]+)?(?:accuracy|sensitivity|specificity|precision|recall|f1(?:[- ]score)?|dice(?: score)?|iou|dsc|auroc|auc)\b',re.I)
SD = re.compile(r'\b(?:sd|std|standard deviations?)\b',re.I)
PAIR = re.compile(r'^(\d{1,3}\.\d{1,6})\s*(%?)\s*±\s*(\d{1,3}\.\d{1,6})\s*(%?)$')


def impossible_spread(header, value, caption):
    # For a [0,1] sample, s² <= n/(n-1) * mean * (1-mean) <= 2 * mean * (1-mean).
    # Allow both sample and population SDs. Move the printed mean toward 0.5,
    # and SD down, by half the last displayed unit to guard against rounding.
    if not METRIC.search(header) or not (SD.search(header) or SD.search(caption)):
        return False
    pair = PAIR.fullmatch(value)
    if not pair or pair[2]!=pair[4] or 'change' in header.lower():
        return False
    scale = 100 if pair[2] or '(%)' in header else 1
    x, sd = float(pair[1])/scale, float(pair[3])/scale
    if x > 1 or sd > 1 or (scale==100 and float(pair[1]) < 1):
        return False
    dx, ds = (.5 * 10**(-len(token.partition('.')[2]))/scale for token in (pair[1],pair[3]))
    mu = min(.5, min(x,1-x)+dx)
    return (max(0,sd-ds))**2 > 2*mu*(1-mu) + 1e-8


def integer(token):
    return int(token.replace(',', ''))


def words(element):
    return ' '.join(''.join(element.itertext()).split()) if element is not None else ''


def body_parts(element):
    """Exclude citations, formulae and HTML-like layout tables from the prose channel."""
    if element is None or element.tag in {'table-wrap', 'table', 'ref-list', 'tex-math', 'disp-formula', 'inline-formula'}:
        return
    if element.tag in ('p', 'title'):
        yield ' '.join([(element.text or ''), *(words(c) + ' ' + (c.tail or '') if c.tag not in
                       ('table-wrap','table','inline-formula','disp-formula') else c.tail or '' for c in element)])
    else:
        for c in element:
            yield from body_parts(c)


def count_partition(header, rows):
    """Only align a declared total with an exact partition of its sample size."""
    cols = {}
    for j, h in enumerate(header):
        match = N.search(h)
        if match and len(N.findall(h)) == 1 and integer(match[1]) > 0:
            cols[j] = integer(match[1])
    totals = [j for j in cols if TOTAL.search(header[j])]
    if len(totals) != 1 or len(cols) < 3:
        return [], []
    total = totals[0]
    if sum(cols.values()) != 2*cols[total]:
        return [], []
    tested, discrepancies = [], []
    for index, row in enumerate(rows, 1):
        if len(row) != len(header):
            continue
        cells = {j: COUNT.fullmatch(row[j]) for j in cols}
        for j in cols:
            if cells[j] is None and re.search(r'\bn\s*\(\s*%\s*\)', header[j], re.I):
                cells[j] = COUNT.fullmatch(re.sub(r'(?<=\d)\)$', '%)', row[j]))
        if not all(cells.values()):
            continue
        counts = {j:integer(cell[1]) for j,cell in cells.items()}
        # Suppress implicit per-row denominators, censored data and non-count columns.
        if any(counts[j] > cols[j] or abs(100*counts[j]/cols[j]-float(cells[j][2])) > 1.0 for j in cols):
            continue
        parts = [v for j,v in counts.items() if j != total]
        tested.append(index)
        if counts[total] != sum(parts):
            discrepancies.append((index, counts[total], parts))
    return tested, discrepancies


def table_checks(wrap, counts, tags):
    cap = words(wrap.find('caption'))
    label = words(wrap.find('label')).strip(' .').title()
    if not re.fullmatch(r'(?:Table|Supplementary Table) [A-Z]?\d+[a-zA-Z]?', label):
        label = 'Published table'
    problems = []
    for table in wrap.iter('table'):
        rows = [[words(c) for c in row if c.tag in ('th','td')] for row in table.iter('tr')
                if all(c.get('colspan','1') == c.get('rowspan','1') == '1' for c in row)]
        if len(rows)<2:
            continue
        counts['tables'] += 1
        counts['cells'] += sum(len(row) for row in rows)
        if not SKIP_TOTAL.search(cap+' '+words(wrap.find('table-wrap-foot'))):
            tested, mismatches = count_partition(rows[0], rows[1:])
            counts['partitionRows'] += len(tested)
            if tested:
                tags.add('count-partition')
            if mismatches:
                counts['nonaddingRows'] += len(mismatches)
                tags.add('count-difference')
            if len(mismatches) >= 2 and len(tested) >= 3:
                samples = ' and '.join(f'{v} vs ' + ' + '.join(map(str,parts)) +
                                    f' = {sum(parts)}' for k,v,parts in mismatches[:2])
                problems.append(f'{label} has {len(mismatches)} of {len(tested)} count rows inconsistent with '
                                f'the stated subgroup partition, including {samples}. Confirm exclusions and denominators.')
        conflicts = []
        vectors = defaultdict(set)
        for j,header in enumerate(rows[0]):
            if not METRIC.search(header) or not SD.search(header+' '+cap):
                continue
            for row in rows[1:]:
                if len(row)==len(rows[0]) and PAIR.fullmatch(row[j]):
                    counts['spreadCells'] += 1
                    if impossible_spread(header,row[j],cap):
                        conflicts.append((METRIC.search(header)[0],row[j]))
        if conflicts:
            tags.add('spread-difference')
            counts['impossibleSpreads'] += len(conflicts)
            if len(set(conflicts)) >= 2:
                metric,value = conflicts[0]
                problems.append(f'{label} reports {len(conflicts)} mean and SD pairs outside the mathematical '
                                f'bound for scores in [0,1], including {metric} {value}. Verify scaling and SD definitions.')
        for row in rows[1:]:
            if len(row) < 7 or not row[0] or not re.search('[a-zA-Z]', row[0]):
                continue
            v = tuple((j,x) for j,x in enumerate(row[1:]) if re.fullmatch(r'\d{1,4}\.\d{3,7}%?', x))
            if len(v)>=6 and len(set(x for _,x in v))>=5:
                vectors[v].add(row[0])
                counts['vectors'] += 1
        if any(len(names)>1 for names in vectors.values()):
            tags.add('shared-decimal-vector')
            counts['sharedVectors'] += 1
    return problems


def text_checks(text, counts, tags):
    text = ' '.join(text.lower().split())
    if not text:
        return []
    problems = []
    if 'random' in text or 'permutation' in text:
        if RANDOM.search(text):
            tags.add('randomized-design')
    if SYNTHETIC.search(text):
        tags.add('synthetic-or-simulated')
    if ('random' in text or 'fabricat' in text) and ('clinical' in text or 'patient' in text or 'test images' in text):
        for m in GENERATED_COHORT.finditer(text):
            nearby = text[max(0,m.start()-275):m.end()+275]
            if GUARD.search(nearby):
                continue
            tags.add('random-records-mentioned')
            observed = REAL_COHORT.search(nearby)
            if observed and m[0].split(' were')[0].split(' are')[0] in observed[0]:
                problems.append(('data-generation','The same passage describes all records as collected and the same type of records as randomly generated. Verify provenance, cohort definitions and controls.'))
                break
    if '/' in text and '%' in text:
        mismatches = set()
        for m in RATE_FRACTION.finditer(text):
            a,b,p = integer(m[1]),integer(m[2]),float(m[3])
            if not 0 <= a <= b or b < 10 or p>100 or (a<=12 and 1900<=b<=2100):
                continue
            if SKIP_TOTAL.search(text[max(0,m.start()-100):m.end()+70]):
                continue
            counts['fractions'] += 1
            if abs(100*a/b-p)>3:
                mismatches.add((a,b,p))
        if mismatches:
            tags.add('fraction-difference')
            counts['fractionDifferences'] += len(mismatches)
        if len(mismatches)>=2:
            details = ', '.join(f'{a}/{b} gives {100*a/b:.1f}% vs {p:g}%' for a,b,p in sorted(mismatches)[:2])
            problems.append(('data-generation',f'Two or more explicit fraction and percentage pairs differ by over three percentage points. {details}. Verify denominators.'))
    if not any(w in text for w in ('annotat','label','segment','contour','delineat','trac','observer','reader','rater','ground truth','ground-truth')):
        return problems
    if any(not NEGATIVE.search(text[max(0,m.start()-65):m.start()]) for m in MANUAL.finditer(text)):
        tags.add('human-labeling-mentioned')
        if ' of ' in text:
            for m in LABEL_COUNT.finditer(text):
                n,d = integer(m[1]),integer(m[2])
                if GUARD.search(text[max(0,m.start()-85):m.end()+60]):
                    continue
                counts['annotationTotals'] += 1
                if n>d>0:
                    problems.append(('annotation', f'The reported manually labeled subset of {n} {m[3]} exceeds the stated total of {d}. Verify the unit of analysis.'))
                    break
        if 'kappa' in text or 'κ' in text:
            for k in AGREEMENT.finditer(text):
                context = text[max(0,k.start()-120):k.end()+90]
                if GUARD.search(context) or not (QUALITY.search(context) or MANUAL.search(context) or re.search(READER,context)):
                    continue
                counts['kappa'] += 1
                value = float(k[1].replace('−','-'))
                if abs(value)>1.001:
                    problems.append(('annotation',f'The quoted reader agreement κ = {value:g} lies outside [−1, 1]. Verify the scale, transcription and reader protocol.'))
                    break
    if MACHINE.search(text):
        tags.add('machine-labeling-mentioned')
    if QUALITY.search(text):
        tags.add('reader-agreement-mentioned')
    if 'random' in text or 'fabricat' in text:
        for m in RANDOM_LABEL.finditer(text):
            context = text[max(0,m.start()-300):m.end()+300]
            if GUARD.search(context) or NEGATIVE.search(text[max(0,m.start()-65):m.start()]):
                continue
            tags.add('random-labels-mentioned')
            if REAL.search(context) and HUMAN_ONLY.search(context):
                problems.append(('annotation','The same passage describes universal human labeling and random labels. Verify whether these concern different subsets or a control.'))
                break
    if 'human' in text and ('all ' in text or 'every ' in text):
        for m in HUMAN_ONLY.finditer(text):
            nearby = text[max(0,m.start()-260):m.end()+260]
            if NO_HUMAN.search(nearby) and not GUARD.search(nearby):
                problems.append(('annotation','The passage describes all labels as human-created and separately describes no human input. Reconcile the datasets and labeling stages.'))
                break
    if ' per ' in text or 'for each' in text:
        for m in BUDGET.finditer(text):
            nearby = text[m.start():m.end()+185]
            r = RATE.search(nearby)
            if not r or m[3].rstrip('s')!=r[3] or GUARD.search(nearby):
                continue
            people = int(m[1]) if m[1].isdigit() else 'one two three four five six'.split().index(m[1])+1
            unit = dict(second=1, minute=60, hour=3600, day=86400)
            seconds = people*float(m[4])*unit[m[5].rstrip('s')]
            required = integer(m[2])*float(r[1])*unit[r[2].rstrip('s')]
            if min(seconds,required) <= 0:
                continue
            counts['durations'] += 1
            tags.add('annotation-time-budget')
            if required > 1.2 * seconds:
                problems.append(('annotation', f'The reported per-{r[3]} time implies {required/3600:.2f} reader-hours for '
                                 f'{integer(m[2])} {m[3]}. The stated team and duration allow {seconds/3600:.2f}. Verify units and automation.'))
                break
    return problems


def fingerprint(row, kind):
    keys = ('id','title','url','abstract','originalAbstract','doi','pmid','pmcid','version') if kind=='paper' else (
        'id','title','url','summary','readmeExcerpt','pushedAt','relatedUrls')
    material = [kind, *[row.get(k) for k in keys]]
    return hashlib.sha256(json.dumps(material, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def same_article(article, row):
    ids = {e.get('pub-id-type'):words(e).lower() for e in article.findall('./front/article-meta/article-id')}
    matches = 0
    for field, source in [('pmcid','pmcid'), ('pmcid','pmc'), ('pmid','pmid'), ('doi','doi')]:
        if not ids.get(source) or not row.get(field):
            continue
        a, b = ids[source],str(row[field]).lower()
        if field == 'pmcid':
            a,b = a.removeprefix('pmc'), b.removeprefix('pmc')
        if a!=b:
            return False
        matches += 1
    return matches > 0


# Manual table-note comparisons are valid only for the exact reviewed article bytes.
TABLE_NOTES = {
    ('PMC13684103', '17aebcb310291abdccd252ad7f170193335912e3d077fc550d249682d560f074'):
        'The article states that no data were missing. The two outcome groups contain 281 and 66 participants. Counts for women sum to 232 against a total of 230. Hypothyroidism counts sum to 36 against 42.',
    ('PMC13628683', 'c9cbc91b1520640f08194b4ed45bfcda101b50dcfc0fa0fd41a83efe1141098d'):
        'The 18 categorical percentages in the total column fit 285 participants. The flow diagram and methods indicate 344 minus 68 exclusions, or 276, matching the two groups of 176 and 100. Check for different cohort versions.',
    ('PMC13605390', '2b8547a7070f8721518a5117a9307b9b3d1f1569ef7a452245e53a6fb04e9080'):
        'The available-case footnote concerns functional outcome and infarction. These six differences concern location or treatment. The clipping groups total 51, which fits the printed 28.5% of 179. The total column gives 52.',
    ('PMC13526660', 'd33c95f73946d18e6b5e1bdd1cc49a22c0612a8b282dc5f50e1f4a4357f2c529'):
        'Medication categories can overlap, but the columns separate primary diagnoses within each row. The neuroleptic count of 40 may be a transcription error. A count of 4 would yield the printed 0.1% of 5,172 and reconcile with the total. Confirm against the original table.',
}


def check_record(row, kind, xml_dir):
    counts, tags = Counter(), set()
    key, url = row['id'], safe_url(row.get('url') or '')
    fields = ('title','abstract','originalAbstract') if kind=='paper' else ('title','summary','readmeExcerpt')
    texts = [clean(row.get(field) or '') for field in fields]
    counts['description'] = int(any(texts[1:]))
    if kind=='github':
        counts['readme'] = int(bool(texts[-1]))
    errors, full = [], False
    for text in dict.fromkeys(t for t in texts if t):
        counts['textFields'] += 1
        errors.extend((rule,detail,url,'archive') for rule,detail in text_checks(text,counts,tags))
    pmcid = (row.get('pmcid') or '').upper() if kind=='paper' else ''
    if re.fullmatch(r'PMC\d+',pmcid):
        counts['eligible'] = 1
        xml = xml_dir / (pmcid+'.xml') if xml_dir else None
        if xml and xml.is_file():
            try:
                if not 0 < xml.stat().st_size <= 30*1024*1024:
                    raise ValueError('Unexpected XML size')
                raw = xml.read_bytes()
                if b'<!ENTITY' in raw:
                    raise ValueError('Unsupported XML')
                a = ET.fromstring(raw)
                if not same_article(a, row):
                    raise ValueError('Unexpected identifiers')
            except (ET.ParseError, OSError, ValueError):
                counts['unusableXML'] += 1
            else:
                counts['identifiedXML'] = 1
                pmc_url = 'https://pmc.ncbi.nlm.nih.gov/articles/' + pmcid + '/'
                prose = ' '.join(body_parts(a.find('body')))
                if prose.strip():
                    full = True
                    counts['body'] = 1
                    errors.extend((rule,detail,pmc_url,'xml') for rule,detail in text_checks(prose,counts,tags))
                for w in a.iter('table-wrap'):
                    anchor = w.get('id') or ''
                    ref = pmc_url + ('#'+anchor if re.fullmatch(r'[a-zA-Z0-9_.-]+',anchor) else '')
                    for problem in table_checks(w,counts,tags):
                        if 'subgroup partition' in problem:
                            note = TABLE_NOTES.get((pmcid, hashlib.sha256(raw).hexdigest()))
                            if note:
                                problem += ' Table note review. ' + note
                        errors.append(('data-generation',problem,ref,'xml'))
                if counts['tables']:
                    full = True
    if 'human-labeling-mentioned' in tags and 'machine-labeling-mentioned' in tags:
        tags.add('mixed-labeling-mentioned')
    for signal in tags:
        counts[signal] += 1
    profile = {}
    if tags or counts['tables'] or counts['fractions'] or errors or counts['kappa']:
        profile = {'signals': sorted(tags)}
        evidence = {k:v for k,v in counts.items() if v and k not in tags and k not in
                    ('eligible','identifiedXML','unusableXML','description','readme','textFields','body')}
        if evidence:
            profile['counts'] = evidence
        if full:
            profile['pmcid'] = pmcid
    return key, counts, profile, errors, full


def paper_job(args):
    result = check_record(*args)
    return (*result, fingerprint(args[0], 'paper') if result[3] else '')


def coverage(p, g, retained):
    def row(kind, key, label, checked, units, note):
        return dict(id=key, kind=kind, label=label, checked=checked, units=units, note=note)
    return [
        row('paper','paper-data-text','Paper data provenance',p['records'],p['textFields'],
            f"{p['description']} have abstract text. {p['identifiedXML']} records matched JATS identifiers. {p['body']} records had body text. "
            f"{p['records']-p['body']} lack a checked body in this run. {retained} prior XML findings were carried forward on unchanged records."),
        row('github','project-data-text','Project data provenance',g['records'],g['textFields'],
            f"{g['description']} projects have descriptive text beyond the title. {g['readme']} have stored README excerpts. Source files were not executed."),
        row('paper','paper-data-tables','Public table checks',p['withTables'],p['tables'],
            f"{p['cells']} accessible table cells scanned. {p['partitionRows']} rows compared against explicit subgroup totals. "
            f"{p['nonaddingRows']} rows differ. {p['unusableXML']} files failed identifier or parsing checks."),
        row('paper','paper-fractions','Numerator and denominator checks',p['withFractions'],p['fractions'],
            f"Pairs differing by over three percentage points within text fields total {p['fractionDifferences']}. A statement may occur in more than one field."),
        row('paper','paper-spread','Bounded metric dispersion',p['withSpreads'],p['spreadCells'],
            f"{p['impossibleSpreads']} candidate cells exceed the sample SD bound even after allowing for rounding. Verify units and aggregation."),
        row('paper','paper-repeated-values','Repeated decimal patterns',p['withVectors'],p['vectors'],
            f"{p['sharedVectors']} tables repeat a vector of at least six precise values. Shared measurements and repeated baselines can be legitimate."),
        *[row(k, k+'-annotation', 'Human annotation evidence', s['records'],s['human-labeling-mentioned'],
              f"Text mentions human labels in {s['human-labeling-mentioned']} records, agreement or adjudication in {s['reader-agreement-mentioned']}, "
              f"and machine labels in {s['machine-labeling-mentioned']}. {s['annotationTotals']} subset counts, {s['kappa']} agreement estimates and {s['durations']} timing claims were testable. Mentions do not verify how the data were labeled.")
          for k,s in [('paper',p),('github',g)]],
        *[row(k,k+'-randomization','Randomization and simulation mentions',s['records'],s['synthetic-or-simulated'],
              f"{s['randomized-design']} mention randomness in design. {s['synthetic-or-simulated']} mention generated or simulated material. Neither alone raises a concern.")
          for k,s in [('paper',p),('github',g)]]
    ]


def audit(papers, projects, xml_dir=None, previous=None, workers=1):
    from datetime import datetime, timezone
    previous = previous or {}
    if previous.get('version') != VERSION:
        previous = {}
    old = defaultdict(list)
    for item in previous.get('findings',[]):
        if item.get('rule') in ('data-generation','annotation'):
            old[item['id']].append(item)
    signatures, observations, findings = {}, {}, []
    retained = []
    stats = {'paper':Counter(), 'github':Counter()}

    def job_inputs():
        for r in papers:
            if r.get('kind')!='news':
                if r['id'] in old:
                    signatures[r['id']] = fingerprint(r,'paper')
                yield ({name:r[name] for name in ('id','url','title','abstract','originalAbstract','pmcid','pmid','doi','version') if name in r}, 'paper', xml_dir)

    def add(result,kind):
        key, counts, profile, problems, full = result
        s = stats[kind]
        s['records'] += 1
        s.update(counts)
        s['withTables'] += int(bool(counts['tables']))
        s['withFractions'] += int(bool(counts['fractions']))
        s['withVectors'] += int(bool(counts['vectors']))
        s['withSpreads'] += int(bool(counts['spreadCells']))
        if profile:
            observations[key] = profile
        seen = set()
        for rule,detail,url,origin in problems:
            if (rule,detail) in seen:
                continue
            seen.add((rule,detail))
            findings.append(dict(id=key,rule=rule,detail=detail,url=url))
            if origin=='xml':
                profile['xmlFindings'] = profile.get('xmlFindings',[]) + [detail]
        if (kind=='paper' and not full and not counts['identifiedXML'] and not counts['unusableXML'] and key in old
                and signatures[key]==previous.get('fingerprints',{}).get(key)):
            xml_details = previous.get('observations',{}).get(key,{}).get('xmlFindings',[])
            for f in old[key]:
                if f['detail'] not in xml_details or (f['rule'],f['detail']) in seen:
                    continue
                retained.append(key)
                findings.append({k:f[k] for k in ('id','rule','detail','url')})
                profile = observations.setdefault(key,{'signals':[]})
                profile.setdefault('xmlFindings',[]).append(f['detail'])
                profile['priorEvidenceOnly'] = True
                profile['lastXmlCheck'] = previous.get('observations',{}).get(key,{}).get('lastXmlCheck',previous.get('checked'))

    def results():
        if workers > 1:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                yield from pool.map(paper_job,job_inputs(),chunksize=32)
        else:
            yield from map(paper_job,job_inputs())

    for key, counts, profile, problems, full, material in results():
        if problems:
            signatures[key] = material
        add((key,counts,profile,problems,full),'paper')
    for r in projects:
        if r.get('kind')=='github':
            add(check_record(r,'github',None),'github')
    p,g = stats['paper'],stats['github']
    return dict(version=VERSION, checked=datetime.now(timezone.utc).date().isoformat(),
                summary=dict(papers=p['records'], projects=g['records'], checks=coverage(p,g,len(retained))),
                findings=findings, observations=observations,
                fingerprints={f['id']:signatures[f['id']] for f in findings if f['id'] in signatures})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=Path('data'))
    parser.add_argument('--xml', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--previous', type=Path)
    parser.add_argument('--offline', action='store_true', help='All modes read local files only')
    parser.add_argument('--workers', type=int, default=3)
    args = parser.parse_args()
    manifests = dict(papers='papers', signals='research-signals')
    paths = {k:(args.data / (name+'.json')).resolve() for k,name in manifests.items()}
    if args.output.resolve() in paths.values() or args.output.resolve().parent in [p.with_suffix('') for p in paths.values()]:
        parser.error('Cannot overwrite input archive')
    previous = json.loads(args.previous.read_text()) if args.previous and args.previous.is_file() else None
    before = {k:hashlib.sha256(path.read_bytes()).hexdigest() for k,path in paths.items()}
    result = audit(archive_rows(args.data,'papers'),archive_rows(args.data,'research-signals'),
                   args.xml,previous,max(1, min(6,args.workers)))
    if before != {k:hashlib.sha256(path.read_bytes()).hexdigest() for k,path in paths.items()}:
        raise ValueError('Archive changed during screening. Re-run against a consistent snapshot.')
    result['sourceHashes'] = before
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=args.output.parent,delete=False) as f:
        json.dump(result, f, sort_keys=True, ensure_ascii=False, separators=(',',':'))
        f.write('\n')
    Path(f.name).replace(args.output)
    print(json.dumps(result['summary']))
    print(f"{len(result['findings'])} review items.")


if __name__ == '__main__':
    main()
