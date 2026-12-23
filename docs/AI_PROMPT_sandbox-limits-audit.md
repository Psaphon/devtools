# AI Development Prompt — sandbox-limits-audit

**Branch:** `feature/sandbox-limits-audit`
**Base:** `develop`

Read `CLAUDE.md`, then `docs/DEVPLAN.md` → `## Feature: sandbox-limits-audit` for the acceptance criteria.
Do NOT push — the host workflow handles push and PR.

## Where the facts live (checked by the PM 2026-12-23; read these, don't guess)

- **Compose (Docker mode):** `make_ai_docker_compose` in `dtl.py`. A real project's `.ai/docker-compose.yml` matches its output (the PM diffed hub's). Mounts: `../:/workspace` (the whole project, including `.git`), the `claude-data` named volume at `/home/claude` (the Claude login), and `settings.json` read-only. `cap_drop: ALL`, `no-new-privileges`, 2 CPUs and 4G memory. Check yourself: network mode, pids limit, read-only root, and whether the Docker socket is mounted.
- **Image:** `.ai/claude-code/Dockerfile` (and the generator that writes it in `dtl.py`).
- **Claude settings:** `make_ai_claude_settings` in `dtl.py` and `.ai/claude-code/settings.json` (permissions allow/deny, model pin, MCP servers).
- **How the agent is invoked:** `cmd_ai_run` → the docker branch near `"--print"` in `dtl.py` (the exact `docker compose run` command line), `_compose_env` (env and user/UID passed in), `_sandbox_tooling_note` (text prepended to every prompt), and `_build_ai_prompt` (the workflow's wrapper text: "Do NOT push", the outcome marker). Those prepended/wrapped strings plus `CLAUDE.md` are "what the agent is told".
- **VM mode** (`make_ai_vm_compose`, `make_mcp_server_compose`) exists too: add one short section on it, but the table is for Docker mode, which the fleet uses.
- Credentials: say for each whether it is reachable from inside (the Claude OAuth token in `claude-data`, git identity env, SSH keys, `gh` token, any `.env` in the project via the workspace mount). Do NOT read any real `.env` or secret file to check; reason from the mounts and the code.

## What to build

1. `docs/sandbox-limits.md`: the table, the three radar checks, a short VM-mode section, and "Proposed follow-ups" (one line each). Quote file and function names, not line numbers (they drift).
2. `tests/test_sandbox_limits_doc.py`: generate the compose with `make_ai_docker_compose("claude", "sonnet")`, parse its volume entries, and assert each one's host side appears in the doc's table. Also assert the doc has the three radar-check headings. Use the existing test style (`tests/conftest.py`).

## Rules

- Run `ruff check . && ruff format --check .` and `pytest tests/ -q` before EVERY commit
- Do NOT push
- Do NOT change `dtl.py`, the templates or `.ai/`: this feature only documents. Fixes go in "Proposed follow-ups"
- No hostnames, real names, places or machine details in the doc; say "the host" and "the operator"
- Tick the acceptance criteria you met in `docs/DEVPLAN.md` and set Status to `In Review`
- Commit message: `feat: document what the dtl sandbox tells agents vs enforces`
