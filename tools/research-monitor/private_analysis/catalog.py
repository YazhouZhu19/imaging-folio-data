"""Read-only, deterministic retrieval for the owner's topic analysis.

Only the local published edition is trusted as an input. deployment.json pins
the report and both manifests, which in turn pin the audit and every shard.
No URLs in the data are fetched. Text returned here is still untrusted data:
the caller must never use it as model instructions, executable markup or tools.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter
from datetime import date
from heapq import nsmallest
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

# The publisher's own snapshot decoders include dictionary, ID, path, size and
# SHA-256 checks. signals_checks imports snapshot_checks as a sibling script.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
try:
    from snapshot_checks import MAX_BYTES, verify_snapshot
    from signals_checks import verify_signals_snapshot
finally:
    sys.path.pop(0)


# Equivalences are local and deterministic. Related but distinct conditions
# (e.g. cancer and benign tumors) are not silently made interchangeable.
_ALIASES = {
    'segmentation': 'segmenting|segmented|segmentations|分割',
    'detection': 'detect|detecting|detector|检测',
    'classification': 'classify|classifying|classifier|分类',
    'diagnosis': 'diagnostic|diagnosing|diagnose|诊断',
    'prediction': 'predict|predicting|predictive|预测',
    'registration': 'alignment|配准',
    'reconstruction': 'reconstruct|reconstructing|reconstructed|重建',
    'scanner': 'scanners|扫描设备|扫描仪',
    'low dose': 'ldct|lowdose|低剂量',
    'generation': 'generative|生成',
    'synthesis': 'synthetic|合成',
    'screening': '筛查',
    'annotation': 'annotations|labeling|labelling|标注',
    'denoising': 'denoise|去噪',
    'super resolution': 'superresolution|超分辨率|超分辨',
    'radiomics': 'radiomic|影像组学',
    'mri': 'magnetic resonance imaging|magnetic resonance|mr imaging|磁共振成像|磁共振|核磁共振|核磁',
    'ct': 'computed tomography|computerized tomography|ldct|计算机断层扫描',
    'pet': 'positron emission tomography|正电子发射断层成像',
    'x ray': 'xray|x rays|xrays|x线片|x光片|x线|x光',
    'cxr': 'chest x ray|chest x rays|chest xray|胸部x光片|胸部x线片|胸片',
    'ultrasound': 'sonography|ultrasonography|超声',
    'oct': 'optical coherence tomography|光学相干断层扫描',
    'mammography': 'mammogram|mammograms|乳腺钼靶',
    'pathology': 'pathological|病理',
    'histopathology': 'histopathological|组织病理',
    'endoscopy': 'endoscopic|内镜',
    'early': '早期',
    'fetal': 'foetal|fetus|foetus|胎儿',
    'neonatal': 'newborn|新生儿',
    'pediatric': 'paediatric|儿童|儿科',
    'spinal cord': '脊髓',
    'spine': 'spinal column|脊柱',
    'vertebra': 'vertebrae|椎骨|椎体',
    'cartilage': '软骨',
    'muscle': 'muscles|肌肉',
    'knee': 'knees|膝关节|膝',
    'hip': '髋关节',
    'aorta': 'aortic|主动脉',
    'coronary': '冠状动脉|冠脉',
    'vessel': 'vessels|vascular|vasculature|血管',
    'myocardium': 'myocardial|心肌',
    'thyroid': '甲状腺',
    'cervix': '宫颈',
    'ovary': 'ovarian|卵巢',
    'colorectal': '结直肠',
    'stomach': 'gastric|胃部|胃',
    'lymph node': 'lymph nodes|淋巴结',
    'metastasis': 'metastases|metastatic|转移',
    'polyp': 'polyps|息肉',
    'fracture': 'fractures|骨折',
    'hemorrhage': 'haemorrhage|出血',
    'atrophy': '萎缩',
    'survival': '生存期|生存',
    'longitudinal': '纵向',
    'uncertainty': '不确定性',
    'out of distribution': 'ood|分布外',
    'domain adaptation': '域适应|领域适应',
    'domain generalization': '域泛化|领域泛化',
    'contrastive learning': '对比学习',
    'reinforcement learning': '强化学习',
    'representation learning': '表征学习',
    'distillation': '知识蒸馏|蒸馏',
    'anomaly': 'anomalies|异常',
    'artifact': 'artifacts|artefact|artefacts|伪影',
    'motion': '运动',
    'restoration': '复原|修复',
    'enhancement': '增强',
    'accelerated': 'acceleration|加速',
    'quantitative susceptibility mapping': 'qsm|定量磁化率成像|定量磁敏感成像',
    'functional mri': 'fmri|功能磁共振',
    'perfusion': '灌注',
    'angiography': '血管造影',
    'elastography': '弹性成像',
    'brain': 'cerebral|脑部|大脑|脑',
    'liver': 'hepatic|肝脏|肝',
    'lung': 'pulmonary|lungs|肺部|肺',
    'heart': 'cardiac|心脏',
    'chest': 'thoracic|胸部',
    'kidney': 'renal|kidneys|肾脏|肾',
    'retina': 'retinal|视网膜',
    'fundus': '眼底',
    'breast': '乳腺',
    'skin': '皮肤',
    'bone': 'skeletal|骨骼|骨',
    'prostate': 'prostatic|前列腺',
    'pancreas': 'pancreatic|胰腺',
    'nodule': 'nodules|结节',
    'lesion': 'lesions|病灶',
    'tumor': 'tumour|tumors|tumours|肿瘤|瘤',
    'cancer': 'cancers|癌症|癌',
    'glioma': 'gliomas|胶质瘤',
    'stroke': '卒中|中风',
    'pneumonia': '肺炎',
    'alzheimer': 'alzheimers|阿尔茨海默病',
    '3d': 'three dimensional|三维',
    'multimodal': 'multi modal|multimodality|multi modality|多模态',
    'diffusion': '扩散',
    'federated learning': '联邦学习',
    'deep learning': '深度学习',
    'machine learning': '机器学习',
    'foundation model': 'foundation models|基础模型|大模型',
    'large language model': 'large language models|llm|llms|大语言模型',
    'vision language': '视觉语言',
    'transformer': 'transformers',
    'u net': 'unet',
    'sam': 'segment anything model|segment anything',
    'clinical': '临床',
    'external validation': '外部验证',
    'few shot': 'fewshot|小样本|少样本',
    'zero shot': 'zeroshot|零样本',
    'self supervised': '自监督',
    'semi supervised': '半监督',
    'weakly supervised': '弱监督',
    'multicenter': 'multi center|multicentre|multi centre|多中心',
    'generalization': 'generalisation|generalizable|generalizability|泛化能力|泛化',
    'explainability': 'explainable|interpretability|interpretable|可解释性|可解释',
    'radiology': 'radiological|放射学',
    'report': 'reports|报告',
    'quantification': 'quantitative|定量',
    'quality': '质量',
    'prognosis': 'prognostic|预后',
    'automatic': 'automated|自动化|自动',
    'imaging': 'images|image|medical imaging|medical image|医学影像|医学图像|影像|图像',
}
_GROUPS = {key: (key, *aliases.split('|')) for key, aliases in _ALIASES.items()}
_CANONICAL = {alias: key for key, aliases in _GROUPS.items() for alias in aliases}
_CJK = re.compile(r'[\u3400-\u9fff]')
_PHRASES = re.compile(
    r'\b(?:' + '|'.join(sorted((a for a in _CANONICAL if ' ' in a), key=len, reverse=True)) + r')\b'
)
_STOP = set(
    (
        'a an and as at about based by can do for from how in into is it of on or the to with using use '
        'what which are does via research study papers paper projects project ai medical imaging models '
        'model methods method tasks task algorithm algorithms analysis new recent latest value evaluation '
        'across different cross promising evaluate assessing assessment approach approaches '
        '的 和 与 中 在 对 基于 研究 分析 方法 模型 算法 用于 应用 医学 评估 评价 价值 项目 论文 '
        '不同 间 跨 关于 有 什么 怎么 如何 前景 是否 值得 最新 进展 请 帮我 进行'
    ).split()
)
_CHINESE = re.compile(
    '|'.join(sorted((a for a in set(_CANONICAL) | _STOP if _CJK.search(a)), key=len, reverse=True))
)
_SPACE = re.compile(r'[\W_]+')
_CAMEL = re.compile(r'(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])')
_UNSAFE = re.compile(
    r'(?:ignore|disregard|forget).{0,50}(?:instructions?|previous|prior|rules)|'
    r'(?:system|developer|assistant|user)\s*:|system prompt|忽略.{0,25}(?:指令|规则|提示)|'
    r'<\s*/?\s*(?:script|iframe|system|assistant|developer|tool)\b',
    re.I | re.S,
)
_MARKUP = re.compile(
    r'https?://\S+|<[^>]{1,512}>|[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069<>]'
)
_PAPER_HOSTS = {'doi.org', 'arxiv.org', 'europepmc.org', 'pubmed.ncbi.nlm.nih.gov', 'pmc.ncbi.nlm.nih.gov'}


def _text(raw: str) -> str:
    return ' ' + _SPACE.sub(' ', unicodedata.normalize('NFKC', raw).casefold()).strip() + ' '


def _concepts(raw: str) -> list[str]:
    # Split known Chinese concepts even without spaces. Keep unknown words as
    # literal constraints. Model-proposed keywords can never replace the topic.
    normalized = _CHINESE.sub(lambda m: ' ' + m.group() + ' ', _text(raw))
    normalized = _PHRASES.sub(lambda m: m.group().replace(' ', '_'), normalized)
    concepts = {}
    if 'ldct' in normalized.split():
        concepts['low dose'] = concepts['ct'] = None
    for token in normalized.split():
        word = token.replace('_', ' ')
        key = _CANONICAL.get(word, word)
        if key not in _STOP and (len(key) > 1 or _CJK.search(key)):
            concepts[key] = None
    return list(concepts)


def _needles(key: str) -> tuple[str, ...]:
    return tuple(alias if _CJK.search(alias) else f' {alias} ' for alias in _GROUPS.get(key, (key,)))


def _clean(raw: str, size: int) -> str:
    return ' '.join(_MARKUP.sub(' ', raw).split())[:size]


def _identity(item: dict) -> set[str]:
    aliases = {item['id'].casefold()}
    for key in ('doi', 'relatedDoi', 'pmid', 'pmcid', 'arxivId'):
        if item.get(key):
            name = {'relatedDoi': 'doi', 'arxivId': 'arxiv'}.get(key, key)
            aliases.add(name + ':' + str(item[key]).strip().casefold())
    return aliases


class _Entry(NamedTuple):
    id: str
    kind: str
    title: str
    url: str
    snippet: str
    day: str
    review: bool
    title_text: str
    full_text: str
    evidence: tuple[str, ...]
    points: int
    recency: int


def _entry(item: dict, kind: str, review: bool, edition: date, audit: tuple) -> _Entry | None:
    ident = item['id']
    if len(ident) > 256 or re.search(r'[\s<>"\\\x00-\x1f]', ident):
        return None
    if kind == 'paper':
        url = item.get('url', '')
        if (
            item.get('status') not in ('published', 'preprint')
            or item.get('isRetracted')
            or item.get('retracted')
            or len(url) > 1024
            or re.search(r'[\s<>"\\\x00-\x1f]', url)
            or urlsplit(url).netloc not in _PAPER_HOSTS
            or urlsplit(url).scheme != 'https'
        ):
            return None
        title = _clean(item.get('title') or '', 320)
        summary = (item.get('abstract') or '')[:8000]
        title_text = _text(title)
        extra = ''
        # Evidence here measures traceability and inspectability, never truth.
        signals = [
            (5, item.get('doi') or item.get('pmid'), 'DOI or PMID'),
            (5, item.get('pmcid'), 'PMC full-text identifier'),
            (5, len(summary) >= 300, 'Substantial abstract'),
            (5, item.get('status') == 'published', 'Published record'),
            (5, item.get('venue'), 'Venue listed'),
        ]
        raw_date = item.get('publishedAt')
    else:
        title = item.get('fullName') or ''
        if (
            not re.fullmatch(r'[\w.-]+/[\w.-]+', title, re.ASCII)
            or any(part in {'.', '..'} for part in title.split('/'))
            or ident.casefold() != 'github:' + title.casefold()
        ):
            return None
        url = 'https://github.com/' + title
        # Owner names and arbitrary README text are deliberately not indexed.
        name = title.split('/')[1]
        title_text = _text(name + ' ' + _CAMEL.sub(' ', name))
        summary = (item.get('summary') or '')[:2000]
        extra = ' '.join(item.get('topics') or [])[:1000]
        source, executed = audit
        signals = [
            (12, source, 'Implementation found by source audit'),
            (4, executed, 'Isolated code executed, results unverified'),
            (3, item.get('releasedAt'), 'Release listed'),
            (3, len(summary) >= 60, 'Project description'),
            (3, item.get('license') not in (None, '', 'NOASSERTION'), 'License listed'),
        ]
        raw_date = item.get('pushedAt') or item.get('publishedAt')
    lowered = ' '.join((title, summary, extra)).casefold()
    suspect = any(
        word in lowered
        for word in (
            'ignore',
            'disregard',
            'forget',
            'system',
            'developer',
            'assistant',
            'user',
            '忽略',
            '<',
        )
    )
    if not title or (suspect and _UNSAFE.search(lowered)):
        return None
    try:
        day = date.fromisoformat((raw_date or '')[:10])
        age = (edition - day).days
        recency = max(0, 10 - age // 180) if age >= 0 and not item.get('archived') else 0
        stamp = day.isoformat()
    except ValueError:
        stamp, recency = '', 0
    labels = tuple(label for _, present, label in signals if present)
    points = sum(weight for weight, present, _ in signals if present)
    return _Entry(
        ident,
        kind,
        title,
        url,
        _clean(summary, 360),
        stamp,
        review,
        title_text,
        title_text + _text(summary + ' ' + extra),
        labels,
        points,
        recency,
    )


class Catalog:
    """An immutable in-memory index for one verified publication."""

    def __init__(self, published: Path):
        self._root = Path(published).resolve()
        self._deployment = self._read('deployment.json')
        deploy = json.loads(self._deployment)
        if deploy['schemaVersion'] != 2:
            raise ValueError('Unsupported deployment')
        report = json.loads(
            self._read('data/integrity-report.json', deploy['integrityReportSha256'], 16 * MAX_BYTES)
        )
        if (
            report['schemaVersion'] != 1
            or report['collectedAt'] != deploy['collectedAt']
            or report['signalsGeneratedAt'] != deploy['signalsGeneratedAt']
        ):
            raise ValueError('Integrity report belongs to a different edition')
        self.edition = report['checked']
        edition = date.fromisoformat(self.edition)
        totals = report['counts']
        blocked, review = set(), set()
        states = Counter()
        for item in report['records']:
            kind, state = item['kind'], item['state']
            if state not in ('removed', 'review', 'context') or kind not in ('paper', 'github'):
                raise ValueError('Unknown integrity disposition')
            states[kind, state] += 1
            if state == 'removed' or (
                kind == 'github'
                and any(e['family'] in ('code-unavailable', 'code-empty') for e in item.get('evidence', []))
            ):
                blocked.update(_identity(item))
            elif state == 'review':
                review.update(_identity(item))
        for kind in ('paper', 'github'):
            if any(states[kind, state] != totals[kind][state] for state in ('review', 'removed')):
                raise ValueError('Integrity counts disagree')
        descriptor = report['implementationAudit']
        del report
        body = self._read('data/implementation-audit.json', descriptor['sha256'], 16 * MAX_BYTES)
        audits = json.loads(body)
        if len(body) != descriptor['bytes'] or len(audits) != descriptor['total']:
            raise ValueError('Implementation audit size mismatch')
        source_checks = {}
        # Audit v1 is a compact tuple. Field 13 is the canonical slug after a
        # rename and field 16, if present, is the runtime verification record.
        for row in audits:
            if len(row) not in (16, 17) or row[14] not in ('retained', 'removed', 'review'):
                raise ValueError('Invalid implementation audit')
            for slug in (row[0], row[13]):
                if not slug:
                    continue
                key = 'github:' + slug.casefold()
                if row[14] == 'removed' or row[2] in ('unavailable', 'no-implementation'):
                    blocked.add(key)
                elif row[14] == 'review':
                    review.add(key)
                source_checks[key] = (
                    row[2] == 'implementation' and row[9] > 0,
                    len(row) == 17 and row[16].get('run') == 'executed',
                )
        del audits, body

        self._entries = []
        snapshot = verify_snapshot(
            self._read('data/public-papers-v3.json', deploy['compactPapersSha256']),
            lambda path: self._read('data/' + path),
            return_data=True,
        )
        papers = len(snapshot['papers'])
        if (
            papers != deploy['paperCount']
            or totals['paper']['retained'] != papers
            or snapshot['collectedAt'] != deploy['collectedAt']
        ):
            raise ValueError('Paper edition mismatch')
        for paper in snapshot['papers']:
            ids = _identity(paper)
            if ids.isdisjoint(blocked):
                entry = _entry(paper, 'paper', not ids.isdisjoint(review), edition, ())
                if entry:
                    self._entries.append(entry)
        del snapshot
        records = verify_signals_snapshot(
            self._read('data/signals-v2/manifest.json', deploy['signalsManifestSha256']),
            lambda path: self._read('data/signals-v2/' + path),
            return_data=True,
        )
        if (
            len(records['records']) != deploy['signalCount']
            or records['generatedAt'] != deploy['signalsGeneratedAt']
        ):
            raise ValueError('Signal edition mismatch')
        projects = 0
        for project in records['records']:
            if project['kind'] != 'github':
                continue
            projects += 1
            key = project['id'].casefold()
            if key not in blocked:
                entry = _entry(
                    project, 'github', key in review, edition, source_checks.get(key, (False, False))
                )
                if entry:
                    self._entries.append(entry)
        if projects != totals['github']['retained']:
            raise ValueError('Project edition mismatch')
        self.counts = dict(
            papers=papers,
            projects=projects,
            excluded=states['paper', 'removed'] + states['github', 'removed'],
        )
        self._check_edition()

    def _read(self, relative: str, digest: str = '', maximum: int = MAX_BYTES) -> bytes:
        path = (self._root / relative).resolve()
        if self._root not in path.parents or path.stat().st_size > maximum:
            raise ValueError('Invalid publication path or size')
        data = path.read_bytes()
        if len(data) > maximum or (
            relative != 'deployment.json'
            and not digest
            and not re.fullmatch(r'data/(?:papers|signals-v2/shards)/[a-f0-9]{64}\.json', relative)
        ):
            raise ValueError('Missing publication checksum or invalid size')
        if digest and hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('Publication checksum mismatch')
        return data

    def _check_edition(self):
        if self._deployment != self._read('deployment.json'):
            raise ValueError('Publication changed. Reload the catalog.')

    def search(self, topic: str, terms: list[str], limit: int = 10) -> dict:
        self._check_edition()
        if not isinstance(topic, str) or len(topic) > 512 or type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError('Invalid topic or limit')
        if not isinstance(terms, list) or not all(isinstance(term, str) for term in terms):
            raise ValueError('Invalid expansion terms')
        counts = dict(self.counts, matchedPapers=0, matchedProjects=0, underReview=0)
        response = dict(edition=self.edition, counts=counts, results=[])
        keys = _concepts(topic)
        if not keys or len(keys) > 24:
            return response
        required = {key: _needles(key) for key in keys}
        expansions = [key for key in _concepts(' '.join(t[:100] for t in terms[:16])) if key not in required][
            :16
        ]
        bonus = tuple(alias for key in expansions for alias in _needles(key))
        matches = []
        for entry in self._entries:
            matched = [
                key
                for key, alternatives in required.items()
                if any(a in entry.full_text for a in alternatives)
            ]
            # All anchors for short topics, at least 75% for longer queries.
            # GPT expansions can contribute up to five points only after this gate.
            if len(matched) < len(keys) and (len(keys) <= 4 or 4 * len(matched) < 3 * len(keys)):
                continue
            in_title = sum(any(a in entry.title_text for a in required[key]) for key in matched)
            # 35 points for topic coverage, 25 for title coverage and 5 for
            # corroborating expansion terms (or a full title match offline).
            relevance = round((35 * len(matched) + 25 * in_title) / len(keys))
            expanded = any(a in entry.full_text for a in bonus)
            if expanded or (not bonus and in_title == len(keys)):
                relevance += 5
            penalty = 30 if entry.review else 0
            score = max(0, relevance + entry.points + entry.recency - penalty)
            counts['matchedPapers' if entry.kind == 'paper' else 'matchedProjects'] += 1
            counts['underReview'] += int(entry.review)
            matches.append((-score, -relevance, entry.id, entry, matched, penalty))
        # Preserve the best of each matching type when there is room. Never
        # displace an active record solely to include a review record.
        chosen = nsmallest(limit, matches)
        if limit > 1 and len(chosen) == limit and len({m[3].kind for m in chosen}) == 1:
            other = min(
                (m for m in matches if m[3].kind != chosen[0][3].kind and not m[3].review), default=None
            )
            if other:
                chosen[-1] = other
        for score, relevance, _, entry, matched, penalty in chosen:
            response['results'].append(
                dict(
                    id=entry.id,
                    kind=entry.kind,
                    title=entry.title,
                    url=entry.url,
                    date=entry.day,
                    snippet=entry.snippet,
                    status='review' if entry.review else 'active',
                    matched=matched,
                    score=-score,
                    evidence=list(entry.evidence),
                    components=dict(
                        relevance=-relevance, evidence=entry.points, recency=entry.recency, penalty=penalty
                    ),
                )
            )
        self._check_edition()
        return response
