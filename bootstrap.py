"""Create the project virtualenv and install dependencies on first run."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"
DEPS_MARKER = VENV_DIR / ".deps_installed"
ENV_FILE = ROOT / ".env"
ENV_EXAMPLE = ROOT / ".env.example"
UNUSABLE_PYTHON_MARKERS = (
    "/windowsapps/",
    "/msys64/",
    "/mingw",
    "/git/usr/bin/",
    "/cygwin/",
)
WINDOWS_PYTHON_HELP = (
    "This project needs the official Windows Python from https://www.python.org/downloads/. "
    "MSYS2, Git Bash, Cygwin, and the Microsoft Store stub cannot install the dashboard packages. "
    "Install Python 3.11 or later, enable the py launcher, then run: py -3 ui\\app.py"
)


def _is_windows() -> bool:
    return os.name == "nt" or sys.platform.startswith("win")


def _normalized(path: str) -> str:
    return path.replace("\\", "/").lower()


def _looks_unusable(path: str) -> bool:
    lowered = _normalized(path)
    return any(marker in lowered for marker in UNUSABLE_PYTHON_MARKERS)


def _venv_python_candidates() -> list[Path]:
    return [
        VENV_DIR / "Scripts" / "python.exe",
        VENV_DIR / "bin" / "python.exe",
        VENV_DIR / "bin" / "python",
        VENV_DIR / "bin" / "python3",
    ]


def _official_windows_venv() -> bool:
    return (VENV_DIR / "Scripts" / "python.exe").exists()


def _venv_python() -> Path:
    if _is_windows() and _official_windows_venv():
        return VENV_DIR / "Scripts" / "python.exe"
    for path in _venv_python_candidates():
        if path.exists():
            return path
    if _is_windows():
        return VENV_DIR / "Scripts" / "python.exe"
    return VENV_DIR / "bin" / "python"


def _windows_py_launcher() -> str | None:
    launcher = shutil.which("py")
    if not launcher or _looks_unusable(launcher):
        return None
    try:
        resolved = subprocess.check_output(
            [launcher, "-3", "-c", "import sys; print(sys.executable)"],
            text=True,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    if not resolved or _looks_unusable(resolved):
        return None
    return resolved


def _host_python() -> str:
    candidates: list[str] = []
    if _is_windows():
        launched = _windows_py_launcher()
        if launched:
            candidates.append(launched)
        names = ("python", "python3", "python3.13", "python3.12", "python3.11")
    else:
        names = ("python3", "python3.13", "python3.12", "python3.11", "python")

    if sys.executable:
        candidates.append(sys.executable)
    for name in names:
        found = shutil.which(name)
        if found:
            candidates.append(found)

    usable = [path for path in candidates if path and not _looks_unusable(path)]
    if usable:
        return usable[0]
    if _is_windows():
        raise SystemExit(WINDOWS_PYTHON_HELP)
    if candidates:
        return candidates[0]
    return sys.executable


def _running_in_project_venv() -> bool:
    try:
        return Path(sys.prefix).resolve() == VENV_DIR.resolve()
    except OSError:
        return False


def _windows_runtime_ok() -> bool:
    if not _is_windows():
        return True
    if _looks_unusable(sys.executable) or _looks_unusable(sys.prefix):
        return False
    return _official_windows_venv() and _running_in_project_venv()


def _ensure_venv() -> None:
    if _is_windows():
        if _official_windows_venv() and not _looks_unusable(str(_venv_python())):
            return
        if VENV_DIR.exists():
            print("Existing .venv was not created by official Windows Python. Recreating it ...", flush=True)
            shutil.rmtree(VENV_DIR)
    elif _venv_python().exists():
        return
    elif VENV_DIR.exists():
        print("Existing .venv is incomplete. Recreating it ...", flush=True)
        shutil.rmtree(VENV_DIR)

    host = _host_python()
    print(f"Creating virtualenv with {host} ...", flush=True)
    subprocess.check_call([host, "-m", "venv", str(VENV_DIR)])
    if _is_windows() and not _official_windows_venv():
        raise SystemExit(WINDOWS_PYTHON_HELP)
    if not _venv_python().exists():
        raise SystemExit(
            "Virtualenv was created, but Python was not found in .venv. "
            "Delete .venv and retry with the Windows Python launcher: py -3 ui\\app.py"
        )


def _deps_current() -> bool:
    if not DEPS_MARKER.exists() or not REQUIREMENTS.exists():
        return False
    return DEPS_MARKER.stat().st_mtime >= REQUIREMENTS.stat().st_mtime


def _ensure_requirements() -> None:
    if _deps_current():
        try:
            import langgraph  # noqa: F401
            import graph  # noqa: F401
            return
        except ImportError:
            pass
    python = str(_venv_python())
    print("Installing dependencies from requirements.txt ...", flush=True)
    subprocess.check_call([python, "-m", "pip", "install", "-U", "pip"])
    subprocess.check_call(
        [python, "-m", "pip", "install", "--prefer-binary", "-r", str(REQUIREMENTS)]
    )
    DEPS_MARKER.write_text("ok\n", encoding="utf-8")


def _entry_script() -> Path:
    candidate = Path(sys.argv[0]).resolve()
    if candidate.exists() and candidate.suffix == ".py":
        try:
            candidate.relative_to(ROOT)
            return candidate
        except ValueError:
            pass
    return ROOT / "main.py"


def _ensure_env_file() -> None:
    if ENV_FILE.exists() or not ENV_EXAMPLE.exists():
        return
    ENV_FILE.write_text(ENV_EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    print("Created .env from .env.example. Add your API key before a live run.", flush=True)


def _reexec(python: Path, args: list[str]) -> None:
    command = [str(python), *args]
    if _is_windows():
        raise SystemExit(subprocess.call(command))
    os.execv(str(python), command)


def ensure_runtime() -> None:
    """Prepare .venv, dependencies, and .env, then re-exec inside the venv."""
    if (
        os.environ.get("INVOICE_PROCESSOR_BOOTSTRAPPED") == "1"
        and _running_in_project_venv()
        and _windows_runtime_ok()
    ):
        sys.path.insert(0, str(ROOT))
        _ensure_requirements()
        _ensure_env_file()
        return

    _ensure_venv()
    if not _windows_runtime_ok() or not _running_in_project_venv():
        os.environ["INVOICE_PROCESSOR_BOOTSTRAPPED"] = "1"
        _reexec(_venv_python(), [str(_entry_script()), *sys.argv[1:]])
        return

    sys.path.insert(0, str(ROOT))
    _ensure_requirements()
    _ensure_env_file()
