"""Build the optional CPU kernels. Use the same Python environment as the server."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
out = root / "builds"
out.mkdir(exist_ok=True)
zigtool = out / "zigtool/ziglang/zig.exe"
if zigtool.is_file():
    zig = [zigtool]
elif importlib.util.find_spec("ziglang") is not None:
    zig = [sys.executable, "-m", "ziglang"]
else:
    raise SystemExit("Install ziglang==0.13.0 in this environment")
sources = sys.argv[1:] or ["project", "voxel"]
name = os.environ.get(
    "RGSCAN_BUILD_NAME", "rgs_native" if len(sources) > 1 else sources[0]
)
if not name.isidentifier():
    raise ValueError("invalid output name")
cmd = [
    *zig,
    "cc",
    "-target",
    "x86_64-windows-gnu",
    "-march=x86_64_v2",
    "-O3",
    "-ffp-contract=off",
    "-shared",
    "-s",
    *[root / "backend" / (n + ".c") for n in sources],
    "-o",
    out / (name + ".dll"),
]
subprocess.run(cmd, cwd=out, check=True)
print("Built", name + ".dll")
