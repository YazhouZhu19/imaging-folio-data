"""Inspect public Git blobs statically. Never import, build or execute submitted code.

A source witness can answer the existence question. The absence decision needs
a closed tree, content checks of every potential source, and separate review.
"""

import ast
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
from pathlib import PurePosixPath
import re
import threading
import time
import zipfile
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import build_opener, HTTPRedirectHandler, Request

if __package__:
    from .integrity_repository_checks import oid, repository
    from .integrity_recursive_trees import category as file_category
else:
    from integrity_repository_checks import oid, repository
    from integrity_recursive_trees import category as file_category

CODE = set(
    'py pyw pyx pxd ipynb r rmd qmd jl m mm matlab cpp hpp cxx cc c cu cuh h hh c++ cxx cs rs go java ts tsx js mjs cjs jsx vue svelte dart swift kt kts scala lua f90 f95 f for rb php pl sas stan sql sh bash zsh ps1 bat cmd tcl groovy clj vb fs elm ex exs rsx pro sc k shad frag vert cl shader gd wls wl sml zig nim hlsl slurm'.split()
)
DOC = set('md markdown rst adoc txt mdx'.split())
CONFIG = set('yml yaml toml json xml cfg ini lock gradle cmake in csv html htm css scss'.split())
EXCLUDE = re.compile(
    r'(^|/)(?:\.?venv|\.?env|node_modules|__pycache__|third[ _-]?party|site-packages|dist-packages|[\w.-]+\.dist-info|lib/python\d+\.\d+|vendors?|dist|build|external|\.git|\.github|\.ipynb_checkpoints|Pods|generated)(?:/|$)|(?:\.min\.[jt]s|\.generated\.\w+|_pb2\.py|\.g\.dart|\.designer\.(?:cs|vb)|\.g\.cs)$',
    re.I,
)
BUILD = re.compile(
    r'(^|/)(?:CMakeLists\.txt|(?:Gnu)?Makefile|Dockerfile|Jenkinsfile|PKGBUILD|build\.(?:xml|gradle(?:\.kts)?|sh)|settings\.gradle(?:\.kts)?|gradlew|vite\.config\.\w+|webpack\.config\.\w+|.*(?:Tests?|Spec)\.(?:cs|java|kt))$|(?:\.cmake|\.gradle|\.install|\.build)$',
    re.I,
)
AUX = re.compile(
    r'(^|/)(?:tests?|testing|fixtures?|mocks?|examples?|sample|tutorials?|docs?|migrations|benchmarks?)(?:/|$)|(^|/)(?:test_|conftest\.|setup\.py|manage\.py)|(?:_test|\.spec|\.test)\.',
    re.I,
)
CORE = re.compile(
    r'(?:segmen|analy[sz]|pipeline|process|infer|predict|recons|medical|models?|classif|train|detect|network|validation|evaluat|dicom|registration|loss|image|(?:unet|net|cnn|app|main)\.)',
    re.I,
)
MATERIAL = re.compile(
    r'\b(?:curated (?:list|collection)|awesome[- ]|reading list|list of (?:papers|articles)|paper list|survey of|course notes|literature review|bibliography|dataset only|data only)\b',
    re.I,
)
PROMISE = re.compile(
    r'\b(?:coming soon|under construction|work in progress|code (?:is )?(?:coming|will|not yet)|will (?:be )?(?:release|available|upload|publish)|to be (?:added|released|uploaded)|placeholder|not (?:yet )?implemented)\b',
    re.I,
)
OUTSIDE = re.compile(
    r'(?i)(?:colab\.research\.google|drive\.google|huggingface\.co|zenodo\.org|kaggle\.com|dropbox\.com|gitlab\.com|bitbucket\.org|pypi\.org|figshare\.com|sourceforge|osf\.io|github\.com/[\w.-]+/[\w.-]+/(?:releases|tree|blob)|\b(?:pip install|conda install|docker pull|git clone|npm install|download (?:the )?code)\b)'
)
BASIC = {
    'print',
    'len',
    'range',
    'str',
    'int',
    'float',
    'list',
    'dict',
    'set',
    'tuple',
    'input',
    'exit',
    'open',
    'type',
    'isinstance',
    'super',
    'enumerate',
    'zip',
    'Exception',
    'NotImplementedError',
}
TRIVIAL = re.compile(
    r'^(?:(?:import|from|package|using|require|include)\b|(?:console\.log|print|echo|pass|return|raise|assert|exit|todo|notimplemented)\b)',
    re.I,
)
markers = (
    'example.com',
    'hello world',
    'react logo',
    'learn react',
    'create-next-app',
    'edit src/app',
    'to get started, edit',
    'this is a simple counter',
    'welcome to next.js',
    'vite + react',
)
MAX_RAW = 12 * 1024 * 1024
MAX_INFLATED_SOURCE = 24 * 1024 * 1024


