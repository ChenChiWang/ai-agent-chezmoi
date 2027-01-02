**English** | [繁體中文](./README.zh-TW.md)

# Claude Code + Codex + Antigravity CLI configuration sync (chezmoi)

Keep the **portable parts** of your Claude Code, Codex and Antigravity CLI (`agy`)
configuration (global instructions, skills, settings) in one chezmoi source, sync it to
every machine you use, and let the agents themselves **sync safely at the start and end
of work**: pull before starting, publish only after you approve. Full sync runs on macOS,
Linux, Windows through WSL and native Windows through Git Bash; a
Windows host can also just follow the shared rules. See [Platforms](#platforms).
Antigravity CLI (`agy`) support is new and has run on one native Windows machine, where
it received instructions and skills but could not run the sync checks; Gemini CLI is not
supported.

## Let an agent bring a machine up (recommended)

Whether it is your very first machine or one more, open Claude Code or Codex and say
one sentence:

> Clone `https://github.com/ChenChiWang/ai-agent-chezmoi`, then follow `setup/AGENT-SETUP.md` to bring this machine up.

**The agent does**: asks whether it joins an existing private repository or creates
the first one, then the read-only preflight (`setup/preflight.sh`), proposes install
commands for missing tools and runs them after your confirmation, installs the pinned
Gitleaks and verifies the official SHA-256, verifies the GitHub host fingerprint,
creates or joins the chezmoi source and summarizes the diff, derives the parameter
file, runs the post-deployment `doctor`, and the first `status` and `check`.

**Only you**: paste the SSH public key into GitHub, provide an empty private
repository on the first machine, run any step that needs sudo (for example upgrading
Git on Ubuntu 24.04, or creating a normal user in WSL), decide whether existing
settings are overwritten or merged, choose `writer` and `auto_in` (see the parameter
file below), and approve every push including the first one. The agent never uses
sudo, never widens its sandbox and never approves on your behalf.

What the first machine adds: [First machine](#first-machine-no-private-repository-yet).
The manual procedure and the result table are in [`docs/new-machine.md`](./docs/new-machine.md)
(Traditional Chinese).

## What it does

One source renders the configuration of each enabled agent (selected by `profile`):

| Source (`.chezmoitemplates/ai/`) | Rendered to |
|---|---|
| `shared/instructions.md` + `adapters/claude.md` | `~/.claude/CLAUDE.md` |
| `shared/instructions.md` + `adapters/codex.md` | `~/.codex/AGENTS.md` |
| `shared/instructions.md` + `adapters/agy.md` (via [`examples/agy/`](./examples/agy/)) | `~/.gemini/GEMINI.md` |
| `shared/skills/<name>/SKILL.md` | `~/.claude/skills/<name>/`, `~/.agents/skills/<name>/` and `~/.gemini/skills/<name>/` |
| `shared/scripts/` (sync engine, secret scanner) | `~/.config/ai-agent/bin/` |
| `dot_claude/settings.json` | `~/.claude/settings.json` |

**Never synced**: `~/.claude.json`, `.credentials.json`, `settings.local.json`,
`~/.codex/auth.json`, `~/.gemini/antigravity-cli/`, `~/.gemini/config/`,
`~/.gemini/settings.json`, `~/.gemini/oauth_creds.json`, sessions / history / cache /
plugins, and any `*.key`, `*.pem`, `*.token`. Full lists in
[`examples/chezmoi/.chezmoiignore`](./examples/chezmoi/.chezmoiignore) and
[`examples/agy/.chezmoiignore`](./examples/agy/.chezmoiignore). Credentials and MCP
tokens are configured per machine.

**MCP servers are not synced either.** Only a server's definition is portable: its
executable, tokens and OAuth state have to exist on each machine anyway, and each
product keeps user-level definitions in files it rewrites itself (`~/.claude.json`,
`~/.codex/config.toml`, `~/.gemini/antigravity-cli/`, `~/.gemini/config/`), which a
rendered source cannot own. Keep a short list in your
private `shared/instructions.md` instead: the servers you expect, how to install each
one, and the names (never the values) of the environment variables it needs. An agent
can then add a server on the machine or project that needs it. This is an instruction
the agent follows, not a check the engine enforces. Connectors configured on a
claude.ai account and a project's own `.mcp.json` are not local user configuration, so
there is nothing here to sync for them.

**Three agent checkpoints** (written into the shared instructions, followed by every enabled agent):

1. **Start of work**: in the first turn of every session run `status` and `check`;
   if behind, build a plan and apply it (the remote is really probed once per day).
2. **Recording**: a preference or rule confirmed as durable is written into the source
   and reported as "recorded locally".
3. **End of work**: if the source changed, build a push plan; commit and push **only
   after you approve**.

**Safety**: Gitleaks scan before every write; `in` and `push` go through a reviewable
plan; `writer` decides which agent may publish; a plan is bound to the source state
and is rebuilt when that changes; the engine never runs stash, reset, rebase or a
force push. Deployed files are `644`/`755` or stricter: a group- or world-writable
file is listed in the plan and tightened. Only the read-only sync commands are
pre-allowed, so `in` and `push` always go through Claude Code's permission prompt.

## Platforms

| Platform | What works | Evidence |
|---|---|---|
| macOS | full sync: bring-up, checkpoints, recording and publishing | real machines; CI `macos-15` |
| Linux | full sync | CI `ubuntu-24.04` runs every test; the only real bring-up so far is inside WSL |
| Windows through WSL2 | full sync, with Claude Code running inside WSL (the CLI, or the VS Code extension in a WSL window) | one real bring-up on WSL2 Ubuntu 24.04 with the `claude` profile; VS Code WSL mode verified; CI `windows-2025 (WSL2 Ubuntu 24.04)` under umask `002`; Codex unverified |
| Native Windows | full sync through Git Bash, the shell Claude Code uses on Windows: bring-up, checkpoints, recording and publishing with the same commands. The follower mode (`setup/windows-follow.ps1`: preview, Gitleaks scan, then apply exactly what you saw) stays for a host that should only receive the rules | one real Windows 11 machine with Claude Code as writer: bring-up against a private source, an incoming engine update and a published change that macOS and WSL received with contents and executable bits intact; Codex and `agy` unverified as writer; CI `windows-2025 (native engine)` and `windows-2025 (native follower)` |

Native Windows runs the engine through Git Bash since 2026-10-09: ownership and
permissions are ACLs, redirections include junctions, and there are no mode bits (see the
platform layer in [`docs/sync-v2.md`](./docs/sync-v2.md)). The native engine CI job has
to pass since 2027-01-02. That job runs the engine end to end, `test-scanner.py` and
`test-write.py`; `test-layout.py`, `test-migration.py`, `test-offline-status.py` and the
shell tests run on POSIX only. The Windows guide is
[`docs/wsl.md`](./docs/wsl.md) (Traditional Chinese): WSL bring-up, VS Code, the native
follower in section 7 and the native full sync in section 8.

## Requirements

| Item | Requirement |
|---|---|
| Operating system | macOS, Linux, Windows through WSL2, or native Windows through Git Bash for full sync; a native Windows host can also follow only (see [Platforms](#platforms)) |
| Git | 2.45 or newer (`--no-lazy-fetch` support) |
| chezmoi | 2.71 series tested; the machine-local `~/.config/chezmoi/chezmoi.toml` sets `umask = 0o022` (bring-up does this) so deployed modes do not follow the shell umask |
| Python | 3.9 or newer, standard library only |
| Gitleaks | **exactly 8.30.1** (`setup/install-gitleaks.sh`, or `setup/install-gitleaks.ps1` on native Windows, installs the pinned build into `~/.local/bin` and checks the official SHA-256) |
| SSH | a key that can reach the private repository, host already in `known_hosts`; HTTPS with credentials is not supported |

## Parameter file `~/.config/ai-agent/sync.local.json`

One per machine, never synced, mode 600. Agents do not create it on their own; only
during the bring-up, with values you confirmed.

```json
{
  "source": "/Users/you/.local/share/chezmoi",
  "destination": "/Users/you",
  "profile": "claude-codex",
  "remote": "ssh://git@github.com/OWNER/dotfiles.git",
  "branch": "main",
  "plan_dir": "/Users/you/.local/state/ai-agent/plans",
  "author_name": "you",
  "author_email": "you@example.com",
  "writer": "claude",
  "auto_in": false
}
```

**`writer`: which agent may apply and publish**

| Value | Meaning | Fits |
|---|---|---|
| `"claude"`, `"codex"` or `"agy"` | only that agent runs `in` / `push`; the others record and report what is pending | one primary agent (recommended start) |
| `["claude", "codex"]` (or any subset of `claude`, `codex`, `agy`) | those agents may; a plan built after another agent pushed is simply rebuilt | several agents used equally |
| `"any"` or omitted | no role check | a machine with a single agent |
| `"none"` | agents never publish; you run `push` yourself without `--agent` | publishing always done by a human |

**`auto_in`: apply incoming shared text without asking** (instructions, skills and
adapters only; scripts, settings and metadata still need manual approval). Turn it on
only if you are the sole pusher to your private remote: anyone who can push there
could otherwise change your agents' instructions on every machine.

Other fields: `profile` is `claude`, `codex`, `claude-codex`, `agy`, `claude-agy`,
`codex-agy` or `claude-codex-agy` (`repository_profile` may be any superset of `profile`
when a repository holds more products than this machine deploys); `plan_dir` must be
outside the source and outside `.claude`, `.codex`, `.agents`, `.gemini` and
`.config/ai-agent`; `remote` is `ssh://` or `git@host:path`. Codex runs in a sandbox
without network or HOME writes by default, so its `check` returns `CHECK_SKIPPED`; make
Claude the writer instead of widening the sandbox. On the one native
Windows 11 machine tested with Antigravity CLI (`agy`) 1.6.7, its sandbox prevented the
engine from starting and the agent reported that the check could not run; see
[Enabling agy](./docs/sync-v2.md#enabling-agy) for what was verified and for adding it to
an existing source.

## Day to day

Normally you type nothing: the agents run the checkpoints at the start and end of
work. When you need the commands yourself:

```sh
# offline: changes or drift between source and HOME
sh ~/.config/ai-agent/bin/sync.sh status --config ~/.config/ai-agent/sync.local.json
# new commits on the remote? (cached once a day, --force re-probes)
sh ~/.config/ai-agent/bin/sync.sh check  --config ~/.config/ai-agent/sync.local.json --agent claude
# read-only post-deployment self-check, one OK/WARN/FAIL line per check
sh ~/.config/ai-agent/bin/sync.sh doctor --config ~/.config/ai-agent/sync.local.json
# pull: build an incoming plan (prints PLAN_ID), review, apply
sh ~/.config/ai-agent/bin/sync.sh plan --operation in --config ~/.config/ai-agent/sync.local.json --agent claude
sh ~/.config/ai-agent/bin/sync.sh in --config ~/.config/ai-agent/sync.local.json --agent claude --approve PLAN_ID
# publish: build a push plan, review, push
sh ~/.config/ai-agent/bin/sync.sh plan --operation push --config ~/.config/ai-agent/sync.local.json --agent claude --message "docs: ..."
sh ~/.config/ai-agent/bin/sync.sh push --config ~/.config/ai-agent/sync.local.json --agent claude --approve PLAN_ID
```

Do not run `git status` on the source between `plan` and `in` / `push`; the plan
would return `BLOCKED_STALE_PLAN` and need rebuilding. Every result code and what to
do about it is in [`docs/new-machine.md`, section 7](./docs/new-machine.md).

Interactive Claude Code asks before each `sync.sh` run unless `permissions.allow` in
`settings.json` pre-allows it. The [example settings](./examples/chezmoi/dot_claude/settings.json)
pre-allow only the read-only subcommands (`Bash(sh ~/.config/ai-agent/bin/sync.sh status:*)`, `check:*`, `doctor:*` and `plan:*`),
so the start checkpoint runs without a prompt while `in` and `push` always ask. Do not
use the broad `sync.sh:*` form: it lets writes and publication run unprompted, and
`doctor` warns about it.

On **native Windows** the same sentence works through Git Bash (details in
[`docs/wsl.md`](./docs/wsl.md), section 8). A host that should only receive the shared
rules can instead follow them into `~/.claude` in two steps (section 7):

```powershell
powershell -ExecutionPolicy Bypass -File setup\windows-follow.ps1                 # preview: changes nothing
powershell -ExecutionPolicy Bypass -File setup\windows-follow.ps1 -Apply -Expect <REMOTE_HEAD>
```

On a follower host never run a plain `chezmoi apply` or `chezmoi update`: it would deploy
the engine, which is what the full sync wants and the follower refuses.

## First machine (no private repository yet)

The same sentence works: the agent takes path **4B** of `setup/AGENT-SETUP.md`. It
creates your private source at `~/.local/share/chezmoi` from
[`examples/chezmoi/`](./examples/chezmoi/), merges your existing `~/.claude/CLAUDE.md`
and `settings.json` into it (every step shown and confirmed first), applies, scans,
makes the baseline commit and, after your approval, pushes to the **empty private
repository** you provide. Every later machine uses the normal path.

The skill set is the source's own: every directory with a `SKILL.md` under
`shared/skills/`, plus one one-line wrapper per agent the source serves. Adding or removing a skill is a change
to the source like any other, published and received through an approved plan (see
[skill set](./docs/sync-v2.md#skill-set)). Known limits: a skill is a single `SKILL.md`,
so skills with extra files stay unmanaged; legacy v1 users who want a conversion with
rollback should read [migration readiness](./docs/history/migration-readiness.md).

**Never** run `chezmoi init --apply` against this public repository, and never copy
it over an existing agent configuration.

## Documentation map

| Document | Content |
|---|---|
| [`AGENTS.md`](./AGENTS.md) | working in this repository: what belongs here, the GitHub workflow, tests; `CLAUDE.md` imports it |
| [`setup/AGENT-SETUP.md`](./setup/AGENT-SETUP.md) | bring-up manual for an agent; each step marked "you do" or "ask the user" |
| [`docs/new-machine.md`](./docs/new-machine.md) | bring-up and acceptance guide for humans, result-code table, cross-machine end-to-end test (zh-TW) |
| [`docs/wsl.md`](./docs/wsl.md) | Windows: WSL bring-up, VS Code in WSL mode, the native follower, the native full sync, known limits, verification record (zh-TW) |
| [`docs/sync-v2.md`](./docs/sync-v2.md) | engine contract: profiles, parameter file, roles, plans, locks, recovery, enabling `agy` |
| [`examples/agy/`](./examples/agy/README.md) | reference overlay for Antigravity CLI (`agy`), applied via `migration --mode enable-agy` (not a standalone source) |
| [`docs/secret-scanner.md`](./docs/secret-scanner.md) | scanner contract and tests |
| [`docs/production-layout.md`](./docs/production-layout.md) | safety boundaries when the source lives under HOME |
| [`docs/architecture-adjustment-plan.md`](./docs/architecture-adjustment-plan.md) | 2026-09-26 architecture adjustment plan and execution record (zh-TW) |
| [`docs/implementation-status.md`](./docs/implementation-status.md) | current state and open items |
| [`docs/history/`](./docs/history/) | completed migration procedure and phase records |
| [`archive/`](./archive/README.md) | unmaintained bootstrap / launcher / guardian research; **do not install** |

## Tests

```sh
sh tests/test-render.sh && sh tests/test-status.sh && sh tests/test-status-golden.sh && sh tests/test-preflight.sh
python3 tests/test-write.py && python3 tests/test-layout.py
python3 tests/test-migration.py && python3 tests/test-offline-status.py
python3 tests/test-scanner.py                    # needs the real Gitleaks 8.30.1
sh tests/session-acceptance.sh claude|codex      # fresh-session acceptance against a real model; billed, manual
```

Commits and pushes happen only in temporary local fixtures; the tests never touch
your private repository. CI ([`.github/workflows/tests.yml`](./.github/workflows/tests.yml)) runs
all of them except `session-acceptance.sh` on Ubuntu 24.04, macOS 15 and WSL2 Ubuntu 24.04, plus
the native Windows follower end-to-end test (`.github/ci/test-windows-follow.ps1`) and the
native engine end-to-end test
(`.github/ci/test-windows-engine.py`: a full `plan`/`push`/`in` loop against a fixture),
`tests/test-scanner.py` and `tests/test-write.py` natively.

## Legacy v1

[`chezmoi-claude-setup.md`](./chezmoi-claude-setup.md) (Traditional Chinese) and
[`examples/dotfiles-sync/`](./examples/dotfiles-sync/) are the first version, which
synced `~/.claude` only: `in` / `status` / `push` wrap `chezmoi update`, `re-add` and
git push directly, and were designed with Windows Git Bash in mind. They stay for
existing users, but v1 `status` modifies the source
and index, prints the diff before scanning, and its `push` does not enforce a scan.
New users should start with v2.

## Security notes

- No token, API key or credential may ever enter the repository. v2 scans before
  every write, but ignore rules and scanning are defense in depth, not a guarantee.
- Keep your own sync repository **private**. This project is a public template and
  engine and contains no personal secrets.

## License

[MIT](./LICENSE)
