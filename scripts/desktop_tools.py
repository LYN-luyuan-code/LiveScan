"""Local setup tasks. Emit small, fixed progress codes instead of pip, paths or URLs."""

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
BACKEND = ROOT / "backend"


def report(code):
    print(code, flush=True)


def execute(*args, timeout=1800):
    result = subprocess.run(
        [str(PYTHON), *args],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
        stdout=subprocess.PIPE,
        env={**os.environ, "PYTHONUTF8": "1", "PIP_NO_INPUT": "1"},
        timeout=timeout,
        check=False,
    )
    output = result.stdout.decode("utf-8", errors="replace")
    if result.returncode:
        if "No space left" in output or "disk space" in output:
            report("disk")
        elif "PermissionError" in output or "Access is denied" in output:
            report("permission")
        elif "CUDA unavailable" in output:
            report("gpu_unavailable")
        elif any(
            s in output for s in ("SSL", "ConnectionError", "timed out", "URLError")
        ):
            report("network")
        raise RuntimeError
    return output


def inspect():
    report("python_ok" if sys.version_info[:2] == (3, 12) else "python_other")
    if PYTHON.is_file():
        report("venv_ok")
        if all(
            importlib.util.find_spec(module)
            for module in (
                "cv2",
                "numpy",
                "PIL",
                "psutil",
                "aiohttp",
                "moderngl",
                "qrcode",
                "onnxruntime",
            )
        ):
            report("dependencies_ok")
        if importlib.util.find_spec("onnxruntime"):
            from importlib import metadata

            try:
                metadata.version("onnxruntime-gpu")
                report("gpu_installed")
            except metadata.PackageNotFoundError:
                pass
    if any((ROOT / "models").glob("indoor-model*.onnx")):
        report("model_ok")
    if (ROOT / "builds" / "ffmpeg.exe").is_file() or shutil.which("ffmpeg"):
        report("ffmpeg_ok")
    if (ROOT / "builds" / "rgs_native.dll").is_file():
        report("native_ok")


def install(cuda):
    import msvcrt

    folder = ROOT / "builds"
    folder.mkdir(exist_ok=True)
    with (folder / "desktop-service.lock").open("a+b") as lock:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        if not PYTHON.is_file():
            report("venv")
            subprocess.run(
                [sys.executable, "-m", "venv", ".venv"],
                cwd=ROOT,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=150,
                check=True,
            )
        else:
            # Check from the same interpreter as the service, including other GUI ports.
            check = (
                "import importlib.util\n"
                "if importlib.util.find_spec('psutil'):\n"
                " from scripts.desktop_service import probe\n"
                " if any(probe(p)['kind'] in ('owned','starting') for p in (8765,8766)): print('busy')"
            )
            if "busy" in execute("-c", check, timeout=20):
                report("busy")
                return 1
        pip = ("-m", "pip", "--disable-pip-version-check")
        install_args = (
            *pip,
            "install",
            "--only-binary=:all:",
            "--timeout",
            "90",
            "--no-input",
            "-r",
        )
        report("packages")
        execute(*install_args, str(BACKEND / "requirements.txt"))
        if cuda:
            report("cuda_packages")
            # Download before replacing the CPU package to keep a failed download recoverable.
            import tempfile

            with tempfile.TemporaryDirectory(prefix="livescan-gpu-") as wheels:
                requirements = str(BACKEND / "requirements-gpu.txt")
                execute(
                    *pip,
                    "download",
                    "--only-binary=:all:",
                    "--timeout",
                    "90",
                    "-d",
                    wheels,
                    "-r",
                    requirements,
                )
                installed = execute(*pip, "list", "--format=freeze")
                if "\nonnxruntime==" in "\n" + installed.lower():
                    execute(*pip, "uninstall", "-y", "onnxruntime")
                execute(
                    *install_args, requirements, "--no-index", "--find-links", wheels
                )
        else:
            packages = execute(*pip, "list", "--format=freeze").lower()
            if "onnxruntime-gpu==" not in packages:
                report("runtime")
                execute(*pip, "install", "onnxruntime==1.22.0")
        report("weights")
        output = execute("-m", "backend.indoor", *(["--cuda"] if cuda else []))
        for name, warning in (
            ("XFeat", "features_fallback"),
            ("Metric3D", "metric_fallback"),
        ):
            if name + " download unavailable" in output:
                report(warning)
        report("cuda_ok" if cuda else "cpu_ok")
    return 0


def run(task):
    if task == "inspect":
        inspect()
    elif task == "gpu":
        report("checking_gpu")
        output = execute("-m", "backend.gpu_check", timeout=70).splitlines()
        for option in ("gpu_filter", "gpu_clean", "gpu_order", "native_fusion"):
            report(option + ("_on" if option + " ON" in output else "_off"))
        report("gpu_ok")
    elif task in ("base", "cuda"):
        return install(task == "cuda")
    else:
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run(sys.argv[1]))
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError, IndexError):
        report("failed")
        sys.exit(1)
