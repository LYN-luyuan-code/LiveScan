"""Expose only the APK whose checksum was emitted by the verified Android build."""

import hashlib
import shutil
from pathlib import Path

root = Path(__file__).resolve().parents[1]
apk = root / "builds/android/LiveScan.apk"
sha = apk.with_suffix(".apk.sha256").read_text().split()[0].lower()
if hashlib.sha256(apk.read_bytes()).hexdigest() != sha:
    raise ValueError("Checksum mismatch")
dest = root / "builds/LiveScan.apk"
tmp = dest.with_suffix(".partial")
shutil.copyfile(apk, tmp)
tmp.replace(dest)
dest.with_suffix(".apk.sha256").write_text(f"{sha}  LiveScan.apk\n")
print(dest, sha)
