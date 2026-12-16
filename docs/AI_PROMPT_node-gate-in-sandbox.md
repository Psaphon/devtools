# AI Development Prompt — node-gate-in-sandbox

**Branch:** `feature/node-gate-in-sandbox`
**Base:** `develop`

Read `CLAUDE.md` for project context and the `node-gate-in-sandbox` section of `docs/DEVPLAN.md` for the full acceptance criteria.
Do NOT push — the host workflow handles push and PR.

## What to build

In `dtl.py`, `_run_lint_and_tests(project_dir)` currently runs `npm run lint` / `npm test` on the HOST in the `elif (project_dir / "package.json").exists():` branch (only reached when there is no `scripts/ci.sh` and it is not a Python project). Replace that branch so the Node gate runs inside the project's AI sandbox container.

1. Add a helper `_node_gate_steps(project_dir: Path) -> tuple[list[tuple[str, list[str]]], list[str]]`:
   - Read `package.json` with `json.loads` (host-side parse only; never execute anything). If it fails to parse, return no steps and let the caller fail the gate with a clear message.
   - Steps, in order: `npm ci` (always), then `npm run lint`, `npm run typecheck`, `npm test` — each script only if present in `"scripts"`. Use `npm run test` for test so all three are uniform.
   - Return the steps and a list of skip messages, e.g. `"skipped: no 'typecheck' script in package.json"`.
2. Add `_sandbox_cmd(project_dir: Path, argv: list[str]) -> list[str]` returning:
   `["docker", "compose", "-f", str(project_dir / ".ai" / "docker-compose.yml"), "run", "--rm", "-T", "--entrypoint", argv[0], "claude-code", *argv[1:]]`
   This is the same compose file and `claude-code` service `dtl ai run` uses (see the `cmd = ["docker", "compose", ...]` block in the ai run code). `-T` because the gate has no TTY.
3. In the Node branch: if `.ai/docker-compose.yml` is missing, fail the gate with a message telling the operator to run `dtl ai attach` — never fall back to the host. Otherwise run each step via `subprocess.run(_sandbox_cmd(...), cwd=project_dir, capture_output=True, text=True, check=False, env=_compose_env(project_dir))`. Append `=== <label> (sandbox) ===` + stdout/stderr to `output_parts`, put the skip messages in the output too, and stop at the first non-zero exit with `return False, ...`.
4. Keep the Python, Go, Rust and `scripts/ci.sh` paths byte-for-byte unchanged. Don't touch any `.ai/` Dockerfile or the `ai-claude-code` image.

## Tests — `tests/test_node_gate_sandbox.py`

Use REAL subprocesses with fake executables, not mocks of `subprocess.run`:
- Write a fake `docker` script and a fake `npm` script into a directory and put it first on PATH (monkeypatch `PATH`). IMPORTANT: hub `/tmp` is noexec, so create the fake bin dir under the test's project tree only if `tmp_path` is executable; otherwise use a dir under `Path(__file__).parent / ".fakebin-<uuid>"` and clean it up. Check with a tiny probe script that it actually runs, and `pytest.skip` never — fail loudly if fakes can't execute (a fall-through would run the REAL docker).
- The fake `docker` appends its argv (one JSON line) to a log file and exits with a code from an env var (default 0) — optionally fail only when argv contains a given script name.
- The fake `npm` writes a marker file and exits 1.
- Monkeypatch `dtl._docker_is_rootless` to return False so `_compose_env` doesn't probe real docker.
- Cases: (a) all scripts present → docker called 4 times with exactly the expected command lines (`npm ci`, `npm run lint`, `npm run typecheck`, `npm run test`), host npm marker never created, gate passes; (b) no `typecheck` → 3 calls and a skip line in the output; (c) the lint step fails → gate fails, output contains the fake's stderr, test step never called; (d) no `.ai/docker-compose.yml` → gate fails, docker and npm never called; (e) invalid package.json → gate fails cleanly.
- Existing tests (Python/Go/Rust/ci.sh) must still pass unchanged.

## Docs

In `README.md`'s workflow section, add a short paragraph saying where each stack's pre-push gate runs: `scripts/ci.sh` when present (host), Python in a project venv on the host, Node inside the project's AI sandbox container (`npm ci` + lint/typecheck/test), Go/Rust on the host.

In `docs/DEVPLAN.md`, tick the acceptance criteria you met (not Status — the PM sets that).

## Rules
- Run `ruff check . && ruff format --check .` and `pytest tests/ -q` before EVERY commit
- Do NOT push
- Do NOT modify files outside `dtl.py`, `tests/test_node_gate_sandbox.py`, `README.md`, `docs/DEVPLAN.md`
- Commit message: `feat: run the Node pre-push gate inside the AI sandbox, never on the host`
