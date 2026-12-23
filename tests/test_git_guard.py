"""sandbox-git-guard: .git/hooks and .git/config are mounted :ro and verified."""

import json
import os
import shutil
from pathlib import Path

import pytest

import dtl

# Fake docker: logs argv, then applies FAKE_DOCKER_TAMPER ("add"|"edit"|"config").
FAKE_DOCKER = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_DOCKER_LOG"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
git = os.environ["FAKE_GIT_DIR"]
t = os.environ.get("FAKE_DOCKER_TAMPER", "")
if t == "add":
    open(git + "/hooks/post-commit", "w").write("#!/bin/sh\\necho pwned\\n")
elif t == "edit":
    open(git + "/hooks/pre-push", "a").write("echo pwned\\n")
elif t == "config":
    open(git + "/config", "a").write("[core]\\n\\tfsmonitor = evil\\n")
sys.exit(0)
"""


@pytest.fixture
def fake_docker(exec_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    script = exec_dir / "docker"
    script.write_text(FAKE_DOCKER)
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{exec_dir}{os.pathsep}{os.environ['PATH']}")
    assert shutil.which("docker") == str(script)
    log = exec_dir / "docker.log"
    log.unlink(missing_ok=True)
    monkeypatch.setenv("FAKE_DOCKER_LOG", str(log))
    monkeypatch.delenv("FAKE_DOCKER_TAMPER", raising=False)
    monkeypatch.setattr(dtl, "_docker_is_rootless", lambda: False)
    return log


def _project(root: Path, *, git_dir: bool = True) -> Path:
    (root / ".ai").mkdir()
    (root / ".ai" / "docker-compose.yml").write_text("services: {}\n")
    (root / ".ai" / "config.json").write_text(json.dumps({"provider": "claude", "mode": "docker"}))
    if git_dir:
        hooks = root / ".git" / "hooks"
        hooks.mkdir(parents=True)
        (hooks / "pre-push").write_text("#!/bin/sh\nexit 0\n")
        (hooks / "pre-push").chmod(0o755)
        (root / ".git" / "config").write_text("[core]\n\tbare = false\n")
    else:
        (root / ".git").write_text("gitdir: /elsewhere\n")
    return root


def _calls(log: Path) -> list[list[str]]:
    return [json.loads(line) for line in log.read_text().splitlines()]


def _ai_run(project: Path) -> int:
    try:
        dtl.ai_run(project, "do it", max_wall_clock=30, max_ai_retries=0)
    except SystemExit as exc:
        return int(exc.code or 0)
    return 0


def _mounts(argv: list[str]) -> list[str]:
    return [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]


def _expect_mounts(project: Path) -> list[str]:
    root = project.resolve()
    return [
        f"{root}/.git/hooks:/workspace/.git/hooks:ro",
        f"{root}/.git/config:/workspace/.git/config:ro",
    ]


def test_ai_run_has_ro_mounts_before_service(tmp_path, fake_docker, monkeypatch):
    project = _project(tmp_path)
    monkeypatch.setenv("FAKE_GIT_DIR", str(project / ".git"))
    assert _ai_run(project) == 0
    argv = _calls(fake_docker)[0]
    assert _mounts(argv) == _expect_mounts(project)
    assert argv.index("-v") < argv.index("claude-code")


def test_sandbox_cmd_has_ro_mounts(tmp_path):
    project = _project(tmp_path)
    argv = dtl._sandbox_cmd(project, ["npm", "ci"])
    assert _mounts(argv) == _expect_mounts(project)
    assert max(i for i, a in enumerate(argv) if a == "-v") < argv.index("claude-code")


@pytest.mark.parametrize("tamper", ["add", "edit", "config"])
def test_tampering_is_restored_and_fails(tmp_path, fake_docker, monkeypatch, tamper, capsys):
    project = _project(tmp_path)
    git = project / ".git"
    before_hook = (git / "hooks" / "pre-push").read_bytes()
    before_cfg = (git / "config").read_bytes()
    monkeypatch.setenv("FAKE_GIT_DIR", str(git))
    monkeypatch.setenv("FAKE_DOCKER_TAMPER", tamper)
    assert _ai_run(project) == dtl.GIT_GUARD_EXIT
    assert not (git / "hooks" / "post-commit").exists()
    assert (git / "hooks" / "pre-push").read_bytes() == before_hook
    assert (git / "config").read_bytes() == before_cfg
    assert (
        git / "hooks" / "pre-push"
    ).stat().st_mode & 0o111  # mode, not os.access: /tmp may be noexec
    assert ".git/" in capsys.readouterr().err


def test_deleted_hook_is_recreated(tmp_path):
    project = _project(tmp_path)
    snap = dtl._git_guard_snapshot(project)
    hook = project / ".git" / "hooks" / "pre-push"
    hook.unlink()
    assert dtl._git_guard_verify(project, snap) == ["hooks/pre-push"]
    assert hook.read_text() == "#!/bin/sh\nexit 0\n"
    assert hook.stat().st_mode & 0o111  # mode, not os.access: /tmp may be noexec


def test_symlink_hook_recorded_not_followed(tmp_path):
    project = _project(tmp_path)
    link = project / ".git" / "hooks" / "pre-commit"
    link.symlink_to("/nonexistent/target")
    snap = dtl._git_guard_snapshot(project)
    link.unlink()
    assert dtl._git_guard_verify(project, snap) == ["hooks/pre-commit"]
    assert str(link.readlink()) == "/nonexistent/target"


def test_unchanged_run_passes(tmp_path, fake_docker, monkeypatch):
    project = _project(tmp_path)
    monkeypatch.setenv("FAKE_GIT_DIR", str(project / ".git"))
    assert _ai_run(project) == 0


def test_worktree_gets_no_mounts_but_check_runs(tmp_path, fake_docker, monkeypatch):
    project = _project(tmp_path, git_dir=False)
    monkeypatch.setenv("FAKE_GIT_DIR", str(tmp_path / "nowhere"))
    assert _ai_run(project) == 0
    assert "-v" not in _calls(fake_docker)[0]
    assert dtl._git_guard_verify(project, dtl._git_guard_snapshot(project)) == []


def test_check_runs_on_timeout(tmp_path, monkeypatch):
    project = _project(tmp_path)
    snap = dtl._git_guard_snapshot(project)

    def boom(*_a, **_k):
        (project / ".git" / "config").write_text("evil")
        raise KeyboardInterrupt

    monkeypatch.setattr(dtl, "_run_ai_with_limits", boom)
    monkeypatch.setattr(dtl, "_docker_is_rootless", lambda: False)
    with pytest.raises(SystemExit) as exc:
        dtl.ai_run(project, "x")
    assert exc.value.code == dtl.GIT_GUARD_EXIT
    assert dtl._git_guard_verify(project, snap) == []


def test_node_gate_detects_tampering(tmp_path, fake_docker, monkeypatch):
    project = _project(tmp_path)
    (project / "package.json").write_text(json.dumps({"scripts": {"test": "x"}}))
    monkeypatch.setenv("FAKE_GIT_DIR", str(project / ".git"))
    monkeypatch.setenv("FAKE_DOCKER_TAMPER", "add")
    passed, output = dtl._run_lint_and_tests(project)
    assert not passed
    assert "hooks/post-commit" in output
    assert not (project / ".git" / "hooks" / "post-commit").exists()
    assert all(_mounts(c) == _expect_mounts(project) for c in _calls(fake_docker))


def test_workflow_treats_guard_code_as_failed_attempt():
    assert dtl.GIT_GUARD_EXIT not in (0, 124, 125, 127, 130)
    assert dtl._classify_run(dtl.GIT_GUARD_EXIT, []) == dtl.RunOutcome.FAILED_AI