def utc():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def suffix(path):
    return (
        PurePosixPath(path.strip()).name.rsplit('.', 1)[-1].lower() if '.' in PurePosixPath(path).name else ''
    )


def source(path):
    return (
        suffix(path)
        in CODE
        | {
            'ijm',
            'tf',
            'hcl',
            'do',
            'sas',
            'sps',
            'groovy',
            'hx',
            'cuh',
            'xaml',
            'jsh',
            'applescript',
            'vba',
            'mjs',
            'ij',
            'au3',
            'pde',
            'bsh',
            'mac',
            'gms',
            'mi',
            'sci',
            'sce',
            'ino',
            'scm',
            'nlogo',
            'sbatch',
            'tcl',
        }
        or file_category(path) == 'source'
        or PurePosixPath(path).name.lower() in {'bash', 'jupyterfile', 'build'}
    )


DEPENDENCY_JS = re.compile(
    r'(?i)(?:^|/)bower_components/|(?:^|/)(?:jquery|three|socket\.io|chart|bootstrap|vue|echarts|lodash|react(?:-dom)?|highlight|popper|d3|angular|cordova|leaflet|moment|webcomponents|require|knockout|underscore|mathjax|polyfill|html2canvas|jspdf|core-js|fontawesome|tensorflow|opencv|plotly|materialize)(?:[.\d_-][\w.\-]*)?\.js$'
)
SETUP = re.compile(
    r'(?i)(?:^|/)(?:installation of |setting up (?:cuda|the environment)|(?:install|setup|run_docker|docker-entrypoint|configure|init_env|prepare_env|download_weights)(?:[_.-][^/]*)?$)'
)


def role(path):
    base = PurePosixPath(path).name.lower()
    if EXCLUDE.search(path) or DEPENDENCY_JS.search(path):
        return 'dependency'
    if BUILD.search(path) or SETUP.search(path):
        return 'support'
    if source(path):
        # A Java/Kotlin package prefix is often part of an Android application.
        # Keep real example directories and test source sets separate.
        context = re.sub(r'(?i)(^|/)((?:com|org)/)example/', r'\1\2', path) if suffix(path) in ('java', 'kt') else path
        return 'support' if AUX.search(context) else 'source'
    if suffix(path) in DOC or base in (
        'readme',
        'license',
        'licence',
        'changelog',
        'notice',
        'authors',
        'citation',
    ):
        return 'document'
    return 'other'


def rank(item):
    path, ident, size = item
    ext = suffix(path)
    priority = {'source': 0, 'support': 5, 'document': 6, 'other': 8, 'dependency': 10}[role(path)]
    if ext in ('sh', 'bat', 'sql', 'cmd', 'bash', 'ps1', 'slurm') or not ext:
        priority += 2
    if ext in ('css', 'scss', 'less', 'sass', 'tex', 'sty', 'cmake', 'proto', 'gradle', 'htm', 'html'):
        priority += 3
    if path.lower().endswith('__init__.py'):
        priority += 3
    if ext == 'ipynb' and size > 500000:
        priority += 1
    if size > MAX_RAW:
        priority += 12
    return (
        priority,
        size < 480,
        not bool(CORE.search(PurePosixPath(path).name)),
        '/' not in path,
        ext not in ('py', 'm', 'r', 'jl', 'cpp', 'ipynb', 'java', 'cs', 'rs', 'ts', 'js', 'go'),
        'readme' not in path.lower(),
        abs(min(size, 100000) - 8000),
        path,
    )


