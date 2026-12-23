"""Probe standalone numeric functions on synthetic arrays in a deny-default macOS sandbox.

Use probe() only. The child reads verified sources on stdin. No repository is imported,
installed, or given user input, credentials, writable storage, or network access.
"""

import math
import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess

SAFE_MATH = set(
    "sqrt pi cos sin atan2 atan tan acos asin floor ceil round exp log log10 degrees radians fabs isfinite hypot".split()
)
SAFE_ARRAY = set(
    (
        "sum nansum square clip sqrt dot matmul exp multiply divide subtract add transpose stack "
        "sin cos arctan2 arccos arctan deg2rad pi logical_and logical_or logical_not logical_xor "
        "isnan isfinite abs absolute minimum maximum min max argmax argmin nanmin nanmax "
        "mean median average prod var std nanmean nanstd where count_nonzero unique nonzero "
        "asarray array squeeze ravel flip fliplr flipud concatenate expand_dims percentile "
        "float32 float64 int32 int64 uint8 bool_ log log2 log10 round floor ceil"
    ).split()
)
METHODS = set(
    "sum mean min max argmax argmin var std squeeze ravel copy flatten transpose clip round astype dot".split()
)
BUILTINS = "sum min max float int abs len bool round tuple list zip all any".split()
NODES = (
    ast.Module,
    ast.FunctionDef,
    ast.arguments,
    ast.arg,
    ast.Return,
    ast.Assign,
    ast.AugAssign,
    ast.Expr,
    ast.If,
    ast.IfExp,
    ast.Compare,
    ast.BinOp,
    ast.BoolOp,
    ast.UnaryOp,
    ast.Name,
    ast.Constant,
    ast.Attribute,
    ast.Subscript,
    ast.Slice,
    ast.Tuple,
    ast.List,
    ast.Dict,
    ast.Call,
    ast.keyword,
    ast.Load,
    ast.Store,
    ast.cmpop,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Pow,
    ast.FloorDiv,
    ast.Mod,
    ast.MatMult,
    ast.USub,
    ast.UAdd,
    ast.Not,
    ast.And,
    ast.Or,
    ast.Invert,
    ast.BitAnd,
    ast.BitOr,
    ast.BitXor,
)
EXCLUDE = re.compile(
    r"(?i)crypt|malware|exploit|passwd|password|secret|attack|payload|rsa\b|keygen|"
    r"ssh|hashlib|genome|plasmid|crispr|vir(us|al)|toxin|protein|bacter|pathogen|"
    r"dicomhawk|three.js|site-packages|venv/|third[_-]?party|nucleot|antigen|vaccine|microbe|synthesi[sz]|/vendor/|/node_modules/"
)
PREFER = re.compile(
    "dice|iou|mae|mse|jaccard|sensitivity|specificity|similarity|precision|recall|norm|dist|overlap|image|mask|score|metric|loss|scale|accuracy|angle|area",
    re.I,
)


def eligible(fn):
    a = fn.args
    if (
        fn.decorator_list
        or a.vararg
        or a.kwarg
        or a.kwonlyargs
        or fn.name.startswith("_")
        or not 1 <= len(a.args + a.posonlyargs) <= 6
        or EXCLUDE.search(fn.name)
    ):
        return False
    if any(not isinstance(d, ast.Constant) for d in a.defaults):
        return False
    for i, n in enumerate(ast.walk(fn)):
        if i > 260 or not isinstance(n, NODES):
            return False
        if isinstance(n, ast.Name) and (n.id.startswith("_") or EXCLUDE.search(n.id)):
            return False
        if isinstance(n, ast.Attribute):
            owner = getattr(n.value, "id", "")
            if owner in ("np", "numpy") and n.attr in (
                "linalg",
                "ndarray",
                "array_equal",
                "isclose",
                "allclose",
                "maximum",
                "minimum",
                "abs",
                "power",
                "sign",
                "rint",
                "nan_to_num",
                "zeros_like",
                "ones_like",
                "ptp",
                "diag",
                "trace",
                "cross",
                "log1p",
                "expm1",
                "double",
                "float16",
                "int16",
                "bool",
                "sinh",
                "tanh",
                "arctan",
                "product",
                "all",
                "any",
                "diff",
            ):
                continue
            if (
                isinstance(n.value, ast.Attribute)
                and n.value.attr == "linalg"
                and n.attr in ("norm", "inv", "det")
            ):
                continue
            allowed = (
                SAFE_ARRAY
                if owner in ("np", "numpy")
                else SAFE_MATH if owner == "math" else METHODS | {"size", "shape", "ndim", "T", "dtype"}
            )
            if n.attr not in allowed:
                return False
        if isinstance(n, ast.Call) and not (
            isinstance(n.func, ast.Attribute) or isinstance(n.func, ast.Name) and n.func.id in BUILTINS
        ):
            return False
        if isinstance(n, ast.Constant):
            if type(n.value) in (int, float) and abs(n.value) > 1e6:
                return False
            if (
                isinstance(n.value, (bytes, str))
                and n is not getattr(fn.body[0], "value", None)
                and not (isinstance(n.value, str) and re.fullmatch("[A-Za-z0-9_ -]{1,28}", n.value))
            ):
                return False
        if (
            isinstance(n, ast.BinOp)
            and isinstance(n.op, ast.Pow)
            and not (
                isinstance(n.right, ast.Constant)
                and type(n.right.value) in (int, float)
                and abs(n.right.value) <= 5
            )
        ):
            return False
    return True


