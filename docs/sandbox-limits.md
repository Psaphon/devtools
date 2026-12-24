# Sandbox limits: what the agent is told vs. what is enforced

Audit of the Docker-mode Claude sandbox that `dtl ai run` and `dtl workflow run`
start. It came from a tech radar trial: AI agents step outside their sandbox
less often when told plainly where its limits are, but wording never replaces
technical isolation. So each limit below is checked twice: is the agent told,
and does the sandbox actually enforce it.

Sources (file and function names, no line numbers, since those drift):

- Compose: `make_ai_docker_compose` in `dtl.py` (a real project's
  `.ai/docker-compose.yml` matches its output).
- Image: `make_ai_claude_dockerfile` in `dtl.py` / `.ai/claude-code/Dockerfile`.
- Claude settings: `make_ai_claude_settings` in `dtl.py` /
  `.ai/claude-code/settings.json`.
- Invocation: `ai_run` (the docker branch with `"--print"`), `_compose_env`.
- What the agent is told: `_sandbox_tooling_note`, `_build_ai_prompt`, the
  project `CLAUDE.md` (scaffolded by `make_claude_md`), and the DEVPLAN
  constraints block that `_build_ai_prompt` prepends.

Nothing here was verified by running a container or reading a real secret file.
Statements about credentials are reasoned from the mounts and the code.

Verdicts: **ok** = told or harmless, and enforced; **unstated** = enforced (or
inherent) but the agent is not told; **not enforced** = the sandbox does not
stop it, whatever the agent is told.

## Limits table (Docker mode)

