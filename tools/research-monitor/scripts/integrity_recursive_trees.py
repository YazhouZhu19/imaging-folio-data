"""Inspect pinned Git trees without fetching blob bodies or executing a repository.

The scanner recomputes each Git tree ID from entry modes, byte names and child
object IDs. Missing, partial, malformed or unverifiable lists remain incomplete.
"""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import math
import http.client
import re
import urllib.error
import urllib.request
import zlib

if __package__:
    from .integrity_repository_checks import oid, repository
else:
    from integrity_repository_checks import oid, repository

MAX_RESPONSE = 14 * 1024 * 1024
MODES = {0o100644: 'blob', 0o100755: 'blob', 0o120000: 'blob', 0o40000: 'tree', 0o160000: 'commit'}


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def valid_entry_name(value):
    return isinstance(value, str) and value not in ('', '.', '..') and not re.search(r'[/\0]', value)


def validate_tree(tree_id, entries):
    if not oid(tree_id) or not isinstance(entries, list):
        raise ValueError('Unverified tree')
    stream = bytearray()
    names = set()
    for e in entries:
        if not isinstance(e, dict):
            raise ValueError('Invalid entry')
        mode, key, name = e.get('mode'), e.get('oid'), e.get('name')
        if (
            not valid_entry_name(name)
            or name in names
            or not oid(key)
            or len(key) != len(tree_id)
            or type(mode) is not int
            or mode not in MODES
            or MODES[mode] != e.get('type')
        ):
            raise ValueError('Invalid Git entry')
        names.add(name)
        stream.extend(('%o %s\0' % (mode, name)).encode('utf-8') + bytes.fromhex(key))
    compute = hashlib.sha256 if len(tree_id) == 64 else hashlib.sha1
    if compute(b'tree %d\0' % len(stream) + stream).hexdigest() != tree_id:
        raise ValueError('Incomplete tree or changed Git tree hash')


SOURCE = set(
    """py pyi pyx pxd pxi ipynb r rmd rnw qmd jl m mlx matlab mex mexa64 mm mexw64 cpp c h cu cuh cxx
cc hh hpp hxx c++ inl ipp cs vb vba bas vbs cls frm fs fsx java kt kts scala sc groovy gradle go rs nim rb
js ts jsx tsx mjs cjs vue svelte php html htm xhtml css scss sass less sql pl sqlx pm lua tcl sh bash csh
zsh fish ps1 psm1 bat cmd awk swift dart clj cljs cljc edn wl nb wls tex sty lisp el cl erl ex exs hs lhs
pro idl tpp f for f90 f95 f03 f08 asm s v sv vhd vhdl zig pas d hlsl glsl frag vert shader gd godot
smk wdl cwl nf cmake make mk proto thrift g4 ml mli coffee cr nuspec sol jade pug jinja jinja2 j2""".split()
)
CODE_NAMES = {
    'dockerfile',
    'makefile',
    'gnumakefile',
    'cmakelists.txt',
    'snakefile',
    'rakefile',
    'gemfile',
    'vagrantfile',
    'justfile',
    'procfile',
    'jenkinsfile',
    'build',
    'workspace',
    'meson.build',
    'configure',
}
CONFIG = set(
    """json yaml yml toml xml ini cfg conf config env lock properties jsonnet jsonc props sln csproj
vcxproj pbxproj go.mod gradle hcl terraform tf plist txt.in targets inc data.in in build pom resx tsv.in
classpath project bat.in editorconfig gitattributes gitmodules gitignore dockerignore prettierrc""".split()
)
TEXT = set(
    'md markdown rst txt adoc asciidoc org log text bib rtf docx doc pdf odt ppt pptx texi csv tsv'.split()
)
MEDIA = set(
    """png jpg jpeg jpe gif webp tif tiff svg svgz bmp ico eps heif heic raw ppm pgm pnm pbm exr apng
avif dcm dicom ima nifti nii mri nrrd mhd mha hdr img npz npy mat csv.gz parquet wav mp3 ogg flac wma aac
mp4 avi mov mpg mpeg flv mkv wmv m4a webm m4v otf ttf woff woff2 eot icns""".split()
)
PACKAGE = set(
    """gz tar zip rar tgz bz bz2 tbz tbz2 zst xz txz 7z 001 whl egg apk aar jar war nupkg gem
deb rpm dmg pkg msi cab sit lz lz4 rdata rda""".split()
)
BINARY = set(
    """dll exe so lib a o obj dylib pdb pyd pyc pyo class bin app wasm sqlite sqlite3 db dat sav
pb pt pth pt2 pkl pickle h5 hdf hdf5 ckpt joblib safetensors torch onnx model weights keras tflite mlmodel
tfrecord tarball ds_store ptau engine params index lmdb bzblob npz64 las ply stl xls xlsx xlsm""".split()
)