def functions(path, src):
    if src.startswith("<![CDATA[") and src.strip().endswith("]]>"):
        src = src.strip()[9:-3]
    if path.lower().endswith("ipynb") or (src.lstrip().startswith("{") and '"cells"' in src):
        cells = json.loads(src)["cells"]
        chunks = [(i, "".join(c["source"])) for i, c in enumerate(cells, 1) if c.get("cell_type") == "code"]
    else:
        chunks = [(0, src)]
    valid, candidates = False, []
    for cell, text in chunks:
        try:
            tree = ast.parse(text)
            compile(tree, "<source>", "exec", dont_inherit=True)
        except (SyntaxError, ValueError, TypeError, OverflowError, RecursionError):
            continue
        if not tree.body:
            continue
        valid = True
        for fn in tree.body:
            if isinstance(fn, ast.FunctionDef) and eligible(fn):
                candidates.append((cell, fn))
    return valid, candidates


def samples(np, fn):
    size = max(1, len(fn.args.args + fn.args.posonlyargs) - len(fn.args.defaults))
    for shape in [(4, 4), (8,), (2, 2, 2), None]:
        for same in (True, False):
            if shape:
                x = (np.arange(math.prod(shape)) % 2).astype(float).reshape(shape)
                y = x.copy() if same else 1.0 - x
                label = "x".join(map(str, shape)) + (" alternating" if same else " complementary")
            else:
                x, y = 2.0, 2.0 if same else 3.0
                label = "scalar 2" if same else "scalars 2/3"
            yield label, ([x if same else y] if size == 1 else [x, y, 2, 1, 1, 1][:size])


def invoke(np, fn):
    import builtins, __future__

    g = {"__builtins__": {k: getattr(builtins, k) for k in BUILTINS}, "math": math, "np": np, "numpy": np}
    unit = ast.Module([fn], [])
    exec(
        compile(unit, "<function>", "exec", flags=__future__.annotations.compiler_flag, dont_inherit=True),
        g,
    )
    results = []
    for label, args in samples(np, fn):
        try:
            answer = g[fn.name](*args)
            arr = np.asarray(list(answer.values()) if isinstance(answer, dict) else answer)
            if arr.dtype.kind not in "biuf" or not 0 < arr.size <= 65536 or not np.isfinite(arr).all():
                continue
            mean = float(arr.mean())
            if not math.isfinite(mean):
                continue
            results.append(label + " → " + ("mean " if arr.size > 1 else "") + format(mean, ".6g"))
            if len(results) == 2:
                break
        except Exception:
            continue
    return results


def worker():
    import sys, resource, warnings, signal

    resource.setrlimit(resource.RLIMIT_CPU, (4, 5))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    signal.alarm(7)
    warnings.simplefilter("ignore")
    import numpy as np

    parsed, tried, choices, result = 0, 0, [], {}
    for m, source in json.load(sys.stdin):
        try:
            ok, funcs = functions(m["path"], source)
        except Exception:
            continue
        if ok:
            parsed += 1
            if not result:
                result = dict(
                    m,
                    status="syntax-only",
                    detail="Python source or notebook cell compiled. No eligible isolated numeric call.",
                )
        for cell, fn in funcs:
            choices.append((m, cell, fn))
    for m, cell, fn in sorted(choices, key=lambda e: (not PREFER.search(e[-1].name), len(e[-1].args.args))):
        tried += 1
        here = ("cell " + str(cell) + ", " if cell else "") + "line " + str(fn.lineno)
        result = dict(
            m,
            status="attempted",
            fn=fn.name,
            line=fn.lineno,
            cell=cell,
            detail=f"{fn.name[:80]} ({here}) and eligible Python calls yielded no finite numeric response on synthetic inputs.",
        )
        values = invoke(np, fn)
        if values:
            result.update(
                status="executed",
                detail=f"Isolated Python {fn.name[:80]} ({here}), synthetic inputs: "
                + ", ".join(values)
                + ".",
            )
            break
    print(json.dumps(dict(result, language="Python", parsed=parsed, tried=tried)))


