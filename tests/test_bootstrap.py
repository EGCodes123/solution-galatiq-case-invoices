import bootstrap


def test_windows_python_search_prefers_python_over_msys_names():
    assert bootstrap._looks_unusable(r"C:\msys64\ucrt64\bin\python3.11.EXE")
    assert bootstrap._looks_unusable(r"C:\Users\johnw\AppData\Local\Microsoft\WindowsApps\python.exe")
    assert not bootstrap._looks_unusable(r"C:\Users\johnw\AppData\Local\Programs\Python\Python313\python.exe")


def test_venv_python_finds_windows_or_unix_layout(tmp_path, monkeypatch):
    venv = tmp_path / ".venv"
    scripts = venv / "Scripts"
    scripts.mkdir(parents=True)
    python = scripts / "python.exe"
    python.write_text("", encoding="utf-8")
    monkeypatch.setattr(bootstrap, "VENV_DIR", venv)
    assert bootstrap._venv_python() == python
    assert bootstrap._official_windows_venv()


def test_msys_venv_is_not_an_official_windows_venv(tmp_path, monkeypatch):
    venv = tmp_path / ".venv"
    binary = venv / "bin"
    binary.mkdir(parents=True)
    python = binary / "python.exe"
    python.write_text("", encoding="utf-8")
    monkeypatch.setattr(bootstrap, "VENV_DIR", venv)
    assert bootstrap._venv_python() == python
    assert not bootstrap._official_windows_venv()
