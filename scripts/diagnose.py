"""Read-only field diagnostic. Only aggregated metrics are retained."""

import json
import subprocess
import time
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parents[1]
out = root / "builds"
out.mkdir(exist_ok=True)
target = out / ("metrics-" + time.strftime("%Y%m%d-%H%M%S") + ".jsonl")
key = (root / ".scan-key").read_text().strip()
req = urllib.request.Request(
    "http://127.0.0.1:8765/api/status", headers={"X-Scan-Key": key}
)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
adb = out / "android/toolchain/sdk/platform-tools/adb.exe"
if adb.exists():
    subprocess.run([adb, "devices", "-l"], check=False)
print("Collecting 60 status snapshots. Ctrl+C to stop.", target)
with target.open("w", encoding="utf8") as sink:
    for _ in range(60):
        start = time.perf_counter()
        with opener.open(req, timeout=3) as resp:
            entry = json.load(resp)
        entry["local_time"] = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            metrics = subprocess.check_output(
                [
                    "nvidia-smi",
                    "--query-gpu=memory.used,utilization.gpu",
                    "--format=csv,noheader,nounits",
                ],
                text=True,
                timeout=3,
            ).splitlines()[0]
            memory, usage = metrics.split(",")
            entry["total_gpu_mib"] = int(memory)
            entry["total_gpu_pct"] = int(usage)
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        print(
            entry["source"],
            entry["state"],
            entry["mode"],
            entry["frames"],
            "frames",
            entry["fps"],
            "fps",
            entry["points"],
            "Gaussians",
            entry["process_ms"],
            "ms",
            "GPU",
            entry.get("total_gpu_pct", "?"),
            "%",
            "merged",
            entry.get("merged", 0),
            "removed",
            entry.get("removed", 0),
        )
        print(json.dumps(entry), file=sink, flush=True)
        time.sleep(max(0, 1 - time.perf_counter() + start))