def git_hash(body, ident):
    fun = hashlib.sha1 if len(ident) == 40 else hashlib.sha256
    return fun(b'blob %d\0' % len(body) + body).hexdigest()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Reader:
    def __init__(self, delay=0.06, timeout=20):
        self.lock = threading.Lock()
        self.delay = delay
        self.timeout = timeout
        self.next = 0
        self.cooldown = 0
        self.stats = Counter()
        self.local = threading.local()

    def take(self):
        while True:
            with self.lock:
                now = time.monotonic()
                when = max(self.cooldown, self.next)
                if when <= now:
                    self.next = now + self.delay
                    self.stats['requests'] += 1
                    return
            time.sleep(min(5, when - now))

    def fetch(self, slug, head, path, ident, size):
        if not slug or repository(slug) != slug or not oid(head) or not oid(ident) or len(ident) != len(head):
            raise ValueError('Invalid repository or object')
        if not path or len(path) > 2048 or any(x in ('', '.', '..') for x in path.split('/')) or '\0' in path:
            return None, 'unsafe-path'
        if size > MAX_RAW:
            return None, 'oversize'
        if not hasattr(self.local, 'opener'):
            self.local.opener = build_opener(NoRedirect())
        address = 'https://raw.githubusercontent.com/' + slug + '/' + head + '/' + quote(path, safe='/')
        req = Request(
            address, headers={'User-Agent': 'Imaging-Folio-Source-Review/1.0', 'Accept-Encoding': 'gzip'}
        )
        error = 'transport'
        for retry in range(3):
            self.take()
            try:
                with self.local.opener.open(req, timeout=self.timeout) as r:
                    if r.status != 200:
                        return None, 'http-' + str(r.status)
                    body = r.read(MAX_RAW + 1)
                    if len(body) > MAX_RAW:
                        return None, 'oversize'
                    if r.headers.get('Content-Encoding') == 'gzip':
                        with gzip.GzipFile(fileobj=io.BytesIO(body)) as stream:
                            body = stream.read(MAX_RAW + 1)
                if len(body) > MAX_RAW:
                    return None, 'oversize'
                if git_hash(body, ident) == ident:
                    with self.lock:
                        self.stats['blobs'] += 1
                        self.stats['verifiedBytes'] += len(body)
                    return body, None
                if body.startswith(b'version https://git-lfs.github.com/') or size == 130:
                    return None, 'pointer'
                error = 'content-mismatch'
            except HTTPError as exc:
                error = 'http-' + str(exc.code)
                if exc.code == 429 or exc.headers.get('Retry-After'):
                    wait = exc.headers.get('Retry-After', '')
                    with self.lock:
                        self.cooldown = max(
                            self.cooldown, time.monotonic() + max(60, int(wait) if wait.isdigit() else 60)
                        )
                elif exc.code in (301, 302, 403, 404, 410, 451):
                    return None, error
            except (OSError, ValueError, EOFError):
                error = 'transport'
            if retry < 2:
                time.sleep(1 + 2 * retry)
        with self.lock:
            self.stats[error] += 1
        return None, error


