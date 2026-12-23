# AI Development Prompt — sandbox-git-guard

**Branch:** `fix/sandbox-git-guard`
**Base:** `develop`

Read `CLAUDE.md`, `docs/sandbox-limits.md`, then `docs/DEVPLAN.md` → `## Feature: sandbox-git-guard` for the acceptance criteria.
Do NOT push — the host workflow handles push and PR.

## Facts (checked by the PM 2026-12-23; use these, don't guess)

- Two places start a sandbox container, both in `dtl.py`: the docker branch of `ai_run` (the `cmd` list with `"--print"`, run through `_run_ai_with_limits`), and `_sandbox_cmd` (the Node pre-push gate). Put the mount flags in one helper used by both. `docker compose run` accepts `-v SRC:DST:ro` before the service name.
- `dtl workflow run` runs the AI by calling `dtl ai run` as a subprocess (search `sys.argv[0]` near the provider chain) and reads its exit code. Find how it treats a failed AI exit today and make the guard's exit code fail the attempt the same way (no push/PR). Pick an exit code not already used by `ai_run`; document it next to the others.
- `_run_ai_with_limits` enforces wall-clock and retries and can kill the process: the after-run check must run in a `finally` so a timeout or Ctrl-C still checks and restores.
- Snapshot: walk `.git/hooks` (files and symlinks; record a symlink's target, do not follow it), plus `.git/config`. Keep it in memory. Restore = rewrite changed files with their old bytes and mode, delete files that were added, recreate deleted ones.
- Constraints: single file, stdlib only (see `CLAUDE.md`). Backward-compatible: projects with no `.git` directory, or VM mode, are unaffected except for a logged line.
- Test style: see `tests/test_node_gate_sandbox.py` and `tests/test_ai_run.py` for fake `docker` on PATH and how `ai_run` is driven. Under rootless setups `/tmp` may be noexec: put fake executables where the existing tests do.

## Rules

- Run `ruff check . && ruff format --check .` and `pytest tests/ -q` before EVERY commit
- Do NOT push
- Do NOT touch the gate's lint/test logic beyond adding the mount flags and the check (moving the Python gate into the sandbox is a separate feature)
- Tick the criteria you met (not the `[HUMAN]` one) and set Status to `In Review`
- Commit message: `fix: lock .git/hooks and .git/config in the sandbox and verify after each run`
