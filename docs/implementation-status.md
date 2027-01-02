# Implementation status

Current state only. Older round-by-round records are archived in
[history/implementation-status-2026-09-25.md](history/implementation-status-2026-09-25.md).

## 2027-01-02 — native Windows is a supported platform

Tracking issue #15 (W7, text part). Full sync on native Windows through Git Bash is no
longer called experimental in the READMEs, `docs/wsl.md`, `docs/new-machine.md`,
`setup/AGENT-SETUP.md` and the `platform` line of `setup/preflight.sh`, which now reads
`native Windows (...) through Git Bash (docs/wsl.md section 8)`. The evidence is one
Windows 11 machine with Claude Code as writer and a real private source: the bring-up of
2026-10-12, and on 2027-01-02 an incoming engine update, a published change to the shared
instructions, and the receipt of that change on macOS and in WSL with `status`
`NO_CHANGES` and the three `.py` files still `100755` (the verification record in
`docs/wsl.md`). Not verified: Codex and `agy` as `writer` on native Windows. The native
CI job runs the engine end to end, `test-scanner.py` and `test-write.py`;
`test-layout.py`, `test-migration.py`, `test-offline-status.py` and the shell tests run on
POSIX only.

## 2027-01-02 — the native engine CI job has to pass

Tracking issue #15 (W7, CI part). The job `windows-2025 (native engine)` no longer has
`continue-on-error` and lost `experimental` in its name. Its record: four failures, all on
2026-10-09 on the two branches that built the job and the native tests, and 44 passes in a
row since then, through 2027-01-02 (the last 60 runs of the workflow). It takes 15 to 22
minutes, the longest job. The maintainer added it to the required checks of `main` (the
ruleset) on the same day, so a pull request needs it to merge.

## 2027-01-02 — `status` starts fewer Git processes