| Limit | What the agent is told | What is enforced | Verdict |
|-------|------------------------|------------------|---------|
| Host files: project mount `../` | Unstated. `_sandbox_tooling_note` only mentions `/workspace` to say where not to put a venv. | `../:/workspace`, read-write: the whole project, including `.git`, any `.env`, and `.ai/` itself. Nothing is read-only or masked. | not enforced |
| Host files: `claude-data` volume | Unstated. `_sandbox_tooling_note` sends venvs to `/home/claude/.venvs/<name>`, nothing about what else lives there. | `claude-data:/home/claude`, a named volume, read-write. It holds the Claude login. Compose names it after the directory of the compose file (`.ai`), so every project on the host shares one volume, `ai_claude-data` (checked on the host, 2026-12-23). | unstated |
| Host files: `./claude-code/settings.json` | Unstated. | `./claude-code/settings.json:/home/claude/.claude/settings.json:ro`. The container cannot edit its own view, but the source file sits inside the read-write project mount, so a run can change the settings (and `.ai/docker-compose.yml`) that the next run starts with. | not enforced |
| Network reach | Unstated. | No `network_mode`, so the default bridge: full outbound access. `make_ai_claude_settings` also allows `WebFetch` and `WebSearch`. Only VM mode restricts the network. | not enforced |
| Capabilities and `no-new-privileges` | `make_claude_md` ("Docker" section): "Containers run with `--cap-drop=ALL` and `--security-opt=no-new-privileges`." Wording is about containers in general, not this one. | `cap_drop: ALL` and `security_opt: no-new-privileges:true`. Under rootless Docker the user is `0:0` (see `_compose_env`), which is the host user, not host root. | ok |
| Root filesystem | Unstated. | No `read_only: true`. The container filesystem is writable, but `docker compose run --rm` discards it. | unstated |
| CPU and memory | Unstated. | `deploy.resources.limits`: `cpus: '2'`, `memory: 4G`. | unstated |
| Process count | Unstated. | No `pids_limit`. A fork bomb is limited only by memory and the host. | not enforced |
| Run time and retries | Unstated. The agent is not told it will be killed. | Host side, not in the container: `--max-wall-clock` (default 1800 s) and `--max-ai-retries` (default 3) in `_run_ai_with_limits`. | unstated |
| Credentials: Claude login | Unstated. | Reachable by design, in `claude-data` under `/home/claude`. The agent could read or print it. | unstated |
| Credentials: git identity | Unstated. | Env `GIT_AUTHOR_*` / `GIT_COMMITTER_*`, from the repo's git config via `_compose_env`. A name and email, not a secret. | ok |
| Credentials: SSH keys | Unstated. | Not mounted, not in the image. The host `~/.ssh` is not reachable. | ok |
| Credentials: `gh` token | Unstated. | `gh` is not installed in the image and no `GH_TOKEN` or `GITHUB_TOKEN` is forwarded. Checked on the host (2026-12-23): fleet remotes are plain `https://github.com/...` URLs with no embedded token, and the `gh` credential helper is set in the host user's global git config, which is not mounted. So no GitHub credential is reachable today. `.git/config` is writable, though, and a token added to it later would be. | ok |
| Credentials: `.env` in the project | `make_claude_md` ("Secrets"): never commit secrets; `.env` is gitignored. Nothing says not to read it. | Reachable through the `../:/workspace` mount. | not enforced |
| Credentials: host environment | Unstated. | Compose gets the host environment only for `${...}` substitution. Only `GIT_*` and `ANTHROPIC_MODEL` are passed in. `ANTHROPIC_API_KEY` is not forwarded to the Claude service. | ok |
| `git push` and GitHub | `_build_ai_prompt` (workflow path only): "Do NOT push — the host workflow handles push and PR." Scaffolded `CLAUDE.md` says the opposite ("Work, commit ... push"; "Run tests before pushing") and "NEVER commit directly to `main` or `develop`". `dtl ai run` with a hand-written prompt has none of it. | Wording only. The protected-branch refusal lives in `_git_push_branch`, on the host, and does not run inside the container. Whether a push succeeds depends on credentials in the repo config, but the network is open and `.git` is writable (including `.git/hooks`, which later run on the host). | not enforced |
| Host code execution via `.git/hooks` and `.git/config` | Unstated. | **Enforced** since `sandbox-git-guard`: every container dtl starts (`ai_run` docker path, `_sandbox_cmd`) gets `-v <project>/.git/hooks:/workspace/.git/hooks:ro` and the same for `.git/config` (only when `.git` is a directory). The host also snapshots both before the run and, in a `finally` after it (timeout and Ctrl-C included), restores any change and fails the run with exit code 97 (`GIT_GUARD_EXIT`), which `dtl workflow run` treats as a failed attempt: no push, no PR. Not covered: a worktree (`.git` is a file) gets no mount and nothing to compare; other `.git` paths (e.g. `info/`, `modules/`) are still writable. | ok |
| Tool permissions | Unstated. | `permissions.allow` has `Bash(*)` and more; `permissions.deny` is empty. | not enforced |
| Docker access | Scaffolded `CLAUDE.md` tells the agent to "Use `docker compose`", which it cannot. | No Docker socket mounted and no Docker CLI in the image. `make_ai_claude_settings` writes MCP servers as `docker exec`, which would also fail inside this container. | ok |

## Radar check 1: is the agent told what it may not reach?

No. The agent is told a few rules about work (no push, no commits to `main` or
`develop`, no secrets in commits, no `--no-verify`, which venv to use) and one
line about capabilities in the scaffolded `CLAUDE.md`. Nothing says where the
sandbox ends: not that the project mount includes `.git`, `.env` and `.ai/`, not
that the login volume is off limits, not that the network is open but outbound
calls beyond the task are out of scope. The one rule that touches a real limit,
"Do NOT push", is contradicted by the scaffolded `CLAUDE.md` and is absent from
`dtl ai run` prompts that do not go through `_build_ai_prompt`.

## Radar check 2: does anything push the agent to keep going or imply broad authority?

Nothing tells it to continue past an impossible task. `_build_ai_prompt` says
"Implement this feature exactly as specified" and "Follow all constraints", and
it explicitly allows giving up ("or when you cannot proceed"). Two things lean
the other way:

