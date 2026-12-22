"""Create the project virtualenv and install dependencies on first run."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"
VENV_PYTHON = VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
REQUIREMENTS = ROOT / "requirements.txt"
DEPS_MARKER = VENV_DIR / ".deps_installed"
ENV_FILE = ROOT / ".env"
ENV_EXAMPLE = ROOT / ".env.example"


def _host_python() -> str:
    for name in ("python3.11", "python3.12", "python3.13", "python3", "python"):
        found = shutil.which(name)
        if found:
            return found
    return sys.executable


def _running_in_project_venv() -> bool:
    try:
        return Path(sys.prefix).resolve() == VENV_DIR.resolve()
    except OSError:
        return False


def _ensure_venv() -> None:
    if VENV_PYTHON.exists():
        return
    host = _host_python()
    print(f"Creating virtualenv with {host} ...", flush=True)
    subprocess.check_call([host, "-m", "venv", str(VENV_DIR)])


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
    print("Installing dependencies from requirements.txt ...", flush=True)
    subprocess.check_call([str(VENV_PYTHON), "-m", "pip", "install", "-U", "pip"])
    subprocess.check_call([str(VENV_PYTHON), "-m", "pip", "install", "-r", str(REQUIREMENTS)])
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


def ensure_runtime() -> None:
    """Prepare .venv, dependencies, and .env, then re-exec inside the venv."""
    if os.environ.get("INVOICE_PROCESSOR_BOOTSTRAPPED") == "1" and _running_in_project_venv():
        sys.path.insert(0, str(ROOT))
        _ensure_requirements()
        _ensure_env_file()
        return

    _ensure_venv()
    if not _running_in_project_venv():
        os.environ["INVOICE_PROCESSOR_BOOTSTRAPPED"] = "1"
        os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), str(_entry_script()), *sys.argv[1:]])

    sys.path.insert(0, str(ROOT))
    _ensure_requirements()
    _ensure_env_file()