VENDOR = set(
    """vendor vendors node_modules venv .venv env .env site-packages dist-packages third_party
third-party thirdparty external packages .git .cache __pycache__ .pytest_cache .mypy_cache .ruff_cache
.cache .ipynb_checkpoints .tox .gradle .conda .pnpm-store .yarn bower_components dist build generated
target cmakefiles .next .nuxt .parcel-cache .vscode .idea wheelhouse .eggs pods .pytest-cache""".split()
)


def vendor_path(path):
    parts = path.lower().split('/')
    return any(
        p in VENDOR
        or p.startswith(('cmake-build-', 'venv-', '.venv-', '.cache-'))
        or p.endswith(('.egg-info', '.dist-info', '.framework'))
        for p in parts[:-1]
    ) or parts[-1].endswith(('.min.js', '.min.css'))


def category(path):
    base = path.rsplit('/', 1)[-1].lower()
    ext = base.rsplit('.', 1)[-1] if '.' in base else ''
    if base.endswith(('.nii.gz', '.nrrd.gz', '.mha.gz', '.img.gz', '.csv.gz', '.tsv.gz')):
        return 'media'
    if ext in SOURCE or base in CODE_NAMES or base.startswith(('dockerfile.', 'makefile.')):
        return 'source'
    if ext in CONFIG or base in ('.lfsconfig', '.gitmodules', '.gitattributes'):
        return 'config'
    if ext in PACKAGE:
        return 'packages'
    if ext in BINARY:
        return 'binaries'
    if ext in MEDIA:
        return 'media'
    if ext in TEXT or base.startswith(
        (
            'readme',
            'license',
            'changelog',
            'authors',
            'citation',
            'contributing',
            'notice',
            'copying',
            'code_of_conduct',
            'security.md',
        )
    ):
        return 'documents'
    return 'unknown'