def python_metrics(text):
    # Parse syntax only. Refuse oversized or excessively nested source.
    if len(text) > 550000 or any(len(s) > 25000 for s in text.splitlines()):
        return None
    cleaned = '\n'.join(l if not l.lstrip().startswith(('!', '%', '?')) else '' for l in text.splitlines())
    try:
        parsed = ast.parse(cleaned)
    except (SyntaxError, ValueError, RecursionError, MemoryError, OverflowError):
        return None
    calls = set()
    stmts = ops = funcs = loops = 0
    live = 0
    for n in ast.walk(parsed):
        if isinstance(n, ast.stmt) and not isinstance(
            n, (ast.Pass, ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.Raise)
        ):
            if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)):
                stmts += 1
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs += 1
        if isinstance(n, (ast.For, ast.While, ast.comprehension, ast.If)):
            loops += 1
        if isinstance(n, (ast.BinOp, ast.Subscript, ast.AugAssign, ast.ListComp, ast.Compare, ast.MatMult)):
            ops += 1
        if isinstance(n, ast.Call):
            key = getattr(n.func, 'attr', None) or getattr(n.func, 'id', None)
            if key and key not in BASIC:
                calls.add(key)
                live += 1
    strong = stmts >= 5 and (
        (len(calls) >= 3 and live >= 4)
        or (len(calls) >= 2 and ops + loops >= 3)
        or (funcs and ops >= 5 and loops >= 1)
    )
    return (
        'logic' if strong else 'stub' if not (ops or calls or loops) else 'limited',
        f'{stmts} statements, {funcs} functions, {len(calls)} distinct calls, {ops} operations',
    )


def lexical(text, ext):
    if len(text) > 2_000_000 or '\x00' in text:
        return 'unreadable', 'Binary or oversized text'
    clean = re.sub(r'/\*.*?\*/', ' ', text, flags=re.S)
    lines = []
    for line in clean.splitlines():
        line = line.strip()
        if not line or line.startswith(('#', '//', '/*', '*', '--', '%', ';')):
            continue
        line = re.sub(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'', '""', line[:2500]).strip()
        line = re.split(r'\s+(?://|#|%)', line)[0]
        if line and not TRIVIAL.match(line) and re.search('[a-zA-Z]', line):
            lines.append(line)
    code = '\n'.join(lines)
    calls = (
        set(re.findall(r'\b([a-zA-Z_]\w*)\s*\(', code))
        - BASIC
        - {'if', 'for', 'while', 'switch', 'catch', 'return', 'function', 'map', 'require', 'log'}
    )
    ops = len(
        re.findall(
            r'(?:<-|:=|=>|(?<![<>!=])=(?!=)|\+=|-=|\*=|\b(?:for|while|switch|if|function|class|func|def|await)\b)',
            code,
        )
    )
    evidence = f'{len(lines)} nontrivial lines, {len(calls)} distinct calls, {ops} operations'
    if not lines:
        return 'stub', evidence
    return ('logic' if len(set(lines)) >= 7 and len(calls) >= 3 and ops >= 3 else 'limited'), evidence


def inspect_document(path, text):
    """Inspect embedded code without treating install examples as a delivered application."""
    guessed = suffix(path.rsplit('.', 1)[0])
    if suffix(path) == 'txt' or guessed in CODE:
        if guessed in {'py', 'pyw'} or re.search(r'(?m)^\s*(?:import \w+|from \w+ import |def \w+\()', text):
            result = python_metrics(text)
            if result and result[0] == 'logic':
                return 'logic', 'Embedded Python AST, ' + result[1]
        if (
            text.startswith('#!')
            or guessed in ('sh', 'bash')
            or re.search(r'(?m)^\s*(?:fslmaths|melodic|flirt|bet|fslroi)\s+', text)
        ):
            result = inspect_blob('script.sh', text.encode())
            if result[0] == 'logic':
                return 'logic', 'Embedded script, ' + result[1]
        if re.search(r'(?m)^(?:\w+\s*<-|library\(|function\s+\w+|const\s+\w+\s*=)', text):
            result = lexical(text, guessed)
            if result[0] == 'logic':
                return 'logic', 'Script in a text file, ' + result[1]
    fences = chr(96) * 3
    for match in re.finditer(
        '(?:' + fences + r'|~~~)(py(?:thon)?|js|sh|r|java|matlab|cpp)\s*\n(.+?)(?:' + fences + r'|~~~)',
        text,
        re.I | re.S,
    ):
        lang = match[1].lower()
        kind, info = inspect_blob('example.' + ('py' if lang == 'python' else lang), match[2].encode())
        if kind == 'logic':
            return 'snippet', 'Embedded code example, ' + info
    if OUTSIDE.search(text) or fences in text or '~~~' in text:
        return 'external', 'Embedded snippets or a distribution link'
    if MATERIAL.search(text):
        return 'material', 'Resource collection or study materials'
    if PROMISE.search(text):
        return 'promise', 'Pending or incomplete implementation stated'
    return 'document' if role(path) == 'document' else 'config', 'Non-source text'


