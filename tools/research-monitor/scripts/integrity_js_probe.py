"""Probe pinned JavaScript functions using a local, deny-by-default macOS worker.

Offline, optional follow-up. Only an eligible numeric function can run. A
successful call is evidence about that function, never an accuracy assessment
or a reason to exclude a project. Untrusted source travels over stdin only.
"""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

if __package__:
    from . import integrity_implementation as src
else:
    import integrity_implementation as src

PARSER_SHA256 = '3ae902c92cc44dace175c0e69e13a4b0899f6983c6121d76b9ab8dd5795e7675'  # TypeScript 5.9.3
SCRIPT = Path(__file__).resolve().with_suffix('.cjs')
BUNDLED = re.compile(
    r'(?i)(?:^|/)(?:_next|_site|_static|_expo|packages|bower_components|\.next|generated|'
    r'docs_sphinx[^/]*)(?:/|$)|(?:^|/)(?:webflow|doctools|searchindex|gulpfile)\.js$|'
    r'(?:[-._]min|\.bundle|[._-][0-9a-f]{8,})\.js$'
)


def sandbox(node, parser):
    """No network, subprocess creation, project files, secrets or writable locations."""
    metadata = {p for obj in (node, parser) for p in obj.parents}

    def literal(path):
        return '(literal ' + json.dumps(str(path)) + ')'

    return f"""(version 1)
(deny default)
(allow process-exec {literal(node)})
(allow file-read* (subpath "/System/Library") (subpath "/usr/lib") (subpath "/usr/share")
  (subpath "/private/var/db/timezone") {literal(node)} {literal(parser)}
  {literal(parser.parents[1] / 'package.json')}
  (literal "/dev/urandom") (literal "/dev/null") (literal "/dev/random"))
(allow sysctl-read)
(allow mach-lookup (global-name "com.apple.system.logger")
  (global-name "com.apple.system.notification_center"))
(allow file-map-executable {literal(node)} (subpath "/System/Library") (subpath "/usr/lib"))
(allow file-read-metadata (literal "/usr") (literal "/private/tmp") {' '.join(map(literal, metadata))})
(import "dyld-support.sb")
(allow mach-bootstrap)
(allow syscall*)"""


def worker():
    if sys.platform != 'darwin' or not Path('/usr/bin/sandbox-exec').is_file():
        raise RuntimeError('An isolated macOS worker is required. No unsandboxed fallback.')
    parser = (SCRIPT.parents[1] / 'node_modules/typescript/lib/typescript.js').resolve(strict=True)
    if hashlib.sha256(parser.read_bytes()).hexdigest() != PARSER_SHA256:
        raise RuntimeError('Unverified TypeScript parser')
    node = Path(shutil.which('node') or '/nonexistent/node').resolve(strict=True)
    return [
        '/usr/bin/sandbox-exec',
        '-p',
        sandbox(node, parser),
        str(node),
        '--experimental-vm-modules',
        '--no-warnings',
        '--jitless',
        '--disable-proto=throw',
        '--disallow-code-generation-from-strings',
        '--max-old-space-size=192',
        '--input-type=commonjs',
        '-e',
        SCRIPT.read_text(),
        str(parser),
        '--macos-isolated-probe',
    ]


def probe(command, sources):
    """Return one receipt per object. Split a failed batch to isolate resource failures."""
    try:
        result = subprocess.run(
            command,
            env={'HOME': '/nonexistent', 'PATH': '/usr/bin', 'UV_THREADPOOL_SIZE': '1', 'LANG': 'C'},
            cwd='/private/tmp',
            input=json.dumps(sources).encode(),
            capture_output=True,
            timeout=12,
        )
        if result.returncode:
            if b'sandbox-exec:' in result.stderr or result.returncode > 0:
                raise RuntimeError('The isolated JavaScript worker could not start')
            raise ValueError('Worker exhausted resources')
        data = json.loads(result.stdout)
        if not isinstance(data, list) or len(data) != len(sources):
            raise ValueError('Incomplete worker response')
        return data
    except (subprocess.TimeoutExpired, ValueError):
        mid = len(sources) // 2
        if not mid:
            return [dict(parsed=0, tried=0)]
        return probe(command, sources[:mid]) + probe(command, sources[mid:])