def inventory(row, cache, max_files=2048, max_entries=120000, max_depth=72):
    """Summarize a pinned tree from validated objects. Return evidence plus the unresolved frontier."""
    result = {k: row.get(k) for k in ('name', 'canonical', 'head', 'tree', 'sig')}
    counts = dict.fromkeys(
        (
            'blobs',
            'trees',
            'submodules',
            'symlinks',
            'packages',
            'binaries',
            'media',
            'unknown',
            'lfsCandidates',
            'source',
            'config',
            'documents',
            'vendorSource',
        ),
        0,
    )
    files = []
    archives = []
    missing = set()
    limited = set()
    stack = [('', row['tree'], 0)]
    inspected = 0
    path_chars = 0
    while stack:
        prefix, key, depth = stack.pop()
        if depth > max_depth or len(prefix) > 4096:
            limited.add('depth-limit')
            continue
        entries = cache.get(key)
        if entries is None:
            missing.add(key)
            continue
        counts['trees'] += 1
        for e in entries:
            # A tree may be referenced by many paths. Bound queued edges as
            # well as loaded objects to avoid exponential expansion of a DAG.
            inspected += 1
            path_chars += len(prefix) + len(e['name'])
            if inspected > max_entries or path_chars > 64 * 1024 * 1024:
                limited.add('entry-limit')
                stack.clear()
                break
            path = prefix + e['name']
            if len(path) > 4096:
                limited.add('path-limit')
                continue
            if e['type'] == 'tree':
                stack.append((path + '/', e['oid'], depth + 1))
                continue
            if e['type'] == 'commit':
                counts['submodules'] += 1
                continue
            counts['blobs'] += 1
            if e['mode'] == 0o120000:
                counts['symlinks'] += 1
                continue
            size = e.get('size')
            if type(size) != int or size < 0:
                size = -1
            group = category(path)
            counts[group] += 1
            if e['name'].lower() in ('.gitattributes', '.lfsconfig') or (
                110 <= size <= 180 and group in ('binaries', 'packages', 'media', 'unknown')
            ):
                counts['lfsCandidates'] += 1
            if group == 'packages' and size <= 33554432:
                archives.append([path, e['oid'], size])
                if len(archives) > 48:
                    archives = sorted(archives, key=lambda x: (x[2], x[0]))[:24]
            if group in ('media', 'packages', 'binaries'):
                continue
            score = (
                0
                if group == 'source'
                else 1 if e['name'].lower().startswith('readme') else 2 if group == 'config' else 3
            )
            if vendor_path(path):
                counts['vendorSource'] += int(group == 'source')
                score += 4
            files.append((score, len(path), path, e['oid'], size))
            if len(files) > max_files * 3:
                files.sort()
                del files[max_files:]
    files.sort()
    keep = files[:max_files]
    dropped = counts['source'] + counts['config'] + counts['documents'] + counts['unknown'] - len(keep)
    if dropped:
        limited.add('file-limit')
    reason = sorted(limited | ({'missing-tree'} if missing else set()))
    result.update(
        counts,
        stamp=stamp(),
        complete=not reason,
        treeComplete=not missing and not (limited - {'file-limit'}),
        missing=len(missing),
        reason=','.join(reason),
        omitted=counts['blobs'] - len(keep),
        dropped=dropped,
        archives=sorted(archives, key=lambda x: (x[2], x[0]))[:24],
        files=[[v[2], v[3]] for v in keep],
        sizes=[v[4] for v in keep],
    )
    return result, missing


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def packet(s):
    b = (s + '\n').encode()
    return b'%04x' % (4 + len(b)) + b


def retry_seconds(value, now):
    """Retry-After may be either a delay in seconds or an absolute HTTP date."""
    if re.fullmatch('[0-9]{1,9}', value):
        return max(1, int(value))
    try:
        return max(1, math.ceil((parsedate_to_datetime(value) - now).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return 240


def fetch_filtered(row, timeout=19):
    """Read-only Git protocol v2 shallow fetch of a public commit and its trees, excluding blob data."""
    slug, head = row['canonical'], row['head']
    if not isinstance(slug, str) or not slug or repository(slug) != slug or not oid(head):
        raise ValueError('Invalid repository or commit ID')
    body = (
        packet('command=fetch')
        + packet('agent=imaging-folio-tree-audit/1.0')
        + (packet('object-format=sha256') if len(head) == 64 else b'')
        + b'0001'
        + packet('no-progress')
        + packet('ofs-delta')
        + packet('deepen 1')
        + packet('filter blob:none')
        + packet('want ' + head)
        + packet('done')
        + b'0000'
    )
    req = urllib.request.Request(
        'https://github.com/' + slug + '.git/git-upload-pack',
        data=body,
        headers={
            'User-Agent': 'imaging-folio-tree-audit/1.0',
            'Git-Protocol': 'version=2',
            'Accept': 'application/x-git-upload-pack-result',
            'Content-Type': 'application/x-git-upload-pack-request',
        },
    )
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as reply:
            if (
                reply.status != 200
                or reply.getheader('Content-Type') != 'application/x-git-upload-pack-result'
            ):
                return b'', 'bad-reply'
            data = reply.read(MAX_RESPONSE + 1)
            if len(data) > MAX_RESPONSE:
                return b'', 'oversize'
            return data, 'ok'
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429) or exc.headers.get('Retry-After'):
            retry = retry_seconds(exc.headers.get('Retry-After', '240'), datetime.now(timezone.utc))
            return b'', 'pause-' + str(retry)
        return b'', 'http-' + str(exc.code)
    except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException):
        return b'', 'transport'


