# AI Development Prompt — sandbox-gate-all-stacks

**Branch:** `fix/sandbox-gate-all-stacks`
**Base:** `develop`

Read `CLAUDE.md`, `docs/sandbox-limits.md`, then `docs/DEVPLAN.md` → `## Feature: sandbox-gate-all-stacks` for the acceptance criteria.
Do NOT push — the host workflow handles push and PR.

## Facts (checked by the PM 2026-12-23; use these, don't guess)

- The gate is `_run_lint_and_tests` in `dtl.py`. The Node branch is the model: `_sandbox_cmd(project_dir, argv)` (adds the git-guard `-v ...:ro` mounts and `--entrypoint`), `_compose_env`, a `_git_guard_snapshot`/`_git_guard_enforce` pair around each container run, and the "run `dtl ai attach`" failure when `.ai/docker-compose.yml` is missing. Factor one helper that runs a labelled step in the sandbox with the guard, and use it for every stack (refactor the Node branch onto it, keeping its behaviour and tests).
- `_sandbox_cmd` currently takes argv only. To pass env into the container, add `-e NAME=VALUE` flags before the service name (`docker compose run` accepts them). To run several shell commands in one container, use `--entrypoint bash` with `-c "<script>"`, building the script with `shlex.quote` for every interpolated value.
- Sandbox image (`ai-claude-code:latest`): Python 3.11.2 with `venv`, bash, git; no Go, no Rust. Every active Python project requires `>=3.11`. The `claude-data` volume is mounted at `/home/claude` and persists between runs, so a venv at `/home/claude/.venvs/<project-dir-name>` is reused (the `_sandbox_tooling_note` text already tells the agent to use that path). Inside the container the project is at `/workspace`.
- Keep `_is_python_project`, `_has_dev_extra`, `RUFF_VERSION` and the pytest-probe message. The host `_project_venv`/`_venv_env` are no longer used by the gate: leave the functions if other code uses them, otherwise remove them with their tests.
- Tests: follow `tests/test_node_gate_sandbox.py` (fake `docker` plus fake `npm` on PATH asserting the host tool never ran). Add fakes for `bash`, `pip`, `ruff`, `pytest`, `go`, `cargo`; note `bash` is also used by the test harness itself, so assert on the recorded argv rather than shadowing the real bash if that breaks the harness. Update `tests/test_workflow.py` and any other test that expected host execution.

## Rules

- Run `ruff check . && ruff format --check .` and `pytest tests/ -q` before EVERY commit
- Do NOT push
- Do NOT change the AI run path (`ai_run`) or the git guard itself
- Tick the criteria you met (not the `[PM]` one) and set Status to `In Review`
- Commit message: `fix: run the pre-push gate for every stack inside the sandbox`