def inspect_zip(body):
    """Only read bounded, regular source members in memory, never unpack the archive."""
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            seen = inflated = 0
            for member in z.infolist():
                name = member.filename
                if (
                    member.file_size > 1000000
                    or member.compress_size == 0
                    or member.file_size > 100 * member.compress_size
                    or role(name) != 'source'
                    or PRIVATE.search(name)
                    or member.flag_bits & 1
                    or member.external_attr >> 28 == 10
                    or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                ):
                    continue
                inflated += member.file_size
                if inflated > MAX_INFLATED_SOURCE:
                    return 'unreadable', 'Archive exceeds safe source expansion size'
                with z.open(member) as stream:
                    raw = stream.read(1000001)
                if len(raw) != member.file_size:
                    continue
                seen += 1
                kind, detail = inspect_blob(name, raw)
                if kind == 'logic':
                    return kind, 'Code in a ZIP member, ' + detail
            return 'limited', f'{seen} eligible archive members checked'
    except (ValueError, RuntimeError, zipfile.BadZipFile, EOFError, OSError, NotImplementedError):
        return 'unreadable', 'Unreadable ZIP'


def inspect_blob(path, body):
    if body.startswith((b'\xff\xfe', b'\xfe\xff')):
        try:
            body = body.decode('utf-16').encode()
        except UnicodeError:
            return 'unreadable', 'Invalid UTF-16'
    if body.startswith(b'version https://git-lfs.github.com/') or b'\x00' in body[:2048]:
        return 'unreadable', 'Pointer or binary'
    try:
        text = body.decode('utf-8-sig')
    except UnicodeError:
        if (
            not source(path)
            or b'\0' in body
            or re.search(rb'[\x01-\x08\x0b\x0e-\x1f]', body)
            or sum(b < 128 for b in body) < len(body) * 0.78
        ):
            return 'unreadable', 'Unrecognized encoding'
        # Preserve ASCII programming syntax. Mask non-ASCII bytes in legacy comments.
        text = body.decode('ascii', 'replace')
    if not text.strip():
        return 'stub', 'Empty text'
    ext = suffix(path)
    if not ext:
        if text.lstrip().startswith('{') and '"cells"' in text and '"nbformat"' in text:
            return inspect_blob('embedded.ipynb', body)
        if text.startswith('#!'):
            if re.search(r'\bpython[\d.]*\b', text.splitlines()[0]):
                return inspect_blob('embedded.py', body)
            if re.search(r'\b(?:bash|sh|zsh)\b', text.splitlines()[0]):
                return inspect_blob('embedded.sh', body)
        if re.search(r'(?m)^(?:from \w+ import |import \w+|def \w+\()', text):
            result = python_metrics(text)
            if result and result[0] == 'logic':
                return result[0], 'Embedded Python AST, ' + result[1]
    if ext == 'nlogo':
        program = text.split('@#$#@#$#@', 1)[0]
        procedures = len(re.findall(r'(?mi)^\s*to(?:-report)?\s+\S+', program))
        commands = len(re.findall(r'(?mi)^\s*(?:ask|if|ifelse|set|report|repeat|while|foreach)\s+', program))
        return (
            'logic' if procedures and commands >= 5 else 'limited',
            f'{procedures} procedures, {commands} commands',
        )
    if ext == 'scm':
        program = re.sub(r'(?m);.*$', '', text)
        forms = set(re.findall(r'\(([a-zA-Z][\w?-]*)\s+', program))
        live = len(
            forms & {'define', 'define*', 'let', 'let*', 'cond', 'if', 'lambda', 'map', 'apply', 'for-each'}
        )
        return (
            'logic' if len(forms) >= 8 and live >= 2 else 'limited',
            f'{len(forms)} distinct forms, {live} logic forms',
        )
    if not source(path):
        return inspect_document(path, text)
    if ext in ('html', 'htm', 'xhtml', 'vue', 'svelte'):
        scripts = re.findall(r'<script\b([^>]*)>(.*?)</script\s*>', text, re.S | re.I)
        code = '\n'.join(
            part for attr, part in scripts if not re.search(r'(?:src\s*=|json|template|ld\+)', attr, re.I)
        )
        if not code.strip():
            return (
                ('external', 'External script or linked resource')
                if scripts or OUTSIDE.search(text)
                else ('document', 'Markup without inline script')
            )
        text = code
    if ext in ('css', 'less', 'scss', 'sass', 'tex', 'sty', 'proto', 'cmake'):
        return 'config', 'Style, document or schema definitions'
    if ext in ('tf', 'hcl'):
        blocks = len(re.findall(r'(?m)^\s*(?:resource|module|data)\s+"', text))
        fields = len(re.findall(r'(?m)^\s*\w+\s*=', text))
        return (
            'logic' if blocks and fields >= 3 else 'limited',
            f'{blocks} infrastructure blocks, {fields} settings',
        )
    if ext in ('sh', 'bash', 'zsh', 'csh', 'fish', 'ps1', 'slurm', 'sbatch') or text.startswith(
        ('#!/bin/sh', '#!/bin/bash')
    ):
        commands = set()
        control = 0
        for line in text.splitlines():
            line = line.strip()
            if not line or line[0] == '#':
                continue
            if re.match(r'(?:for|while|if|case|until)\b', line):
                control += 1
            m = re.match(r'(?:[^ ]*/)?([a-zA-Z][a-zA-Z0-9._-]*)\s+\S+', line)
            if m and m[1] not in (
                'echo',
                'printf',
                'for',
                'if',
                'while',
                'export',
                'cd',
                'set',
                'module',
                'source',
                'exit',
                'return',
                'mkdir',
                'read',
                'do',
                'case',
            ):
                commands.add(m[1])
        return (
            'logic' if len(commands) >= 3 or (len(commands) >= 2 and control) else 'limited',
            f'{len(commands)} distinct shell commands, {control} control statements',
        )
    if ext == 'ipynb':
        try:
            obj = json.loads(text)
            cells = obj['cells']
            sources = [''.join(c.get('source') or '') for c in cells if c['cell_type'] == 'code']
            if not sources:
                return 'stub', 'Notebook with zero code cells'
            text = '\n'.join(sources)
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return 'unreadable', 'Unparsed notebook'
    if any(m in text.lower() for m in markers) and len(text) < 3500:
        return 'template', 'Scaffold markers'
    if ext in ('py', 'pyw', 'ipynb'):
        result = python_metrics(text)
        if result:
            kind, detail = result
            return kind, (f'{len(sources)} code cells, ' if ext == 'ipynb' else 'Python AST, ') + detail
        if ext != 'ipynb':
            return 'unreadable', 'Python syntax could not be checked'
    kind, detail = lexical(text, ext)
    if ext == 'ipynb':
        detail = f'{len(sources)} code cells, ' + detail
    if ext in ('html', 'htm', 'xhtml', 'vue', 'svelte'):
        detail = 'Inline script, ' + detail
    return kind, detail