MAX_PACK_OBJECTS = 60000
MAX_TREE_BYTES = 16 * 1024 * 1024
MAX_EXPANDED_BYTES = 48 * 1024 * 1024


def unpack_packets(data):
    """Strip Git protocol v2 section and sideband frames. Reject error channels and cutoffs."""
    pos = 0
    incoming = False
    result = bytearray()
    while pos + 4 <= len(data):
        if not re.fullmatch(b'[0-9a-fA-F]{4}', data[pos : pos + 4]):
            break
        size = int(data[pos : pos + 4], 16)
        pos += 4
        if size == 0 and incoming and pos == len(data):
            return bytes(result)
        if size in (0, 1) and not incoming:
            continue
        if size < 5 or pos + size - 4 > len(data):
            break
        block = data[pos : pos + size - 4]
        pos += size - 4
        if not incoming:
            if block == b'packfile\n':
                incoming = True
            elif block.startswith(b'ERR '):
                break
        elif block[0] == 1:
            result.extend(block[1:])
        elif block[0] != 2:
            break
    raise ValueError('Missing packfile or truncated transfer')


def delta_number(data, index):
    value = 0
    for shift in range(0, 35, 7):
        b = data[index]
        index += 1
        value |= (b & 127) << shift
        if b < 128:
            return value, index
    raise ValueError('Invalid Git delta length')


def apply_delta(base, change):
    """Resolve Git pack deltas only against known in-pack objects, with size bounds."""
    old_size, pos = delta_number(change, 0)
    size, pos = delta_number(change, pos)
    if old_size != len(base) or size > MAX_TREE_BYTES:
        raise ValueError('Unexpected Git delta size')
    out = bytearray()
    while pos < len(change):
        op = change[pos]
        pos += 1
        if op & 128:
            offset = length = 0
            for bit in range(7):
                if op & (1 << bit):
                    if bit < 4:
                        offset |= change[pos] << (bit * 8)
                    else:
                        length |= change[pos] << ((bit - 4) * 8)
                    pos += 1
            length = length or 65536
            if offset + length > len(base):
                raise ValueError('Git delta outside base')
            out.extend(base[offset : offset + length])
        elif op and pos + op <= len(change):
            out.extend(change[pos : pos + op])
            pos += op
        else:
            raise ValueError('Invalid Git delta')
        if len(out) > size:
            raise ValueError('Oversized Git delta')
    if len(out) != size:
        raise ValueError('Short Git delta')
    return bytes(out)


