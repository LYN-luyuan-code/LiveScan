"""Package the Windows sources with APK. Exclude secrets, captures and all tool caches."""

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

root = Path(__file__).resolve().parents[1]
out = root / "builds"
parser = argparse.ArgumentParser()
parser.add_argument("--desktop", action="store_true", help="Bundle the built WPF app")
desktop = parser.parse_args().desktop
name = "LiveScan-Desktop.zip" if desktop else "LiveScan-Windows-Android.zip"
program = (
    "builds/desktop/2.0/LiveScan.exe",
    "builds/desktop/2.0/LiveScan.dll",
    "builds/desktop/2.0/LiveScan.deps.json",
    "builds/desktop/2.0/LiveScan.runtimeconfig.json",
)
with ZipFile(out / name, "w", compression=ZIP_DEFLATED) as archive:
    for item in (
        "README.md",
        "README.en.md",
        "docs/preview.jpg",
        "docs/TESTING.md",
        "CHANGELOG.md",
        "pytest.ini",
        "Start.cmd",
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
        "android/CaptureBench.java",
        "android/README.md",
    ):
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