PRIVATE = re.compile(
    r'(^|/)(?:\.env|\.git(?:/|$)|id_rsa|\.npmrc|\.netrc|credentials?\.|secrets?\.|\.ssh/)', re.I
)
SCRIPT_NAME = re.compile(
    r'(?i)(?:^|/)(?:main|train|run|setup|launch|classify|predict|infer|evaluate|test|build|'
    r'predictor|preprocess|convert|segment|install|start|analy[sz]e|pipeline|script)(?:[-_][\w-]+)?$'
)
IMAGE_NAME = re.compile(r'(?i)(?:^|/)(?:DICOMDIR|(?:IM|IMG|DCM|I|Z)?[-_]?\d+|[a-f\d]{24,})$')


def candidates(row):
    if len(row['sizes']) != len(row['files']):
        raise ValueError('Missing object size')
    executables = set(row.get('executables', []))
    items = sorted(
        [
            (p, k, n)
            for (p, k), n in zip(row['files'], row['sizes'])
            if (
                source(p)
                or role(p) in ('document', 'support')
                or (
                    not suffix(p)
                    and not PurePosixPath(p).name.startswith('.')
                    and not IMAGE_NAME.search(p)
                    and (p in executables or SCRIPT_NAME.search(p) or 0 < n <= MAX_RAW)
                )
                or suffix(p) in ('htm', 'html', 'wdl', 'cwl', 'awk', 'nf', 'rake', 'smk')
                or (
                    suffix(p) in ('yml', 'yaml', 'json', 'toml', 'xml', 'ini', 'cfg')
                    and n < 180000
                    and re.search('package|pyproject|model|pipeline|composer|config|environment', p, re.I)
                )
            )
            and not EXCLUDE.search(p)
            and not PRIVATE.search(p)
            and not re.search(
                r'(?:^|/)(?:licen[cs]e|copyright|changelog|notice|citation|security|authors|requirements|contributing)(?:\.|$)',
                p,
                re.I,
            )
        ],
        key=rank,
    )
    items += [
        (p, k, n)
        for p, k, n in row.get('archives', [])
        if suffix(p) in ('zip', 'whl') and not EXCLUDE.search(p) and not PRIVATE.search(p)
    ]
    if items:
        return items
    # A dependency-only or data-only tree is inconclusive. Look for project
    # descriptors without pulling entire package trees or unnamed scan data.
    return sorted(
        [
            (p, k, n)
            for (p, k), n in zip(row['files'], row['sizes'])
            if not PRIVATE.search(p)
            and role(p) != 'dependency'
            and (
                suffix(p) in DOC | {'spec', 'nix', 'rtf', 'bib', 'ebuild', 'vi'}
                or PurePosixPath(p).name.lower() in ('read.me', 'dataset_description.json', 'manifest.json')
            )
        ],
        key=rank,
    )


