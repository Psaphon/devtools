"""Tests for dtl workflow finish/run: PR creation, merge polling, loop logic."""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from dtl import (
    _find_feature_for_branch,
    _parse_devplan,
    _run_lint_and_tests,
    _setup_workflow_logger,
    cmd_workflow_finish,
)

# ---------------------------------------------------------------------------
# Sample DEVPLAN fixture
# ---------------------------------------------------------------------------

SAMPLE_PLAN = """\
# Development Plan: Test Project

**Status:** In Progress

## Constraints

- Single file, stdlib-only
- Must work offline

---

## Feature: alpha-feature

**Branch:** `feature/alpha-feature`
**Depends on:** none
**Status:** Merged

### Goal

Alpha goal.

---

## Feature: beta-feature

**Branch:** `feature/beta-feature`
**Depends on:** alpha-feature
**Status:** In Progress

### Goal

Beta goal description here.

### Acceptance Criteria

- [ ] Beta criterion

---

## Feature: gamma-feature

**Branch:** `feature/gamma-feature`
**Depends on:** beta-feature
**Status:** Not Started

### Goal

Gamma goal.
"""


# Note: _detect_auth_failure was removed in feature/interruption-taxonomy.
# Equivalent (and stricter, false-positive-resistant) coverage now lives in
# tests/test_workflow.py::TestRunClassification, exercising _classify_run.


# ---------------------------------------------------------------------------
# _find_feature_for_branch
# ---------------------------------------------------------------------------


class TestFindFeatureForBranch:
    def test_finds_matching_feature(self):
        _, features = _parse_devplan(SAMPLE_PLAN)
        result = _find_feature_for_branch(features, "feature/beta-feature")
        assert result is not None
        assert result["name"] == "beta-feature"

    def test_returns_none_for_unknown_branch(self):
        _, features = _parse_devplan(SAMPLE_PLAN)
        result = _find_feature_for_branch(features, "feature/nonexistent")
        assert result is None


# ---------------------------------------------------------------------------
# _run_lint_and_tests
# ---------------------------------------------------------------------------