Tracking issue #68 (first part). `status` read the index entry, the index blob, the `HEAD`
blob and the hash of the working file with one Git process each, per file. It now reads
all index entries with one `ls-files`, all index blobs with one `cat-file --batch`, reuses
a blob it already read when `HEAD` holds the same one, asks each `ls-tree` question once,
and hashes working files in process. Whatever a batch cannot answer (a conflict, a path
that is a directory in the index, a missing or non-blob object, a failed batch) goes
through the per-file call as before, so results and error labels are unchanged. On one
macOS machine with three products: 349 child processes and 3.1 s before, 99 and 1.5 s
after (one measurement each). Still per file: `ls-tree` (59 calls; three tests replace
`git` with a stub keyed on that call's argument positions) and `chezmoi cat` (34).
`Engine.history()` is untouched.

Second part: `plan`, `in` and `push` walk the commits between two revisions and read the
tree and the mapped blobs of each. The tree of a commit named by its full object id, and
a blob that passed the size check, are now read once per run. With five commits on the
test fixture: `plan --operation in` 577 Git processes and 5.2 s before, 169 and 2.1 s
after; `plan --operation push` 509 and 4.7 s before, 165 and 2.1 s after (one measurement
each). Console output and the plan documents are the same. The number of scans is
unchanged: three per commit.

## 2027-01-02 — the Windows follower applies what it scanned

Tracking issue #69. `setup/windows-follow.ps1` scanned an export of the remote revision
but ran `chezmoi diff` and `chezmoi apply` on the source checkout. A file that changed in
the source after the cleanliness check, or a file Git ignores, could reach `~/.claude`
without having been scanned. Diff, apply and the final comparison now read the export,
and the final check also requires the source `HEAD` to be the previewed revision. The
follower test covers an ignored file and an edit made while the scan runs.

## 2027-01-01 — unused code removed, two duplicated rules merged

Tracking issue #61. No behaviour changes; with the template's content, console output,
plan documents and `status` output are unchanged.

- **Removed**: `Status.skill_paths()` in `sync-write.py`, and four command-line entries
  of `scan-secrets.py` that only the shell `status` used before it moved into Python
  (#35): `--validate-layout`, `--schema`, `--retired` and `--validate-shared`. Nothing
  in the engine, `setup/`, the tests or the documents called them. `--wrapper`,
  `--make-private` and `--display-report` stay.
- **`--config` removed afterwards**: it printed one field of the parameter file for the
  shell entry, which no longer reads it. One test called it; that assertion now checks
  `load_config` directly.
- **One definition each**: the conversion of an scp-style remote to `ssh://` was written
  three times (`Engine.remote_url`, `remote_identity`, `doctor`) and is now `ssh_url()`;
  the isolated environment for Git child processes was written four times (`Engine`,
  `local_head`, `Status`, `doctor`) and is now `git_environment()`. A test pins that
  the cache identity of `check` and the remote recorded in a plan agree.

## 2027-01-01 — five engine edge cases from a review

Tracking issue #59. Found by reading `main` at `21da077`; each has a test that fails
there. With the template's content, console output, plan documents and `status` output
are unchanged.

- **Conversion and archived coordination metadata**: `sync-migrate.py` took the source
  lock and ran with an `ai-agent-cohort*` or `ai-agent-launch-readers` entry present,
  although [sync-v2](sync-v2.md#archived-coordination-metadata) says every command
  refuses. `plan`, `apply`, `verify` and `rollback` now refuse with
  `BLOCKED_UNSUPPORTED_COORDINATION` before the lock, through the same function as the
  other commands.
- **Plan lookup**: `--approve PLAN_ID` read the first 1000 files of `plan_dir` in name
  order. Plans are never removed and `sync-plan-in-*` sorts before `sync-plan-push-*`,
  so a new plan could become `PLAN_NOT_FOUND` right after it was written. The lookup now
  reads the plans of the requested operation, newest first, and skips an entry it cannot
  read. Plans are still not removed.
- **`doctor` and the SSH port**: for `ssh://git@host:2222/...` the `known_hosts` lookup
  and the probe used the default port. They now use `[host]:port` and `-p`; a remote
  without a port, or with port 22, runs the same commands as before.
- **Unparseable plan**: a plan file that is not JSON returned `IO_ERROR` (exit 70); it
  now returns `INVALID_PLAN` (exit 65) as the contract says.
- **Corrupt check cache**: a `last-check.json` that is not JSON made every `check` fail
  with `IO_ERROR` until `--force` was given; it is now treated as no cache and replaced.

## 2027-01-01 — boundaries, the check cache and three write paths

Tracking issues #55 and #56, from the same review as #59 and #61.

- **Windows ACLs** (#55): `parse_sddl` read a NULL DACL (`D:NO_ACCESS_CONTROL`, full
  access for everyone) as an empty list of entries, so such a file counted as private.
  The `O:` and `D:` sections are now anchored and only the flags `P`, `AR` and `AI` are
  accepted; anything else is refused.
- **Check cache** (#55): `last-check.json` also records the branch and a digest of the
  remote, and `CHECKED_TODAY` is returned only while the local `HEAD`, the branch and
  the remote still match. After an `in`, a `push` or a local commit the next `check`
  asks the remote again.
- **`plan_dir` boundary** (#55): `check`, `plan` and `doctor` refuse a `plan_dir` that
  is a symlink or lies inside the source or a deployment region, before creating or
  reading anything there. A `plan_dir` that is itself a symlink used to be followed.
- **Unrelated histories** (#55): `check` reports `DIVERGED` and `plan` reports
  `BLOCKED_NON_FAST_FORWARD` instead of `GIT_ERROR`.
- **`doctor`** (#55): reads `settings.json` as UTF-8 and warns about a migration
  journal or an archived coordination marker in the source.
- **Concurrent edit during backup** (#56): a transaction compares each backup with the
  approved snapshot and stops with `BLOCKED_STALE_PLAN` on a difference; rollback
  restores only the files it had started to write.
- **Committed skill removal** (#56): when outgoing commits removed a skill by hand, the
  push plan lists the deployed files of that skill and removes them, provided they still
  equal what the published revision rendered.
- **Replacement at the skill limit** (#56): with 64 skills, replacing one no longer
  fails on the union of the two sets.

## 2027-01-01 — `agy` on a real machine, and the agent text

Tracking issue #50 (phases 3 and 4).

- **Phase 4 — real machine**: one native Windows 11 machine published the new engine,
  ran `enable-agy` to `claude-codex-agy` and published the conversion. A fresh `agy`
  session loaded the instructions and every skill and started the checkpoint with
  `--agent agy`; the checkpoint cannot run inside the CLI's sandbox there (no MSYS
  shell, no read access to the engine directory). A rehearsal of an old-engine machine
  that finds both commits on the remote confirmed the refusal and the recovery. Details
  and what was not run: "Enabling agy" in [sync-v2.md](sync-v2.md#enabling-agy).
- **Phase 3 — agent text**: `SKILL.md` names `--agent agy`, the `agy` profiles, the
  `dot_gemini` wrapper and `.gemini` as a region `plan_dir` must avoid, says that a
  product is added only by the reviewed conversion, and tells an agent whose
  execution environment prevents the command from starting to report that in one line
  and continue, without overriding the rules for engine results, missing dependencies
  or a missing parameter file. The
  shared instructions list `agy` as an `--agent` value. `setup/AGENT-SETUP.md` states
  that bring-up does not set up `agy`. The shared instructions no longer say that native
  Windows cannot run the engine.

## 2027-01-01 — Antigravity CLI (`agy`) engine support, reference overlay and `enable-agy` conversion

Tracking issue #50 (phases 1 and 2). At the time of these two phases `agy` support was
fixture-tested only; the entry above records the first real machine.

- **Phase 1 — engine and profiles**: `scan-secrets.py` and `sync-write.py` now map `agy`
  as a third product (`adapters/agy.md`, `dot_gemini/GEMINI.md.tmpl`,
  `dot_gemini/skills/<name>/SKILL.md.tmpl` rendered to `.gemini/GEMINI.md` and
  `.gemini/skills/<name>/SKILL.md`) with four new profiles (`agy`, `claude-agy`,
  `codex-agy`, `claude-codex-agy`), `--agent agy` / `writer` support and `.gemini` as a
  reserved deployment region. `claude`, `codex` and `claude-codex` mappings and outputs
  are unchanged.
- **Phase 2 — `examples/agy/` overlay and `enable-agy` conversion**: the `agy` reference
  files live in `examples/agy/` so `examples/chezmoi/` remains byte-identical.
  `sync-migrate.py --mode enable-agy` expands an existing v2 source (`claude` ->
  `claude-agy`, `codex` -> `codex-agy`, `claude-codex` -> `claude-codex-agy`), generating
  skill wrappers for any source-local skills and appending the `agy` target exclusions
  after `# agy exclusions` in `.chezmoiignore`, with full `verify` and `rollback`.
  `sync-write.py` accepts monotonically expanding subset profiles across `HEAD`, working
  tree and history so the converted source can be published through an ordinary push plan
  and received by machines that set `repository_profile` to the expanded profile while
  keeping a narrower `profile` (machines that omit `repository_profile` see
  `BLOCKED_OUT_OF_SCOPE_HISTORY`). This expands normal `push` history rules for product
  expansion only, updating the earlier statement in `docs/history/migration-readiness.md`
  (left untouched as a record). `docs/sync-v2.md` ("Enabling agy") and both READMEs
  document the upgrade order and exclusions; agent-facing updates (`SKILL.md`,
  `setup/AGENT-SETUP.md`) remain phase 3.

## 2026-10-12 — first native Windows bring-up on a real private source

- **SSH identity files** (#47): the first `check` against a real SSH remote on native
  Windows returned `NETWORK_ERROR` while `doctor` reported `ssh_auth` OK. The engine
  runs Git in an isolated child environment whose `HOME` and `USERPROFILE` point at a
  scratch directory; OpenSSH on POSIX takes the home directory from `passwd`, but the
  MSYS `ssh` of Git for Windows resolves `~` through `HOME` and found no key. The
  platform layer now lists the default identity files that exist in the user's
  `~/.ssh` on Windows (nothing on POSIX), and `GIT_SSH_COMMAND` names them with
  `IdentityFile`; the POSIX command string is unchanged.
- **Real machine**: Windows 11, path 4A against the maintainer's private source and
  GitHub remote, profile `claude-codex`, writer `claude`: `preflight` 0 fail, `doctor`
  17 ok, `status` reports only the intended source edits, `check` `UP_TO_DATE`. The
  first push from native Windows followed on 2027-01-02 (entry above). `doctor` probes
  SSH in the user's environment, so it cannot see this class of failure; probing through
  the isolated environment is a follow-up.

## 2026-10-09 — native Windows plan: W1 and W2

- **Platform layer** (#33, W2): the temporary root, symlink test, path format, owner
  and permission tests, directory `fsync`, `replace` and the child environment are one
  section of `scan-secrets.py`; see [sync-v2](sync-v2.md#platform-layer). POSIX is a
  pure refactor. Windows gets `%TEMP%`, the retries and environment variables it needs,
  and a refusal wherever an equivalent check does not exist yet. At W2 the engine did
  not run on native Windows yet: ACLs, `status` and the bring-up followed (bullets below).
- **Windows ACLs** (#38, W4a): the owner and permission tests of the platform layer are
  real on Windows, through `ctypes` and SDDL, with the strict policy of POSIX `600`/`700`
  (user, SYSTEM, Administrators only). Everything the engine creates privately gets a
  protected DACL through `icacls` with SIDs and is read back. Verified on the Windows 11
  machine: a profile file with the inherited sandbox group is not private, `make_private`
  makes it so, and `load_config` accepts it.
- **Native scanner tests** (#15 W6b): `tests/test-scanner.py` runs on native Windows (17 of
  18, one POSIX-only test skipped): fixtures take the temporary root and the child
  environment from the platform layer, shell shims get a `.cmd` wrapper run by Git Bash
  (a `git` shim cannot be intercepted that way, so the synthetic-HEAD scenario stays POSIX),
  POSIX-only assertions are guarded, and a Windows-only test uses real ACLs and a real
  junction. `tests/test-write.py` runs natively too (54 of 59; five tests that depend on
  chmod, symlinks or the `/tmp` alias are skipped with their reason): the fixture takes its
  environment from the platform layer, state keys use POSIX separators, read-only Git
  objects are unlocked before removal, and a parameter file or deployed file is loosened
  through ACLs. `doctor` accepts a local repository path as a remote on Windows. The native
  job runs both files after the engine loop; `test-layout.py`, `test-migration.py`,
  `test-offline-status.py` and the shell tests stay POSIX.
- **Native engine CI** (#15 W6a): `.github/ci/test-windows-engine.py` runs the fixture loop
  natively with 70 assertions (refusal of an open parameter file with its `icacls` hint,
  `--make-private`, `doctor`, `status`, `check`, `plan push`, `push` with the executable bits
  kept at `HEAD`, `check` `BEHIND 1`, `plan in`, `in`, a junction refused). The
  `windows-2025 (native engine)` job installs pinned chezmoi and Gitleaks; it was allowed
  to fail until 2027-01-02 (entry above). `make_private` now resets explicit
  entries before protecting a file, so a user-added grant is removed too.
- **Native Windows bring-up** (#15 W5b): no new entry point. Claude Code's Bash tool on
  Windows is Git Bash, where `preflight.sh`, `sh sync.sh` and the four pre-allowed rules
  work unchanged; `preflight.sh` accepts Git Bash instead of failing (it called the
  platform experimental until 2027-01-02, entry above),
  `scan-secrets.py --make-private` protects the parameter file and `plan_dir`, and
  `AGENT-SETUP.md`, both READMEs and `docs/wsl.md` section 8 describe the path. The
  follower script now refuses with "the engine is deployed on this host".
- **Windows mode semantics** (#15 W4c, in W5): snapshots record the expected mode where
  there are no mode bits (`HEAD` for sources, the mapping for targets), `status` takes the
  executable bit from the index, `doctor` reports the umask as not applicable and a refused
  parameter file names its `icacls` fix. POSIX reads are the same `S_IMODE` as before.
  Four more Windows findings went with it: the scratch rule allowed a source under
  `%TEMP%` (as POSIX allows `/tmp/src`), Git's top level and a local remote path are
  compared and accepted in Windows form, the isolated repository's `alternates` file is
  written as bytes (text mode wrote CRLF), and optional path options are skipped instead
  of compared with `/`. First complete loop on native Windows 11 against a fixture
  source and remote: `doctor`, `status`, `check`, `plan push`, `push` (modes at `HEAD`
  kept), `check` (`BEHIND 1`), `plan in`, `in`, `status` (`NO_CHANGES`).
- **Windows redirections and scratch area** (#39, W4b): `is_redirected` sees every reparse
  point on Windows; the scratch rule of `validate_layout` lets `%TEMP%` live under the
  profile as long as it overlaps neither the source nor a deployment region. `status`
  runs against the real private source on the Windows 11 machine without any override.
- **Status in Python** (#35, W3): `tests/test-status-golden.sh` first recorded the complete
  output and exit code of the shell `status` for 31 cases under `tests/golden/status/`;
  `--record` regenerates them. Then `status` moved into `sync-write.py` with the same
  checks in the same order, the same Git argv prefix and the same labels; `sync.sh` is a
  thin shell for every command. All 31 golden files, `test-status.sh` and
  `test-offline-status.py` are unchanged.
- **Executable bit** (#31, W1): first step of the plan, a correctness fix for every platform. The push candidate tree took `100644`/`100755` from the filesystem, so a push
from native Windows, where `stat` reports `666` for every file, would have turned the
three executable engine scripts into `100644` for every machine; on POSIX a `chmod` on
a source file was published as a change. The commit now takes each path's mode from
`HEAD` (`644` for a new path), execution sets a disagreeing source file to Git's mode
and the plan lists it. Template content leaves console output, plan documents and
`status` unchanged.

## 2026-09-27 — the skill set belongs to the source

Tracking issue #17. The set of synchronized skills was a tuple in the engine; adding a
name to it left no way through for a machine that was already online.

- **Engine** (#20): the set is read from each snapshot, one directory with a `SKILL.md`
  per skill plus its two wrappers. Snapshots can mark a file as absent, transactions
  create and remove files and roll both back, an existing target is adopted when
  identical and refused when different (`BLOCKED_TARGET_COLLISION`), history is checked
  per commit, and `auto_in` never applies a change of the set. With the six template
  names the mapping, console output, plan document and `status` output are unchanged
  (compared against the engine of `68d3ba8` in fixtures).
- **Upgrade path**: an older engine plans and applies the engine update as an ordinary
  incoming commit. The order, and the recovery of a machine that was left behind, are in
  [sync-v2](sync-v2.md#upgrading-from-an-engine-with-the-fixed-list); both were run in
  fixtures. `doctor` prints the skill set.
- **One real machine**: macOS, profile `claude-codex`. The three scripts were published
  from it through an approved push plan built by the older engine. Afterwards the new
  engine reported `NO_CHANGES`, `UP_TO_DATE` and `doctor` without a failure. No skill
  has been added or removed on a real machine yet.
- **Converter** (#24, #23): both modes read the skill set from the source, the v1
  conversion from `dot_claude/skills/` and the later Codex expansion from the shared
  skill directory. Wrappers of skills that the reference does not have come from the
  engine. Extra files, invalid names and existing Codex targets are still refused.
  `apply`, `verify` and `rollback` read the set from the approved manifest, so a skill
  added after the conversion does not invalidate its backup. Run in fixtures only.
- **Template** (#25): ships `dotfiles-sync` and nothing else. The five skills it used
  to carry were placeholders whose names came from the setup the template was first
  built from, and every new user got them deployed. The tests bring their own fixture
  skills (`tests/fixtures/skills/`), and a separate test class runs the template as a
  new user gets it. A source that already has those five skills keeps them.
- **Agent text** (#22): the `dotfiles-sync` skill and `setup/AGENT-SETUP.md` describe
  the steps. An agent may suggest adding, removing or improving a skill, and changes the
  source only after the user agrees to that suggestion.
- **MCP** (#18, #19): not synchronized, by decision. The README explains why and
  suggests a list in the private shared instructions.

## 2026-09-26/27 — platforms, CI and mode hardening

Driven by bringing a Windows 11 machine online (tracking issue #1, closed).

- **Platforms.** `preflight` fails early on native Windows (#2) and warns when WSL
  resolves a Windows-side agent CLI (#3). One real WSL2 Ubuntu 24.04 bring-up
  (`claude` profile, path 4A): `doctor` 15 ok. `docs/wsl.md` records the WSL pitfalls,
  the VS Code WSL route (the extension's bundled binary runs the start checkpoint
  first, #12) and the native Windows follower (#14).
- **CI** (#5, #14): every test except `session-acceptance.sh` on `ubuntu-24.04`,
  `macos-15` and WSL2 Ubuntu 24.04 under umask `002`, plus the native Windows
  follower end-to-end test. Actions are pinned by SHA.
- **Modes** (#6, #9, #10, #11): execution uses the same effective mode as the plan;
  modes stricter than `644`/`755` are kept, looser ones are listed in the plan
  (`mode=664->644`) and tightened; `status` and `doctor` report them; bring-up sets
  chezmoi `umask = 0o022`; migration explains a looser legacy `settings.json`.
- **Checkpoints** (#7): a machine with neither parameter file nor engine skips them
  silently; engine without parameter file is still reported as an incomplete bring-up.
- **Permissions** (#13): only `status`, `check`, `doctor` and `plan` are pre-allowed;
  `in` and `push` always prompt; `doctor` warns about the broad `sync.sh:*` rule.
- **Phase 2 hardening** (#12): `chezmoi apply --no-tty` in the agent bring-up (without
  a TTY the overwrite prompt waits forever and ignores SIGTERM), SIGHUP registered
  only where it exists, golden Darwin/Linux preflight output with shimmed tools.
- **First-launch drift** (#4): documented in `new-machine.md` and AGENT-SETUP.
- Local results: under umask `022` and `002` all eight test files pass in WSL2;
  `test-preflight.sh` passes in Git Bash; the follower test passes on native Windows.

## 2026-09-26 — architecture adjustment applied to the public tree

- Executed items A–H of the [architecture adjustment plan](architecture-adjustment-plan.md);
  see its execution record for details and deviations.
- v2 engine: `--config` parameter file, `check` command with daily cache, `auto_in`
  for shared text only, `writer` roles with `--agent`, plan paths resolved through
  directory aliases and allowed anywhere under HOME outside deployment regions,
  labelled `INVALID_PLAN`/`INVALID_CONFIG`/`PENDING_APPROVAL`/`NOT_WRITER` results.
- Shared instructions reduced to one three-sentence checkpoint rule; skill and
  adapters describe parameters, roles, `check` and restart-needed reporting.
- `bootstrap/` and its tests are archived under `archive/`; Phase 3/4 records live in
  `docs/history/`.
- Tests on this machine: test-write 40, test-layout 74, test-migration 24,
  test-offline-status 6, test-scanner 10 (real Gitleaks 8.30.1), test-render.sh and
  test-status.sh PASS.

## Deployment (2026-09-26, this machine)

- Private source updated and published through a reviewed push plan; HOME targets
  verified against the plan; deployed engine equals public `25c0792`.
- Engine fixes found during deployment: scp-style remote normalization, default SSH
  identity files, message/identity taken from the plan on in/push. All three are
  deployed; `doctor` reports the HOME engine equal to this build.

## 2026-09-26 — session acceptance and bring-up documentation

- Fresh-session start checks verified against real models on this machine with
  `tests/session-acceptance.sh`, both PASS:
  - Claude Code (`claude -p`): `status` then `check` in one call, then Glob and Read
    of the project README; 3 tool calls. `check` returned `CHECKED_TODAY` with the
    cached `UP_TO_DATE` result.
  - Codex (`codex exec`, workspace-write sandbox): `check` then `status`, then `rg`
    and `cat` of the README; 4 tool calls; no sandbox escalation requested. `check`
    returned `CHECKED_TODAY` without touching the network.
- README (both languages) restructured around the one-sentence agent bring-up;
  command examples verified against the deployed engine.
- `setup/AGENT-SETUP.md` gained path 4B: creating the private repository from
  `examples/chezmoi/` on the first machine (empty remote, merge of existing
  `CLAUDE.md`/`AGENTS.md`/`settings.json` with confirmation, apply, Gitleaks scan,
  baseline commit, first push after approval). Verified in an isolated HOME: `status`
  `NO_CHANGES`, `doctor` 39/39 sources and 21/21 targets. The closed six-skill mapping
  is documented as a known limit.

## Not done here
- The skill set: no real machine has received the engine update through an incoming
  plan yet, and none has added or removed a skill. Whether an agent that reads the new skill text follows it has not been tested with a
  real model.
- Proactive skill invocation is verified only for the start checkpoint; the recording
  and end-of-work checkpoints have no scripted acceptance yet.
- Codex 0.157.0 skill discovery was checked by binary inspection only; Codex inside
  WSL is unverified.
- `tests/session-acceptance.sh` has not been re-run since the permission rules were
  narrowed (#13).
- Linux has no real-machine bring-up outside WSL yet.
- Native Windows: Codex and `agy` are not verified as `writer`; `test-layout.py`,
  `test-migration.py`, `test-offline-status.py` and the shell tests run on POSIX only.
- `agy`: not verified as `writer`, and its sandbox is known only on native Windows
  ([sync-v2](sync-v2.md#enabling-agy)).