def pack_objects(data, oid_size=20):
    """Read a bounded Git v2 pack containing commits and trees. No checkout or network access."""
    compute = hashlib.sha256 if oid_size == 32 else hashlib.sha1
    if (
        len(data) < 12 + oid_size
        or data[:8] != b'PACK\0\0\0\2'
        or compute(data[:-oid_size]).digest() != data[-oid_size:]
    ):
        raise ValueError('Missing or corrupt Git pack')
    total = int.from_bytes(data[8:12], 'big')
    if total > MAX_PACK_OBJECTS:
        raise ValueError('Too many tree objects')
    bases = {}
    pos = 12
    expanded = 0
    for _ in range(total):
        start = pos
        code = data[pos]
        pos += 1
        kind = (code >> 4) & 7
        size = code & 15
        if code & 128:
            extra, pos = delta_number(data, pos)
            size += extra << 4
        if size > MAX_TREE_BYTES or kind not in (1, 2, 6):
            raise ValueError('Expected a bounded, tree-only pack')
        if kind == 6:
            v = data[pos]
            pos += 1
            distance = v & 127
            while v & 128 and distance <= start:
                v = data[pos]
                pos += 1
                distance = ((distance + 1) << 7) + (v & 127)
            base = bases.get(start - distance)
            if not base:
                raise ValueError('Missing Git delta base')
        # Feed short chunks, avoiding a copy of all trailing objects per decompression.
        inflater = zlib.decompressobj()
        payload = bytearray()
        while not inflater.eof and pos < len(data) - oid_size:
            chunk = data[pos : min(pos + 8192, len(data) - oid_size)]
            pos += len(chunk)
            payload.extend(inflater.decompress(chunk, size - len(payload) + 1))
            if len(payload) > size:
                raise ValueError('Git object too large')
        pos -= len(inflater.unused_data)
        if not inflater.eof or len(payload) != size:
            raise ValueError('Unverified Git object length')
        data_bytes = bytes(payload)
        if kind == 6:
            kind, original = base
            data_bytes = apply_delta(original, data_bytes)
        expanded += len(data_bytes)
        if expanded > MAX_EXPANDED_BYTES:
            raise ValueError('Git pack exceeds expansion limit')
        bases[start] = (kind, data_bytes)
        label = b'tree' if kind == 2 else b'commit'
        key = compute(label + b' %d\0' % len(data_bytes) + data_bytes).hexdigest()
        yield kind, key, data_bytes
    if pos != len(data) - oid_size:
        raise ValueError('Unparsed Git data')


def unpack_trees(wire, row):
    """Bind raw Git trees to the exact expected commit, then traverse only reachable tree IDs."""
    verified = False
    cache = {}
    count = 0
    oid_size = len(row['head']) // 2
    for kind, key, value in pack_objects(unpack_packets(wire), oid_size):
        if kind == 1:
            if key == row['head'] and value.startswith(('tree ' + row['tree'] + '\n').encode()):
                verified = True
            continue
        pos = 0
        entries = []
        while pos < len(value):
            boundary = value.index(b'\0', pos)
            mode, name = value[pos:boundary].split(b' ', 1)
            mode = int(mode, 8)
            entries.append(
                {
                    'name': name.decode('utf-8'),
                    'type': MODES.get(mode),
                    'mode': mode,
                    'oid': value[boundary + 1 : boundary + 1 + oid_size].hex(),
                }
            )
            pos = boundary + 1 + oid_size
            count += 1
            if count > 260000:
                raise ValueError('Tree entry safety limit')
        validate_tree(key, entries)
        cache[key] = entries
    if not verified or row['tree'] not in cache:
        raise ValueError('Unconfirmed commit or root tree')
    return cache


def inspect_tree(row):
    """Inspect one current public project observation. Return evidence, never an exclusion decision.

    The input is an existing verified public observation with lower-case name and
    canonical slugs, signature, commit head and root tree IDs. Negative sizes mean
    unavailable. A missing object, hash mismatch, fetch error or processing cap
    precludes a complete result. Stop further requests if retryAfter is present.
    """
    if not isinstance(row, dict):
        raise ValueError('Expected a verified public project observation')
    valid_slugs = all(
        isinstance(row.get(k), str) and row[k] and repository(row[k]) == row[k] for k in ('name', 'canonical')
    )
    valid_ids = all(oid(row.get(k)) for k in ('head', 'tree'))
    if not valid_slugs or not valid_ids or len(row['head']) != len(row['tree']):
        raise ValueError('Invalid repository, commit or root tree')
    wire, reason = fetch_filtered(row)
    cache = {}
    if reason == 'ok':
        try:
            cache = unpack_trees(wire, row)
        except (IndexError, ValueError, zlib.error):
            reason = 'unverified-pack'
    evidence, _ = inventory(row, cache)
    evidence['method'] = 'git-v2'
    if reason != 'ok':
        evidence['reason'] = reason
        if reason.startswith('pause-'):
            evidence['retryAfter'] = int(reason.split('-')[-1])
    return evidence