def probe(name, paths, cache, lfs=None):
    payload = []
    for path, oid in sorted(set(paths)):
        if (
            not path.lower().endswith((".py", ".ipynb"))
            or EXCLUDE.search(name + "/" + path)
            or not re.fullmatch("[0-9a-f]{40}", oid)
        ):
            continue
        f = cache / oid
        if not f.is_file() or f.stat().st_size > 4_000_000:
            continue
        b = f.read_bytes()
        if hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest() != oid:
            raise ValueError("File hash mismatch")
        meta = dict(path=path, oid=oid, sha256=hashlib.sha256(b).hexdigest(), bytes=len(b))
        pointer = re.fullmatch(
            rb"version https://git-lfs.github.com/spec/v1\noid sha256:([0-9a-f]{64})\nsize (\d+)\s*", b
        )
        if pointer:
            checksum = pointer[1].decode("ascii")
            if not lfs or not (lfs / checksum).is_file() or (lfs / checksum).stat().st_size > 4_000_000:
                continue
            b = (lfs / checksum).read_bytes()
            if len(b) != int(pointer[2]) or hashlib.sha256(b).hexdigest() != checksum:
                raise ValueError("Unverified LFS payload")
            meta.update(lfsSha256=checksum)
        try:
            text = b.decode("utf-8-sig")
        except UnicodeError:
            continue
        payload.append((meta, text))
    if not payload:
        return shell_syntax(paths, cache)
    worker_path = Path(__file__)
    cmd = [
        "/usr/bin/sandbox-exec",
        "-f",
        str(worker_path.with_suffix(".sb").resolve()),
        "/opt/anaconda3/bin/python3.12",
        "-I",
        "-B",
        "-c",
        worker_path.read_text(),
    ]
    try:
        run = subprocess.run(
            cmd,
            cwd="/private/tmp",
            input=json.dumps(payload).encode(),
            capture_output=True,
            timeout=9,
            env={
                "PATH": "/usr/bin",
                "HOME": "/nonexistent",
                "OPENBLAS_NUM_THREADS": "1",
                "OMP_NUM_THREADS": "1",
            },
        )
        if run.returncode == 0:
            result = json.loads(run.stdout)
            return result if result.get("status") else shell_syntax(paths, cache)
        return dict(
            language="Python",
            status="not-run",
            detail="Isolated Python worker stopped before validation.",
            exit=run.returncode,
        )
    except subprocess.TimeoutExpired:
        return dict(
            language="Python", status="not-run", detail="Isolated Python worker exceeded its time budget."
        )


def shell_syntax(paths, cache):
    """Parse shell scripts with expansion and execution disabled, inside an additional sandbox."""
    sb = Path(__file__).with_suffix(".sb").read_text().replace("/opt/anaconda3/bin/python3.12", "/bin/bash")
    for path, oid in sorted(set(paths)):
        if (
            not path.lower().endswith((".sh", ".bash"))
            or not re.fullmatch("[0-9a-f]{40}", oid)
            or EXCLUDE.search(path)
        ):
            continue
        f = cache / oid
        if not f.is_file() or f.stat().st_size > 1_000_000:
            continue
        b = f.read_bytes()
        if not b.strip() or b"\x00" in b or hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest() != oid:
            continue
        try:
            c = subprocess.run(
                ["/usr/bin/sandbox-exec", "-p", sb, "/bin/bash", "--noprofile", "--norc", "-n"],
                cwd="/private/tmp",
                input=b,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                env={"HOME": "/nonexistent", "PATH": "/usr/bin"},
            )
        except subprocess.TimeoutExpired:
            continue
        if c.returncode == 0:
            return dict(
                path=path,
                oid=oid,
                sha256=hashlib.sha256(b).hexdigest(),
                bytes=len(b),
                language="Bash",
                parsed=1,
                tried=0,
                status="syntax-only",
                detail="Shell syntax accepted by Bash with execution disabled.",
            )
    return {}


if __name__ == "__main__":
    if "__file__" in globals():
        raise SystemExit("Call probe() from the host.")
    worker()
