"""Replay one reviewed, digest-pinned function from each large training notebook."""

import ast
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

FUNCTION = "018eb3bc9ea793cfb0aaa1fb399aaede61822f7f5a423961468bac75acd28f34"
CHILD = """
import json,sys,resource,builtins,hashlib,numpy as np
resource.setrlimit(resource.RLIMIT_CPU,(3,4))
fn = sys.stdin.buffer.read()
if hashlib.sha256(fn).hexdigest() != sys.argv[1]:
    raise ValueError("Unreviewed function")
scope = {"__builtins__":{"range":range}, "np":np}
exec(compile(fn,"<reviewed scoring function>","exec"),scope)
x = np.array([[0,1],[0,1]])
for y in [x,1-x,np.ones_like(x),np.array([[0,1],[1,1]])]:
    scores=scope["calculate_iou"](x,y,3)
    print(json.dumps([float(scores[i]) for i in range(3)]))
"""


def replay(raw, digest):
    if sha256(raw).hexdigest() != digest:
        raise ValueError("Wrong LFS payload")
    for index, cell in enumerate(json.loads(raw)["cells"], 1):
        src = "".join(cell["source"])
        if cell["cell_type"] != "code" or "def calculate_iou(" not in src:
            continue
        for fn in ast.parse(src).body:
            if not isinstance(fn, ast.FunctionDef) or fn.name != "calculate_iou":
                continue
            code = ast.get_source_segment(src, fn).encode()
            if sha256(code).hexdigest() != FUNCTION:
                raise ValueError("Unreviewed function")
            profile = Path(__file__).with_name("integrity_runtime.sb").resolve(strict=True)
            result = subprocess.run(
                [
                    "/usr/bin/sandbox-exec",
                    "-f",
                    str(profile),
                    "/opt/anaconda3/bin/python3.12",
                    "-I",
                    "-B",
                    "-c",
                    CHILD,
                    FUNCTION,
                ],
                input=code,
                capture_output=True,
                timeout=6,
                cwd="/private/tmp",
                env={
                    "HOME": "/nonexistent",
                    "PATH": "/usr/bin",
                    "OPENBLAS_NUM_THREADS": "1",
                    "OMP_NUM_THREADS": "1",
                },
                check=True,
            )
            observed = list(map(json.loads, result.stdout.splitlines()))
            expected = [[1, 1, 0], [0, 0, 0], [0, 0.5, 0], [0.5, 2 / 3, 0]]
            if observed != expected:
                raise ValueError("Mismatch with counts for the four synthetic mask pairs")
            return dict(cell=index, line=fn.lineno, sha256=FUNCTION, values=observed)
    raise ValueError("Missing metric definition")


if __name__ == "__main__":
    path = Path(sys.argv[1])
    print(json.dumps(replay(path.read_bytes(), path.name)))
