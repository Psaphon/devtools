"""The Node pre-push gate runs in the AI sandbox, never on the host.

Real subprocesses against fake ``docker`` and ``npm`` executables on PATH.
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
fail_on = os.environ.get("FAKE_DOCKER_FAIL_ON")
if fail_on and fail_on in argv:
    print("fake docker: " + fail_on + " broke", file=sys.stderr)
    sys.exit(1)
sys.exit(int(os.environ.get("FAKE_DOCKER_EXIT", "0")))
"""

FAKE_NPM = """#!/bin/sh
: > "$FAKE_NPM_MARKER"
exit 1
"""


@pytest.fixture
def fakes(exec_dir: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Put fake docker/npm first on PATH. Returns (docker log, npm marker)."""
    for name, body in (("docker", FAKE_DOCKER), ("npm", FAKE_NPM)):
        script = exec_dir / name
        script.write_text(body)
        script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{exec_dir}{os.pathsep}{os.environ['PATH']}")
    # Fail loudly rather than fall through to the real binaries.
    for name in ("docker", "npm"):
        assert shutil.which(name) == str(exec_dir / name)
    log = exec_dir / "docker.log"
    marker = exec_dir / "npm.called"
    monkeypatch.setenv("FAKE_DOCKER_LOG", str(log))
    monkeypatch.setenv("FAKE_NPM_MARKER", str(marker))
    monkeypatch.delenv("FAKE_DOCKER_FAIL_ON", raising=False)
    monkeypatch.delenv("FAKE_DOCKER_EXIT", raising=False)
    monkeypatch.setattr(dtl, "_docker_is_rootless", lambda: False)
    return log, marker


def _project(root: Path, package_json: str, *, sandbox: bool = True) -> Path:
    (root / "package.json").write_text(package_json)
    if sandbox:
        (root / ".ai").mkdir()
        (root / ".ai" / "docker-compose.yml").write_text("services: {}\n")
    return root


def _scripts(*names: str) -> str:
    return json.dumps({"scripts": dict.fromkeys(names, "true")})


def _calls(log: Path) -> list[list[str]]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


def _expected(project: Path, *npm_args: str) -> list[str]:
    return [
        "compose",
        "-f",
        str(project / ".ai" / "docker-compose.yml"),
        "run",
        "--rm",
        "-T",
        "--entrypoint",
        "npm",
        "claude-code",
        *npm_args,
    ]


def test_all_scripts_run_in_sandbox(tmp_path: Path, fakes: tuple[Path, Path]) -> None:
    log, marker = fakes
    project = _project(tmp_path, _scripts("lint", "typecheck", "test"))

    passed, output = dtl._run_lint_and_tests(project)

    assert passed, output
    assert _calls(log) == [
        _expected(project, "ci"),
        _expected(project, "run", "lint"),
        _expected(project, "run", "typecheck"),
        _expected(project, "run", "test"),
    ]
    assert not marker.exists()


def test_missing_script_is_skipped_and_logged(
    tmp_path: Path, fakes: tuple[Path, Path], caplog: pytest.LogCaptureFixture
) -> None:
    log, marker = fakes
    project = _project(tmp_path, _scripts("lint", "test"))
    skip = "skipped: no 'typecheck' script in package.json"

    with caplog.at_level("INFO", logger="dtl.workflow"):
        passed, output = dtl._run_lint_and_tests(project)

    assert passed, output
    assert len(_calls(log)) == 3
    assert skip in output
    assert skip in caplog.messages
    assert not marker.exists()


def test_failing_step_stops_the_gate(
    tmp_path: Path, fakes: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    log, marker = fakes
    project = _project(tmp_path, _scripts("lint", "typecheck", "test"))
    monkeypatch.setenv("FAKE_DOCKER_FAIL_ON", "lint")

    passed, output = dtl._run_lint_and_tests(project)

    assert not passed
    assert "fake docker: lint broke" in output
    assert _calls(log) == [_expected(project, "ci"), _expected(project, "run", "lint")]
    assert not marker.exists()


def test_no_sandbox_fails_without_host_fallback(tmp_path: Path, fakes: tuple[Path, Path]) -> None:
    log, marker = fakes
    project = _project(tmp_path, _scripts("lint", "test"), sandbox=False)

    passed, output = dtl._run_lint_and_tests(project)

    assert not passed
    assert "dtl ai attach" in output
    assert _calls(log) == []
    assert not marker.exists()


@pytest.mark.parametrize("content", ["{not json", "[]", '{"scripts": "lint"}'])
def test_invalid_package_json_fails(tmp_path: Path, fakes: tuple[Path, Path], content: str) -> None:
    log, marker = fakes
    project = _project(tmp_path, content)

    passed, output = dtl._run_lint_and_tests(project)

    assert not passed
    assert "package.json" in output
    assert _calls(log) == []
    assert not marker.exists()
