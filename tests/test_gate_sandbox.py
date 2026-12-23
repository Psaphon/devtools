"""The pre-push gate runs every stack in the AI sandbox, never on the host.

Real subprocesses against a fake ``docker`` and fake host tools on PATH.
"""

import json
import os
import shutil
from pathlib import Path

import pytest

import dtl

FAKE_DOCKER = """#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[1:]
with open(os.environ["FAKE_DOCKER_LOG"], "a") as f:
    f.write(json.dumps(argv) + "\\n")
sub = os.environ.get("FAKE_DOCKER_FAIL_SUB")
if sub and any(sub in a for a in argv):
    print("fake docker: " + sub + " broke", file=sys.stderr)
    sys.exit(1)
sys.exit(0)
"""

FAKE_HOST_TOOL = """#!/bin/sh
echo "$0" >> "$FAKE_HOST_MARKER"
exit 1
"""

HOST_TOOLS = ("bash", "pip", "ruff", "pytest", "go", "cargo")


@pytest.fixture
def fakes(exec_dir: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Fake docker plus fake host tools first on PATH. Returns (docker log, host marker)."""
    (exec_dir / "docker").write_text(FAKE_DOCKER)
    (exec_dir / "docker").chmod(0o755)
    for name in HOST_TOOLS:
        (exec_dir / name).write_text(FAKE_HOST_TOOL)
        (exec_dir / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{exec_dir}{os.pathsep}{os.environ['PATH']}")
    for name in ("docker", *HOST_TOOLS):
        assert shutil.which(name) == str(exec_dir / name)
    log = exec_dir / "docker.log"
    marker = exec_dir / "host.called"
    monkeypatch.setenv("FAKE_DOCKER_LOG", str(log))
    monkeypatch.setenv("FAKE_HOST_MARKER", str(marker))
    monkeypatch.delenv("FAKE_DOCKER_FAIL_SUB", raising=False)
    monkeypatch.setattr(dtl, "_docker_is_rootless", lambda: False)
    return log, marker


def _project(root: Path, files: dict[str, str], *, sandbox: bool = True) -> Path:
    project = root / "proj"
    project.mkdir()
    for name, content in files.items():
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    if sandbox:
        (project / ".ai").mkdir()
        (project / ".ai" / "docker-compose.yml").write_text("services: {}\n")
    return project


def _calls(log: Path) -> list[list[str]]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


def _prefix(project: Path, entrypoint: str, *env: str) -> list[str]:
    flags = [x for e in env for x in ("-e", e)]
    return [
        "compose",
        "-f",
        str(project / ".ai" / "docker-compose.yml"),
        "run",
        "--rm",
        "-T",
        *flags,
        "--entrypoint",
        entrypoint,
        "claude-code",
    ]


def test_sandbox_cmd_env_flags_precede_service(tmp_path: Path) -> None:
    cmd = dtl._sandbox_cmd(tmp_path, ["bash", "-c", "x"], {"A": "1"})
    assert cmd.index("-e") < cmd.index("claude-code")
    assert cmd[cmd.index("-e") + 1] == "A=1"


def test_python_with_ci_sh(tmp_path: Path, fakes: tuple[Path, Path]) -> None:
    log, marker = fakes
    project = _project(tmp_path, {"pyproject.toml": "[project]\nname='t'\n", "scripts/ci.sh": "x"})

    passed, output = dtl._run_lint_and_tests(project)

    assert passed, output
    (call,) = _calls(log)
    venv = "/home/claude/.venvs/proj"
    assert call[:-1] == [*_prefix(project, "bash", f"VIRTUAL_ENV={venv}"), "-c"]
    assert venv in call[-1]
    assert "python3 -m venv" in call[-1]
    assert call[-1].endswith("bash scripts/ci.sh")
    assert "(sandbox)" in output
    assert not marker.exists()


def test_python_without_ci_sh(tmp_path: Path, fakes: tuple[Path, Path]) -> None:
    log, marker = fakes
    project = _project(
        tmp_path,
        {
            "pyproject.toml": "[project]\nname='t'\n[project.optional-dependencies]\ndev=['pytest']\n"
        },
    )

    passed, output = dtl._run_lint_and_tests(project)

    assert passed, output
    calls = _calls(log)
    assert len(calls) == 4
    for call in calls:
        expected = _prefix(project, "bash", "VIRTUAL_ENV=/home/claude/.venvs/proj")
        assert call[: len(expected)] == expected
        assert call[-2] == "-c"
    tails = [c[-1] for c in calls]
    assert "pip install --quiet -e '.[dev]' ruff==" + dtl.RUFF_VERSION in tails[0]
    assert tails[1].endswith("python -c 'import pytest'")
    assert tails[2].endswith("ruff check .")
    assert tails[3].endswith("pytest --tb=short")
    assert output.count("(sandbox)") == 4
    assert not marker.exists()


def test_python_missing_pytest_message(
    tmp_path: Path, fakes: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    log, marker = fakes
    project = _project(tmp_path, {"requirements.txt": ""})
    monkeypatch.setenv("FAKE_DOCKER_FAIL_SUB", "import pytest")

    passed, output = dtl._run_lint_and_tests(project)

    assert not passed
    assert "pytest is not installed" in output
    assert "-r requirements.txt" in output
    assert len(_calls(log)) == 2
    assert not marker.exists()


@pytest.mark.parametrize(
    "files",
    [
        {"pyproject.toml": "[project]\nname='t'\n"},
        {"package.json": '{"scripts": {"test": "true"}}'},
        {"go.mod": "module x\n"},
        {"Cargo.toml": "[package]\n"},
    ],
)
def test_no_sandbox_fails_without_host_fallback(
    tmp_path: Path, fakes: tuple[Path, Path], files: dict[str, str]
) -> None:
    log, marker = fakes
    project = _project(tmp_path, files, sandbox=False)

    passed, output = dtl._run_lint_and_tests(project)

    assert not passed
    assert "dtl ai attach" in output
    assert _calls(log) == []
    assert not marker.exists()


@pytest.mark.parametrize(
    ("files", "tool"),
    [({"go.mod": "module x\n"}, "golangci-lint"), ({"Cargo.toml": "[package]\n"}, "cargo")],
)
def test_go_rust_fail_clearly_when_toolchain_missing(
    tmp_path: Path,
    fakes: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    files: dict[str, str],
    tool: str,
) -> None:
    log, marker = fakes
    project = _project(tmp_path, files)
    monkeypatch.setenv("FAKE_DOCKER_FAIL_SUB", f"command -v {tool}")

    passed, output = dtl._run_lint_and_tests(project)

    assert not passed
    assert f"{tool} is not installed in the AI sandbox image" in output
    assert len(_calls(log)) == 1
    assert not marker.exists()


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"go.mod": "module x\n"}, [["golangci-lint", "run"], ["go", "test", "./..."]]),
        ({"Cargo.toml": "[package]\n"}, [["cargo", "clippy"], ["cargo", "test"]]),
    ],
)
def test_go_rust_run_in_sandbox_when_toolchain_present(
    tmp_path: Path, fakes: tuple[Path, Path], files: dict[str, str], expected: list[list[str]]
) -> None:
    log, marker = fakes
    project = _project(tmp_path, files)

    passed, output = dtl._run_lint_and_tests(project)

    assert passed, output
    runs = [
        c for c in _calls(log) if c[: len(_prefix(project, "bash"))] != _prefix(project, "bash")
    ]
    assert runs == [_prefix(project, argv[0]) + argv[1:] for argv in expected]
    assert not marker.exists()


def test_git_guard_trip_fails_gate(
    tmp_path: Path, fakes: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, marker = fakes
    project = _project(tmp_path, {"pyproject.toml": "[project]\nname='t'\n", "scripts/ci.sh": "x"})
    monkeypatch.setattr(dtl, "_git_guard_enforce", lambda *_: ["hooks"])

    passed, output = dtl._run_lint_and_tests(project)

    assert not passed
    assert "git guard" in output
    assert "(sandbox)" in output
    assert not marker.exists()
