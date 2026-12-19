"""Package the Windows sources with APK. Exclude secrets, captures and all tool caches."""

import argparse
import hashlib
import shutil
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

root = Path(__file__).resolve().parents[1]
out = root / "builds"
parser = argparse.ArgumentParser()
parser.add_argument("--desktop", action="store_true", help="Bundle the built WPF app")
parser.add_argument(
    "--versioned",
    action="store_true",
    help="Package the verified Android build separately without replacing the running QR download",
)
options = parser.parse_args()
desktop = options.desktop
if options.versioned:
    source_apk = out / "android" / "LiveScan.apk"
    digest = hashlib.sha256(source_apk.read_bytes()).hexdigest()
    if source_apk.with_suffix(".apk.sha256").read_text().split()[0].lower() != digest:
        raise ValueError("Android checksum mismatch")
    out = out / "LiveScan-3.7"
    out.mkdir(exist_ok=True)
    shutil.copyfile(source_apk, out / "LiveScan.apk")
    (out / "LiveScan.apk.sha256").write_text(
        f"{digest}  LiveScan.apk\n", encoding="ascii"
    )
name = "LiveScan-Desktop.zip" if desktop else "LiveScan-Windows-Android.zip"
program = (
    "builds/desktop/3.7/LiveScan.exe",
    "builds/desktop/3.7/LiveScan.dll",
    "builds/desktop/3.7/LiveScan.deps.json",
    "builds/desktop/3.7/LiveScan.runtimeconfig.json",
)
with ZipFile(out / name, "w", compression=ZIP_DEFLATED) as archive:
    for item in (
        "README.md",
        "README.en.md",
        "docs/preview.jpg",
        "docs/desktop.png",
        "docs/TESTING.md",
        "CHANGELOG.md",
        "pytest.ini",
        "Start.cmd",
        "Start-Inputs.cmd",
        "Stop.cmd",
        "Enable-CUDA.cmd",
        "Start-AI.cmd",
        "Start-Desktop.cmd",
        *(program if desktop else ()),
        "Diagnose.cmd",
        "builds/LiveScan.apk",
        "builds/LiveScan.apk.sha256",
        "builds/rgs_native.dll",
        "backend",
        "frontend",
        "tests",
        "scripts/build_native.py",
        "scripts/build_desktop.ps1",
        "scripts/desktop_service.py",
        "scripts/desktop_tools.py",
        "scripts/diagnose.py",
        "scripts/publish_apk.py",
        "scripts/package.py",
        "docs/shared/API.md",
        "docs/shared/COORDINATES.md",
        "docs/shared/PROTOCOL.md",
        "android/app/src",
        "android/gradle",
        "android/gradlew.bat",
        "android/gradlew",
        "android/build.gradle",
        "android/app/build.gradle",
        "android/settings.gradle",
        "android/gradle.properties",
        "android/build.ps1",
        "android/README.md",
    ):
        if item in program:
            # Keep the executable and its .NET sidecars together at the ZIP root.
            archive.write(root / item, Path(item).name)
            continue
        if options.versioned and item in (
            "builds/LiveScan.apk",
            "builds/LiveScan.apk.sha256",
        ):
            archive.write(out / Path(item).name, item)
            continue
        entry = root / item
        if not entry.exists():
            raise FileNotFoundError(entry)
        for f in entry.rglob("*") if entry.is_dir() else [entry]:
            if (
                f.is_file()
                and not {"__pycache__", "bin", "obj"}.intersection(
                    f.relative_to(root).parts
                )
                and not f.is_symlink()
                and (
                    not entry.is_dir()
                    or f.suffix.lower()
                    in {
                        ".py",
                        ".glsl",
                        ".c",
                        ".txt",
                        ".js",
                        ".html",
                        ".css",
                        ".cs",
                        ".csproj",
                        ".xaml",
                        ".manifest",
                        ".ico",
                        ".kt",
                        ".xml",
                        ".jar",
                        ".properties",
                    }
                )
            ):
                archive.write(f, f.relative_to(root))
with ZipFile(out / name) as f:
    assert f.testzip() is None
    print(len(f.namelist()), "files", f.filename)

if options.versioned:
    files = [out / name, out / "LiveScan.apk"]
    (out / "SHA256SUMS.txt").write_text(
        "".join(
            f"{hashlib.sha256(file.read_bytes()).hexdigest()}  {file.name}\n"
            for file in files
        ),
        encoding="ascii",
    )
