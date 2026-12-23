"""Dev-extra detection, the no-PEP-668-override rule and the sandbox tooling note."""

import importlib.util
import sys
from pathlib import Path

DTL_PATH = Path(__file__).parent.parent / "dtl.py"
spec = importlib.util.spec_from_file_location("dtl", DTL_PATH)
dtl = importlib.util.module_from_spec(spec)
sys.modules.setdefault("dtl", dtl)
spec.loader.exec_module(dtl)


def _make_project(root: Path, name: str = "proj") -> Path:
    project = root / name
    project.mkdir()
    (project / "pyproject.toml").write_text(
        '[project]\nname = "tiny"\nversion = "0.0.1"\n', encoding="utf-8"
    )
    return project


def test_dev_extra_selected(tmp_path):
    project = _make_project(tmp_path)
    assert not dtl._has_dev_extra(project)
    (project / "pyproject.toml").write_text(
        '[project]\nname = "t"\nversion = "0"\n[project.optional-dependencies]\ndev = ["pytest"]\n',
        encoding="utf-8",
    )
    assert dtl._has_dev_extra(project)


def test_no_break_system_packages_in_dtl():
    text = DTL_PATH.read_text(encoding="utf-8").lower()
    assert "break-system-packages" not in text
    assert "ephemeral usb workstation's system" not in text
    assert "break_system_packages" not in text


def test_tooling_note(tmp_path):
    project = _make_project(tmp_path)
    (project / "scripts").mkdir()
    (project / "scripts" / "ci.sh").write_text("true\n", encoding="utf-8")
    note = dtl._sandbox_tooling_note(project)
    assert "/home/claude/.venvs/" in note
    assert "scripts/ci.sh" in note
    assert f"ruff=={dtl.RUFF_VERSION}" in note

    other = tmp_path / "node"
    other.mkdir()
    (other / "package.json").write_text("{}", encoding="utf-8")
    assert dtl._sandbox_tooling_note(other) == ""