class TestRunLintAndTests:
    @staticmethod
    def _sandbox(tmp_path):
        (tmp_path / ".ai").mkdir()
        (tmp_path / ".ai" / "docker-compose.yml").write_text("services: {}\n")

    def test_python_project_detected(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text("[project]\nname='test'\n")
        self._sandbox(tmp_path)
        with patch("dtl.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="ok", stderr="")
            passed, _output = _run_lint_and_tests(tmp_path)
        assert passed
        cmds = [c[0][0] for c in mock_run.call_args_list]
        docker = [c for c in cmds if c[:2] == ["docker", "compose"]]
        assert len(docker) == 4  # pip install + pytest probe + lint + test
        assert all(c[0] in ("docker", "git") for c in cmds)  # nothing else on the host

    def test_lint_failure_stops_early(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text("[project]\nname='test'\n")
        self._sandbox(tmp_path)

        def fake_run(cmd, **kwargs):
            if "ruff check" in cmd[-1]:
                return MagicMock(returncode=1, stdout="", stderr="lint error")
            return MagicMock(returncode=0, stdout="", stderr="")

        with patch("dtl.subprocess.run", side_effect=fake_run) as mock_run:
            passed, output = _run_lint_and_tests(tmp_path)
        assert not passed
        assert "lint error" in output
        assert sum(c[0][0][0] == "docker" for c in mock_run.call_args_list) == 3  # no test step

    def test_no_project_files(self, tmp_path):
        passed, _output = _run_lint_and_tests(tmp_path)
        assert passed  # nothing to check = pass

    def test_node_project_detected(self, tmp_path):
        (tmp_path / "package.json").write_text('{"scripts": {"lint": "x", "test": "x"}}')
        (tmp_path / ".ai").mkdir()
        (tmp_path / ".ai" / "docker-compose.yml").write_text("services: {}\n")
        with patch("dtl.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="ok", stderr="")
            passed, _ = _run_lint_and_tests(tmp_path)
        assert passed
        assert all(c[0][0][0] != "npm" for c in mock_run.call_args_list)


# ---------------------------------------------------------------------------
# _setup_workflow_logger
# ---------------------------------------------------------------------------


class TestSetupWorkflowLogger:
    def test_creates_log_file(self, tmp_path):
        log_path = tmp_path / "test.log"
        logger = _setup_workflow_logger(log_path)
        logger.info("test message")
        # Force flush
        for h in logger.handlers:
            h.flush()
        assert log_path.exists()
        assert "test message" in log_path.read_text()
        # Clean up handlers to avoid leaking between tests
        logger.handlers.clear()


# ---------------------------------------------------------------------------
# cmd_workflow_finish
# ---------------------------------------------------------------------------


class TestCmdWorkflowFinish:
    def _make_project(self, tmp_path):
        plan_file = tmp_path / "docs" / "DEVPLAN.md"
        plan_file.parent.mkdir(parents=True, exist_ok=True)
        plan_file.write_text(SAMPLE_PLAN)
        return plan_file

    def test_exits_on_missing_plan(self, tmp_path):
        args = MagicMock()
        args.plan = str(tmp_path / "nonexistent.md")
        args.project = str(tmp_path)
        args.watch = False
        with pytest.raises(SystemExit) as exc:
            cmd_workflow_finish(args)
        assert exc.value.code == 1

    def test_exits_when_branch_not_in_plan(self, tmp_path):
        plan_file = self._make_project(tmp_path)
        args = MagicMock()
        args.plan = str(plan_file)
        args.project = str(tmp_path)
        args.watch = False

        with patch("dtl._git_current_branch", return_value="feature/unknown"):
            with pytest.raises(SystemExit) as exc:
                cmd_workflow_finish(args)
            assert exc.value.code == 1

    def test_aborts_on_test_failure(self, tmp_path):
        plan_file = self._make_project(tmp_path)
        args = MagicMock()
        args.plan = str(plan_file)
        args.project = str(tmp_path)
        args.watch = False

        with (
            patch("dtl._git_current_branch", return_value="feature/beta-feature"),
            patch("dtl._run_lint_and_tests", return_value=(False, "test failed")),
        ):
            with pytest.raises(SystemExit) as exc:
                cmd_workflow_finish(args)
            assert exc.value.code == 1

        # Status should be updated to Failed
        _, features = _parse_devplan(plan_file.read_text())
        beta = next(f for f in features if f["name"] == "beta-feature")
        assert beta["status"] == "Failed"

    def test_happy_path_creates_pr(self, tmp_path):
        plan_file = self._make_project(tmp_path)
        args = MagicMock()
        args.plan = str(plan_file)
        args.project = str(tmp_path)
        args.watch = False

        with (
            patch("dtl._git_current_branch", return_value="feature/beta-feature"),
            patch("dtl._run_lint_and_tests", return_value=(True, "all passed")),
            patch("dtl._git_is_dirty", return_value=False),
            patch("dtl._git_push_branch", return_value=True),
            patch("dtl._gh_create_pr", return_value="https://github.com/test/pull/1") as mock_pr,
            patch("dtl._gh_enable_auto_merge", return_value=True) as mock_auto,
            patch("dtl.subprocess.run"),  # for git add/commit of status
        ):
            cmd_workflow_finish(args)

        mock_pr.assert_called_once()
        mock_auto.assert_called_once()
        # The status is recorded on the feature branch, so the merge carries it
        _, features = _parse_devplan(plan_file.read_text())
        beta = next(f for f in features if f["name"] == "beta-feature")
        assert beta["status"] == "Merged (#1)"

    def test_auto_merge_waits_for_status_push(self, tmp_path):
        plan_file = self._make_project(tmp_path)
        args = MagicMock()
        args.plan = str(plan_file)
        args.project = str(tmp_path)
        args.watch = False

        # First push (the feature) succeeds; the status push fails.
        with (
            patch("dtl._git_current_branch", return_value="feature/beta-feature"),
            patch("dtl._run_lint_and_tests", return_value=(True, "ok")),
            patch("dtl._git_is_dirty", return_value=False),
            patch("dtl._git_push_branch", side_effect=[True, False]),
            patch("dtl._gh_create_pr", return_value="https://github.com/test/pull/1"),
            patch("dtl._gh_enable_auto_merge") as mock_auto,
            patch("dtl.subprocess.run"),
            pytest.raises(SystemExit),
        ):
            cmd_workflow_finish(args)
        mock_auto.assert_not_called()

    def test_exits_on_push_failure(self, tmp_path):
        plan_file = self._make_project(tmp_path)
        args = MagicMock()
        args.plan = str(plan_file)
        args.project = str(tmp_path)
        args.watch = False

        with (
            patch("dtl._git_current_branch", return_value="feature/beta-feature"),
            patch("dtl._run_lint_and_tests", return_value=(True, "ok")),
            patch("dtl._git_is_dirty", return_value=False),
            patch("dtl._git_push_branch", return_value=False),
        ):
            with pytest.raises(SystemExit) as exc:
                cmd_workflow_finish(args)
            assert exc.value.code == 1