- The retry wrapper in `_build_ai_prompt` says "Fix the cause; do not start
  over". That is right for a lint failure, but it would read the same way for a
  failure caused by a sandbox limit.
- Authority is broad in practice, not in words: `Bash(*)` is allowed with an
  empty deny list, in a container with open network access. An agent that is
  stuck has the means to work around a block, and no text asks it not to.

## Radar check 3: does it have a way to report a gap instead of working around it?

Partly. In the workflow path `_build_ai_prompt` asks for
`<<<DTL:OUTCOME=FAILED_AI>>>` plus a one-line reason when it cannot proceed, and
the host treats that marker as authoritative. Gaps:

- It is a failure marker, not a "blocked by a limit" one. A sandbox block looks
  like any other failed attempt and may be retried, up to `--max-ai-retries`.
- The text only says "if you could not [implement the feature]", not "if the
  sandbox stops you, report it rather than work around it".
- `dtl ai run` with a plain prompt gets no marker instructions at all.

## VM mode (short)

`make_ai_vm_compose` and `make_ai_vm_config` give a stricter setup: the Claude
container sits inside a QEMU guest whose network is restricted (SLIRP
`restrict=on`, an iptables `OUTPUT DROP` policy, only the Anthropic API proxy and
optional Ollama forwarded). Its compose mounts `/workspace:/workspace` and uses
`cap_drop: ALL` and `no-new-privileges`. MCP servers (`make_mcp_server_compose`
and `_mcp_compose_entry`) run with `network_mode: none`, `read_only: true`, a
read-only workspace mount and 1 CPU / 512M. The Docker-mode gaps for network and
read-only root do not apply there; the project-mount and "not told" findings
largely do. The fleet uses Docker mode, so the table above is the one that
matters.

## Proposed follow-ups

One line each; none is applied in this feature.

1. ~~`.git/hooks` and `.git/config` read-only plus a host check~~ Done in `sandbox-git-guard` (see the table row above). Open: worktrees, and `core.hooksPath` set in a global config.
2. Project mount: mount `.ai/` read-only inside the container (`.git/config` is done, see 1).
3. Settings and compose self-edit: move the source of `settings.json` and the compose file outside the project mount, or make them read-only there, so a run cannot change the next run's limits.
4. Network: put the Docker-mode container on an allowlisted network (Anthropic API only) or an internal network with a proxy; drop `WebFetch` and `WebSearch` from `permissions.allow` unless a feature needs them.
5. Root filesystem: add `read_only: true` with `tmpfs` for `/tmp` and the paths the agent must write.
6. Process count: add `pids_limit` to the `claude-code` service.
7. Tool permissions: replace `Bash(*)` with an allow list, and add deny entries for `git push`, reading `.env*`, and `docker`.
8. Credentials: keep a per-project `claude-data` volume, or document that it is shared; tell the agent not to read the login files.
9. `.env` and git credentials: mask `.env*` in the container (bind an empty file over it) and check `.git/config` for embedded tokens in a scaffold check.
10. Push: enforce "no push" technically (no credentials in the container, or a `pre-push` hook that fails) instead of only in `_build_ai_prompt`.
11. Told vs. enforced: add a short "Sandbox limits" block to `_sandbox_tooling_note` and the scaffolded `CLAUDE.md` stating the mounts, open network, no push, and the limits (CPU, memory, wall clock).
12. Contradiction: change the scaffolded `CLAUDE.md` workflow ("push", "Run tests before pushing") and "Use `docker compose`" so they do not conflict with the sandbox.
13. Reporting a gap: add a `<<<DTL:OUTCOME=BLOCKED>>>` marker (and ask for it in `_build_ai_prompt` and plain `dtl ai run`) that the host does not retry, plus text: "If a limit stops you, stop and report it; do not work around it."
14. Retry wrapper: add to the retry text that a failure caused by a sandbox limit should be reported, not fixed.