def manifest(plans, objects):
    """Deduplicate exact Git objects across forks without changing per-project paths."""
    targets = defaultdict(dict)
    paths = {}
    for plan in plans:
        with plan.open() as f:
            for row in map(json.loads, f):
                name = row['name']
                pairs = [tuple(obj[:2]) for obj in row.get('files', [])]
                pairs.extend((i['path'], i['oid']) for i in row.get('inspected', []))
                for path, ident in pairs:
                    if (
                        src.suffix(path) not in ('js', 'mjs', 'cjs')
                        or src.role(path) != 'source'
                        or BUNDLED.search(path)
                        or src.PRIVATE.search(path)
                        or not src.oid(ident)
                    ):
                        continue
                    blob = objects / ident
                    if blob.is_symlink() or not blob.is_file() or blob.stat().st_size > src.MAX_RAW:
                        continue
                    targets[name].setdefault(ident, path)
                    paths[ident] = blob
    return targets, paths


def checks(paths, command):
    results, batch = {}, {}
    length = 0

    def flush():
        if batch:
            data = probe(command, list(batch.values()))
            for key, note in zip(batch, data):
                results[key].update(note)
            batch.clear()

    for ident, obj in paths.items():
        body = obj.read_bytes()
        if src.git_hash(body, ident) != ident:
            raise ValueError('Unverified cached source object')
        results[ident] = dict(bytes=len(body), sha256=hashlib.sha256(body).hexdigest(), parsed=0, tried=0)
        if b'\0' in body or body.startswith(b'version https://git-lfs.github.com/'):
            continue
        try:
            source = body.decode('utf-8-sig')
        except UnicodeError:
            continue
        if length + len(body) > 512 * 1024:
            flush()
            length = 0
        batch[ident] = source
        length += len(body)
    flush()
    return results


def receipt(name, targets, results):
    def rank(ident):
        row = results[ident]
        return ('result' in row, bool(row['tried']), row['parsed'], row['bytes'])

    ident = max(targets, key=rank)
    data = results[ident]
    parsed = sum(results[obj]['parsed'] for obj in targets)
    tried = sum(results[obj]['tried'] for obj in targets)
    out = dict(
        name=name,
        language='JavaScript',
        path=targets[ident],
        oid=ident,
        sha256=data['sha256'],
        bytes=data['bytes'],
        parsed=parsed,
        tried=tried,
    )
    if tried:
        args = ', '.join(map(str, data['args']))
        fn = data['fn']
        if not re.fullmatch(r'[a-zA-Z_][a-zA-Z_0-9]{0,63}', fn):
            raise ValueError('Unexpected function name')
        out.update(fn=fn, line=data['line'])
        if 'result' in data:
            detail = f"Isolated {fn}({args}) returned {json.dumps(data['result'])} on synthetic inputs."
            status = 'executed'
        else:
            detail = f'Isolated {fn}({args}) did not return a finite scalar on synthetic inputs.'
            status = 'attempted'
        detail += ' Only the function was tested. Application and model performance remain unverified.'
    elif parsed:
        status = 'syntax-only'
        detail = 'JavaScript syntax checked. No eligible standalone numeric function was run.'
    else:
        status = 'not-run'
        detail = 'No cached JavaScript object passed the isolated syntax and resource checks.'
    return dict(out, status=status, detail=detail)


def run(plans, objects, output):
    targets, paths = manifest(plans, objects)
    command = worker()
    results = checks(paths, command)
    tally = Counter()
    with tempfile.NamedTemporaryFile('w', dir=output.parent, delete=False) as tmp:
        for name in sorted(targets):
            row = receipt(name, targets[name], results)
            tally[row['status']] += 1
            tmp.write(json.dumps(row, separators=(',', ':')) + '\n')
    os.replace(tmp.name, output)
    print('Verified JavaScript objects', len(paths), 'projects', len(targets), dict(tally))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--objects', required=True, type=Path)
    cli.add_argument('--output', required=True, type=Path)
    cli.add_argument('plans', nargs='+', type=Path)
    args = cli.parse_args()
    run(args.plans, args.objects, args.output)