def inspect_tree(row, reader, prior=()):
    """Read eligible objects until direct logic is verified, or exhaust every candidate.

    A failed request never counts as implementation evidence. Equal Git objects
    in the same language and role can reuse an analysis, retaining every path.
    """
    slug = row.get('canonical') or row['name']
    head = row['head']
    items = candidates(row)
    done = {(x['path'], x['oid']): x for x in prior if not x.get('error')}
    analyses = {}
    found = False
    for path, ident, size in items:
        if (path, ident) in done:
            found |= done[path, ident]['kind'] == 'logic' and role(path) not in ('support', 'dependency')
            if found:
                break
            continue
        path_role = role(path)
        key = ident, path_role, suffix(path)
        # Non-source paths can imply an embedded language (e.g. train.py.txt).
        reusable = path_role == 'source'
        if reusable and key in analyses:
            done[path, ident] = dict(analyses[key], path=path)
            continue
        body, error = reader.fetch(slug, head, path, ident, size)
        note = dict(path=path, oid=ident, bytes=size, role=path_role)
        if error:
            note.update(kind='missing', error=error)
        else:
            category, info = inspect_zip(body) if suffix(path) in ('zip', 'whl') else inspect_blob(path, body)
            note.update(kind=category, info=info, bytes=len(body), sha256=hashlib.sha256(body).hexdigest())
            if reusable:
                analyses[key] = note
            if category == 'logic':
                if path_role in ('support', 'dependency'):
                    note['info'] = 'Support or dependency code only, ' + info
                else:
                    found = True
        done[path, ident] = note
        if found:
            break
    return dict(
        name=row['name'],
        head=head,
        tree=row['tree'],
        stamp=utc(),
        canonical=slug,
        complete=row['complete'],
        sourceCandidates=row['source'],
        targeted=len(items),
        found=found,
        inspected=list(done.values()),
        trees=row['trees'],
        blobs=row['blobs'],
    )
