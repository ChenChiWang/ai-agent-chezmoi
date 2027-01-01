# v2 approved synchronization

The public template now implements `status`, `plan`, `in`, and `push`. Migration
is paused: none of these changes installs or changes a private source, agent home,
legacy script, or session-start trigger. This engine replaces the legacy sync
operations **for an already migrated v2 profile**; it does not automatically ingest
arbitrary legacy settings, hooks, skills, or other dotfiles.

## Profiles

The engine supports three products (`claude`, `codex`, `agy`) and seven profiles (with the
one skill of the template): `claude` (21 sources / 9 targets), `codex` (18 / 7),
`claude-codex` (24 / 11), `agy` (18 / 7), `claude-agy` (24 / 11), `codex-agy` (21 / 9),
and `claude-codex-agy` (27 / 13). `--repository-profile` accepts any profile whose
products are a superset of `--profile` (for example `claude-codex` or `claude-codex-agy`)
for full-repo history/source scans with a narrower target profile. `agy` (the Antigravity
CLI) maps `.chezmoitemplates/ai/adapters/agy.md`, `dot_gemini/GEMINI.md.tmpl` ->
`.gemini/GEMINI.md`, and `dot_gemini/skills/<name>/SKILL.md.tmpl` ->
`.gemini/skills/<name>/SKILL.md`; it has no settings file or legacy script.

Each snapshot (a commit or the working tree) has a product set read from its own files
and bounded by `--repository-profile` (or `--profile` when `--repository-profile` is
omitted). Within that bound, every product must be present completely or absent
completely; a partial product is refused with `BLOCKED_LAYOUT` (exit 65). Along commit
history and from `HEAD` to the working tree the product set may stay the same or grow up
to `--repository-profile`, and may never shrink (`BLOCKED_LAYOUT`). Generated targets are
rendered only for products that are present in both `--profile` and the snapshot.
`status` applies the same rule, omitting a product only when none of its own files or
entries under its skill wrapper directory is in the working tree, the index, or `HEAD`.

The Phase 4
cohort/lease protocol (`DEFERRED_READERS`, receipts, kernel mutex) was removed from the
engine on 2026-09-26; its markers are refused (see below) and its records live in
[history](history/phase-4-blocker-repair.md).

## Design and scope

The POSIX `sync.sh` entrypoint is a thin shell that hands every command, including
the offline `status`, to the sibling `sync-write.py` (since 2026-10-09, #35; the
recorded output of `status` is in `tests/golden/status/`). Python 3.9+ standard-library
facilities provide structured snapshots, shared locks, isolated Git indexes,
atomic file replacement and recovery records. There is one shared engine for
every supported agent, and no new runtime Python package dependency.

Profiles select a closed mapping: `claude` has 21 source files / 9 targets;
`claude-codex` has 24 / 11. Always pass `--profile claude` for a Claude-only stage;
the compatibility default is dual. These counts are for the template, which ships only
`dotfiles-sync`; each further skill adds one shared source, one wrapper and one target
per agent (see [skill set](#skill-set)). Both include the
Claude-only settings. The scanner owns the mapping and wrapper schema consumed by
shell/Python engines. Normal sync still rejects missing output files or source
layout changes; the separate approved converter handles first deployment and staged
expansion. See [Phase 2.6 migration readiness](history/migration-readiness.md) for offline
baseline, conversion, local regression, rollback and later Codex expansion.

Git and target selection are explicit; the engine never calls `chezmoi source-path`.
For normal network sync, use a regular SHA-1 Git checkout with a committed v2 baseline, an existing remote
branch, and the same local/remote branch name. Linked worktrees, shallow clones,
object alternates, grafts and nonstandard repositories are rejected. Git must
support `--no-lazy-fetch` (tested with 2.55.0). Partial clones work only when needed
local objects are present; they are never repaired by lazy fetch.

`plan`, `in`, and `push` use one atomic mkdir lock at
`SOURCE/.git/ai-agent-sync.lock`, regardless of caller or path alias. Any staged
changes, unresolved Git operation, special index flags, or previous incomplete
transaction block the operation. Unrelated unstaged/untracked files are untouched.
No stash/reset/rebase, global `add`, clean/smudge filter, diff driver, source hook,
arbitrary source template execution, or unrestricted chezmoi apply occurs.

## Local configuration file

Since 2026-09-26 the engine accepts `--config ABS_JSON`, a machine-local parameter
file (conventionally `$HOME/.config/ai-agent/sync.local.json`, excluded from
synchronization by `.chezmoiignore`). It is owner-controlled, must not be group or
world writable, and has a closed key set: `source`, `destination`, `profile`,
`repository_profile`, `remote`, `branch`, `plan_dir`, `scanner`, `author_name`,
`author_email`, `writer` (`claude`, `codex`, `agy`, a list of them, `"any"` or `"none"`)
and `auto_in` (boolean). Unknown keys,
relative paths or invalid values return `INVALID_CONFIG` (exit 78). Explicit options
always override the file. The file resolves *where* to sync; it never proves human
authorization for a write or publication.

With `plan_dir`, `plan` creates a fresh owner-only file
`plan_dir/sync-plan-<op>-<utc>-<random>.json` and prints `PLAN_FILE` and `PLAN_ID`;
`in` and `push` locate the approved file by `--approve PLAN_ID` when `--plan` is
omitted (`PLAN_NOT_FOUND`, exit 66, otherwise). Plan files are resolved through
directory aliases such as macOS `/tmp`; the file itself must not be a symlink. A
plan must be outside the source checkout and outside the `.claude`, `.codex`,
`.agents`, `.gemini` and `.config/ai-agent` regions of the destination; other locations under
HOME are allowed.

Malformed plan documents return `INVALID_PLAN` (exit 65) with a redacted
`DIAGNOSTIC` record instead of a traceback. On `in`/`push`, an omitted `--message`
or author identity is taken from the approved plan, so the same plan can be executed
without repeating them; a different explicit message is a different plan
(`BLOCKED_STALE_PLAN`). The plan also binds the source index hash: an intervening
`git status` on the source refreshes the index and invalidates the plan.

### Archived coordination metadata

Any `ai-agent-cohort.json`, `ai-agent-cohort.lock` or `ai-agent-launch-readers`
entry under the source `.git` belongs to the archived Phase 4 bootstrap protocol.
Every command, including `status` and `check`, refuses with
`BLOCKED_UNSUPPORTED_COORDINATION` (exit 73) before taking any lock and leaves the
entry untouched for manual inspection. The engine contains no cohort/lease code any
more; the last revision with those hooks is tagged `engine-with-cohort-hooks`.

### Roles and automatic incoming

`writer` says which agents (`claude`, `codex`, `agy`) may run `in` and `push` on this
machine: a single agent name, a list of names, `"any"` (no role check, also the default
when omitted) or `"none"` (no agent publishes; only a human without `--agent`). Commands
carrying `--agent NAME` (`claude`, `codex` or `agy`) outside that set return `NOT_WRITER`
(exit 77) before any lock or
plan lookup; `status`, `check` and `plan` are open to every agent. Without
`--agent` (a human at a shell) no role check applies. With several writers the
lock still serializes writes; a plan built by one agent after another one pushed
simply returns `BLOCKED_STALE_PLAN` and is rebuilt.

`auto_in: true` lets `in --plan PLAN_FILE` run without `--approve`. The engine
derives the approval from the plan bytes and, after the usual re-fetch, re-scan and
plan comparison, applies it only when every changed source file is shared text
(`shared/instructions.md`, `shared/skills/*/SKILL.md`, `adapters/*.md`). Any other
change returns `PENDING_APPROVAL` (exit 77) and prints the `PLAN_ID` to approve
explicitly. `push` has no automatic mode. Every other safety gate (scanner, drift,
locks, journals, staged changes, history scope) is unchanged.

### Codex skill discovery (0.157.0)

The deployed Codex targets are `.codex/AGENTS.md` and `.agents/skills/<name>/SKILL.md`.
Runtime discovery of all six skills was recorded with Codex 0.155.1 (Phase 3). The
installed 0.157.0 binary still references both `.agents/skills` and
`$CODEX_HOME/skills` as skill locations (binary string inspection on 2026-09-26, not
a runtime session); the mapping is therefore unchanged, and a fresh runtime
confirmation remains a manual acceptance step.

### doctor

`doctor [--config FILE]` is read-only and prints one `OK` / `WARN` / `FAIL` line per
check: Git with `--no-lazy-fetch`, chezmoi, Python, the pinned Gitleaks, the
parameter file, `plan_dir`, the skill set of the source (how many, and which ones are
not in the template; `FAIL` when a name is invalid or a wrapper has no skill), mapped
source files, deployed targets, leftover locks or
journals, whether the deployed engine matches the running one, the Claude settings
allow rule, `known_hosts` and an SSH probe for `ssh://` remotes, and the agent
binaries for the profile. It exits 1 when any check fails. `setup/preflight.sh` is
the pre-deployment counterpart that needs no engine.

### check

`check` fetches the branch into quarantine and prints `HEAD`, `REMOTE_HEAD` and
`REMOTE: UP_TO_DATE | BEHIND n | AHEAD n | DIVERGED`. It scans nothing, writes no
plan and takes no source lock; network failures return `NETWORK_ERROR` (exit 71).
With `plan_dir`, a successful check records `plan_dir/last-check.json`; a later
`check` on the same local calendar day prints `CHECKED_TODAY` with the previous
result instead of fetching, unless `--force` is given. This is the intended
start-of-work freshness probe; a full incoming plan is only needed on `BEHIND`.
Inside a sandbox that exports `CODEX_SANDBOX_NETWORK_DISABLED=1`, `check` does not
attempt the fetch: it prints `CHECK_SKIPPED` (exit 0), repeats an older cached
result with its date when one exists, and writes no cache. The agent reports remote
freshness as unknown and continues; the configured writer probes on its own start.

## Commands and approval

For an **authorized, already migrated source/destination**, use absolute paths or
`--config`:

```sh
engine="$sync_destination/.config/ai-agent/bin/sync.sh"
plan_file="$private_plan_directory/sync-plan.json"

sh "$engine" plan --operation in \
  --source "$sync_source" --destination "$sync_destination" --profile "$sync_profile" \
  --remote "$approved_remote_url" --branch main --plan "$plan_file"

# After reviewing the plan and obtaining authorization for its concrete effects:
sh "$engine" in \
  --source "$sync_source" --destination "$sync_destination" --profile "$sync_profile" \
  --remote "$approved_remote_url" --branch main --plan "$plan_file" \
  --approve "$reviewed_plan_id"
```

For push, use `plan --operation push`, followed by `push`, with the same options.
Supply `--author-name`, `--author-email` and optionally `--message` to **both**
commands when a commit is needed. Identity is explicit: no global Git identity is
read. The default message is `chore: sync shared agent configuration`.

A plan is a new owner-only JSON file outside the source checkout and outside the
deployment regions (`.claude`, `.codex`, `.agents`, `.gemini`, `.config/ai-agent`) of the
destination. Nested source under HOME is supported under the
[Phase 2.7 layout boundary](production-layout.md); backups and local bare remotes
still may not live inside destination HOME. The plan's parent directory
must already exist (or come from a configured `plan_dir`). Existing plan files are not overwritten. It records:

- Canonical roots, exact remote URL, branch and base/remote commit IDs.
- Full index and repository-config hashes; source/target bytes and permission hashes.
- Candidate tree, before/after scoped content hashes, generated outputs and outbound
  commit IDs; commit message and author identity.
- Trusted engine, scanner adapter and rule-registry hashes.

The SHA-256 of the entire plan is `PLAN_ID`. Plans expire after one hour. The
console prints changed known paths, before/after hashes, affected output hashes,
commit IDs, branch and a remote identifier; URLs and raw content stay out of logs.
The private JSON contains the exact URL for local review. Review the actual source
edits at these hashes and the listed existing commits before approving; a hash is
an identity check, **not a substitute for reviewing content**. No raw textual diff
is emitted by the engine. It also binds metadata-only permission changes.

`--approve` proves only that the caller supplied the reviewed identifier, not that
a person actually authorized the action. Agents must use existing task authorization
or obtain approval of the concrete plan before writes/network publication. A new
or changed plan requires a new review. A clean `status` is never push approval.

Execution re-fetches into quarantine, rebuilds/scans the full candidate, and compares
it with the approved plan. Content, branch, index, config, tool or remote-tip changes
invalidate approval (some fail earlier as conflict/drift). The plan is also checked
again immediately before execution. Reusing an unchanged no-op plan is harmless;
state changes naturally invalidate plans that performed writes.

## Skill set

The set of synchronized skills is not a list in the engine. It is read from each source
snapshot: every directory `shared/skills/<name>/` that contains a `SKILL.md` is a skill,
and the mapping for that snapshot is the fixed files plus, per skill, the shared text and
one wrapper per agent (`dot_claude/skills/<name>/SKILL.md.tmpl`,
`dot_agents/skills/<name>/SKILL.md.tmpl`, `dot_gemini/skills/<name>/SKILL.md.tmpl`). The set is therefore still closed and
enumerable at every commit; it just belongs to the commit instead of to the engine.
The template ships one skill, `dotfiles-sync`, which the engine needs. Every other skill
is the user's own. A source without the skill directory is treated as having that one.
The converter follows the same rule in every mode. `migration plan` reads the set from
the source: for `--mode legacy` that is every directory with a `SKILL.md` under
`dot_claude/skills/` of the v1 layout, for `--mode enable-codex` and `--mode enable-agy`
the shared skill directory. `apply`, `verify` and `rollback` read it from the approved manifest.

- Names match `[a-z0-9][a-z0-9-]*`, at most 64 characters and 64 skills. `dotfiles-sync`
  is the engine's own skill and is always part of the set. Any other name under the skill
  root is refused (`INVALID_LAYOUT` or `BLOCKED_LAYOUT`), not ignored.
- A wrapper must be the exact one-line include of its skill. A skill without its wrappers,
  or a wrapper without its skill, is refused: a real `chezmoi apply` could not render it.
- Other files inside a skill directory are out of scope, as before. A commit that changes
  one is `BLOCKED_OUT_OF_SCOPE_HISTORY`.
- History is checked per commit against the sets before and after that commit, so a range
  may add a skill in one commit and remove it in a later one.

**Adding** a skill: create its files in the source (the shared `SKILL.md` and one wrapper
for every product the repository serves) and build a push plan. The plan
prints `SKILL_ADDED: <name>`, the new sources as `before=absent` and the new outputs as
`created`. A target that already exists with exactly the rendered content is adopted
without a write. A target that exists with other content returns
`BLOCKED_TARGET_COLLISION` (exit 66) and is left as it is: move it away or make it match,
then plan again.

**Removing** a skill: delete the same files from the source and build a push plan. The
plan prints `SKILL_REMOVED: <name>`, the sources as `after=absent` and the outputs as
`removed`. An output is removed only when it still has the content of the last render; an
edited one returns `DRIFT` and stays. On the machine that makes the removal an output that
is already gone is accepted. On a machine that receives the removal it is a missing
target like any other and stops the plan, so restore it first. The skill directory is
removed when it is empty, and kept when it holds anything else.

`status` reports the time between the edit and the approved plan: a skill added to the
working tree shows its outputs as `missing`, a skill removed from it shows its sources as
`working=removed` and its outputs as `orphan`. Both are `DRIFT` (exit 2) until the plan is
applied, like any other source edit that is not deployed yet.

`auto_in` never applies a change of the set. Such a change always includes wrappers,
which are not shared text, so it returns `PENDING_APPROVAL`. Later edits to the text of a
skill that is already part of the set are shared text and apply automatically.

### Upgrading from an engine with the fixed list

An engine from before this change has the six names built in. It accepts the engine
update itself, because that commit touches only the scripts, but it refuses any range
that contains a change of the set (`BLOCKED_OUT_OF_SCOPE_HISTORY`). So the order matters:

1. On the publishing machine, copy `sync.sh`, `scan-secrets.py` and `sync-write.py` from
   the public template into `.chezmoitemplates/ai/shared/scripts/` of the private source
   and publish them with a push plan. `status` shows `DRIFT` between the edit and the
   approved plan; that is expected.
2. On every other machine, build an incoming plan and approve it. Scripts are not shared
   text, so `auto_in` does not apply them. An engine whose `doctor` prints a `skills`
   line has the capability.
3. Only then publish the first added or removed skill.

A machine that was left behind, so that its old engine now faces the engine update
together with a change of the set, cannot get through with a plan. Replace its deployed
engine by hand with the version the remote already has, then let that engine apply the
range:

```sh
cd "$sync_source"
git fetch --no-tags --no-write-fetch-head "$approved_remote_url" main:refs/ai-agent-recover/main
for f in sync.sh scan-secrets.py sync-write.py sync-migrate.py gitleaks-rules.json; do
  git show "refs/ai-agent-recover/main:.chezmoitemplates/ai/shared/scripts/$f" \
    > "$sync_destination/.config/ai-agent/bin/$f"
done
git update-ref -d refs/ai-agent-recover/main
```

This moves neither `HEAD` nor the working tree, and `>` keeps the modes of the deployed
files. It does put executable code from the remote in place without the scan and the
plan, so do it yourself after looking at what changed, not through an agent. `status`
then shows the source scripts as unchanged and the three deployed scripts as `changed`
(`DRIFT`); the incoming plan accepts them because they equal what it is about to render,
lists the pending commits and any `SKILL_ADDED` or `SKILL_REMOVED`, and the approved
`in` brings the machine to `NO_CHANGES`.

The native Windows follower does not run the engine and needs none of this. It deploys
through chezmoi, so a new skill reaches `~/.claude` with the next follow.

## Enabling agy

The `agy` reference files live in `examples/agy/` rather than `examples/chezmoi/` so the
base template stays unchanged for sources that do not use Antigravity CLI. An existing
v2 source adds `agy` through an approved conversion (`migration plan --mode enable-agy`)
with `--reference` pointing at `examples/agy/` and `--profile` set to the target profile
(`claude-agy`, `codex-agy` or `claude-codex-agy`). The conversion adds
`.chezmoitemplates/ai/adapters/agy.md`, `dot_gemini/GEMINI.md.tmpl`, one wrapper under
`dot_gemini/skills/` per skill in the source (generated by the engine when absent from the
reference), and appends the `examples/agy/.chezmoiignore` entries after a `# agy exclusions`
marker line.

Because a deployed engine refuses any commit that touches a path outside its own mapping,
machines that are already online must enable `agy` in order:

1. **Upgrade the engine everywhere first.** Every machine must receive an engine build
   that supports both the `agy` profiles and monotonic product-set expansion across
   snapshots (`snapshot_profile()` in `sync-write.py`) through an ordinary incoming plan
   (`plan --operation in` and approved `in`). Scripts are not shared text, so `auto_in`
   does not apply them. To confirm a machine has that engine, run `doctor` from the
   updated template (`OK   engine: deployed engine matches this build`), or check the
   deployed file directly: `grep -q 'def snapshot_profile(' ~/.config/ai-agent/bin/sync-write.py`
   exits 0 only once the capability is deployed.
2. **Convert and publish on one machine.** Run the offline conversion
   (`migration plan --mode enable-agy --profile <new-profile> --reference <path/to/examples/agy> ...`),
   review the manifest, run `migration apply` and `migration verify`, update `profile` in
   that machine's local parameter file (`sync.local.json`) to the new profile, and
   publish the conversion with an approved push plan (`plan --operation push` and `push`).
3. **Update every other machine before it fetches the conversion commit.** Each remaining
   machine either sets `repository_profile` in its parameter file to the new profile (so
   it keeps its narrower `profile`, fetches the conversion commit into the source and
   stays at `NO_CHANGES` without creating any `.gemini/` target) or runs nothing until it
   also wants `agy` and switches `profile` to the new profile.

If a machine on `claude-codex` skips step 3 and runs `plan --operation in` against the
converted commit without `repository_profile` set, it fails with
`BLOCKED_OUT_OF_SCOPE_HISTORY` (exit 66) and makes no local changes. Setting
`repository_profile` to `claude-codex-agy` (or switching `profile`) lets the next
incoming plan succeed — provided step 1 was completed.

If a machine skipped step 1 and still runs an older deployed engine:
- An engine from before `agy` support fails with `BLOCKED_OUT_OF_SCOPE_HISTORY` (exit 66)
  while `repository_profile` is unset, or refuses `claude-codex-agy` in `sync.local.json`
  with `INVALID_CONFIG` (exit 78) (or `USAGE`, exit 64, on the command line).
- An engine that recognizes `agy` profiles but predates `snapshot_profile()` fails with
  `BLOCKED_OUT_OF_SCOPE_HISTORY` (exit 66) when `repository_profile` is unset, and fails
  with `IO_ERROR` (exit 70) if `repository_profile` is set to `claude-codex-agy` before
  the local checkout has the `agy` files. (The `BLOCKED_OUT_OF_SCOPE_HISTORY` refusal on
  an unchanged `claude-codex` profile is pinned by tests; running a historical engine
  binary from before `snapshot_profile()` is not covered by the automated test suite.)
- Recover a machine left behind on an older engine in the same way as
  [Upgrading from an engine with the fixed list](#upgrading-from-an-engine-with-the-fixed-list):
  inspect the remote script diff yourself, copy the remote scripts into
  `~/.config/ai-agent/bin/`, set `repository_profile` (or `profile`), and then run an
  ordinary incoming plan.
- The same recovery applies when the engine commit and the conversion commit are both
  on the remote before a machine fetched either: its old engine sees both at once and
  refuses them together, so it never receives the new scripts through an incoming plan.
  A rehearsal of this on native Windows (2027-01-01) ended with one incoming plan that
  carried both commits, `UP_TO_DATE`, `NO_CHANGES` and no `.gemini` target on a machine
  that kept `profile: claude-codex`.
- In Git Bash on Windows, `git show REV:PATH` needs `MSYS_NO_PATHCONV=1`; without it the
  argument is rewritten as a path list and the command fails. Write each script to a
  temporary file and check that it is not empty before replacing the deployed one, so a
  failed command cannot leave an empty engine behind.

**What is not synchronized for `agy`.** Antigravity CLI settings, permissions, MCP
configuration, sandbox state, sessions and credentials (`~/.gemini/antigravity-cli/**`,
`~/.gemini/config/**`, `~/.gemini/sandbox/**`, `~/.gemini/antigravity-unified-session`,
`~/.gemini/settings.json`, `~/.gemini/oauth_creds.json`) are excluded by
`examples/agy/.chezmoiignore` and are outside the shared mapping by design: the CLI
rewrites them itself and they hold machine-local state, credentials and MCP definitions
that a rendered source cannot own. Pre-allowing the read-only sync commands (`status`,
`check`, `doctor`, `plan`) is configured per machine in the Antigravity CLI's own
permission settings, never through a synchronized file.

**What was verified on a real machine.** On native Windows 11 (Git Bash engine,
Antigravity CLI 1.6.7, 2027-01-01) a fresh `agy` session loaded `~/.gemini/GEMINI.md`
and every synchronized skill, and ran the start checkpoint unprompted with
`--agent agy`. The checkpoint itself could not run there: the CLI executes commands in
Windows PowerShell inside its standard sandbox, where `python`, `git` and `chezmoi`
start but the MSYS `sh` and `bash` exit 1 without output, and a file under
`~/.config/ai-agent/bin/` cannot be opened (`Permission denied`). The engine is never
reached, so it cannot answer `CHECK_SKIPPED`; the agent reports that the checkpoint
could not run and continues, as the adapter and the skill instruct. On such a machine
`agy` receives instructions and skills but does not probe the remote, and another
agent has to be the writer. `agy` on macOS and Linux, `agy` as `writer`, and a second
machine receiving the conversion have not been run.

## Incoming and outgoing behavior

`in` accepts only a remote descendant of local HEAD. Every intervening commit must
be a nonempty, single-parent change entirely within the allowlist. A remote advance
requires clean scoped source content. If remote equals HEAD, an approved `in` can
render local source edits without committing or staging them. Each existing target
must match either the HEAD render or the proposed render; manual drift blocks it.
Only the mapped source/target files are replaced; metadata ignore files are never
executed. Scoped rendering is a fixed profile, not arbitrary chezmoi configuration.

`push` requires the remote tip to be an ancestor of local HEAD. It checks **every**
outbound commit, not just HEAD: all changed paths, modes, complete scoped snapshots,
and raw commit metadata/messages. Merges, empty/unknown commits, unrelated paths,
missing required files and over 1,000 commits block publication. A secret added and
removed in earlier commits still blocks it. The remote's already-published baseline
is the trust boundary; unrelated unchanged baseline files are neither re-approved
nor scanned as new outbound content. Initial publication to an empty remote is not
supported.

Across both `in` and `push`, each commit and the working tree carry a product set read
from their own files and bounded by `--repository-profile`: every product must be
complete or absent, the set may stay the same or grow along history and from `HEAD` to
the working tree, and shrinking or partial products are refused with `BLOCKED_LAYOUT`
(exit 65); targets are rendered only for products present in both `--profile` and the
snapshot. The rule holds for every product, so a Codex product added to a Claude-only
source is published and received in the same way. This expands normal `push` history
rules for monotonic product expansion only, updating the earlier statement in
[Phase 2.6 migration readiness](history/migration-readiness.md) (which remains untouched
as a historical record).

A private isolated index builds the approved tree from raw bytes, without Git
filters. A new commit is created only if the tree changes, then its actual tree and
outbound history are verified again. **The push plan includes deployment of its
rendered outputs**: local commit/index and generated files become consistent before
publication. This prevents a retained local commit from turning its own old output
into unresolvable drift on retry. Existing targets still need to match a validated
baseline or candidate; this is not a drift override. No-change pushes create no
empty commit. Existing approved outbound commits can be pushed without a new commit.

Only one explicit branch refspec is pushed from quarantine. Git push uses an exact
expected-remote-OID lease to close the fetch/push race; the engine separately proves
fast-forward ancestry, so the lease cannot permit a history rewrite. It never uses
bare `--force`, a `+` refspec, tags, configured push refspecs or mirror mode. See
[Git push's expected-OID lease](https://git-scm.com/docs/git-push).

## Git/network isolation and scanner

Reads and object construction use a temporary Git repository with the source object
database as a read-only alternate, a fresh index, empty HOME/global config and
transport denial. Source Git calls are limited to metadata/index reads and a CAS
ref update, with hooks/fsmonitor disabled and lazy fetch prohibited. No configured
remote, credential helper, URL rewrite, receive-pack or remote helper is inherited.
Fetch writes neither source refs nor FETCH_HEAD. Immutable objects are transferred
back only for an approved local transaction; unreachable objects may remain after
an aborted transaction, which is normal Git object-store behavior.

Explicit transport accepts absolute local repository paths (including spaces),
`https://host/path` without embedded credentials, and `ssh://user@host/path` without
passwords. The scp form `user@host:path` is normalized to `ssh://user@host/path` (since 2026-09-26); other protocols and query/fragment credentials are rejected.
SSH uses the existing SSH agent or the user's default identity files (since
2026-09-26; a passphrase-protected file without an agent fails closed) and strict
existing known_hosts; it disables user
SSH config, interactive prompts and host-key writes. On native Windows the default
identity files that exist in the user's `~/.ssh` are named with `IdentityFile` (since
2026-10-12, #47): the MSYS `ssh` of Git for Windows resolves `~` through the isolated
`HOME` of the child environment and would otherwise find no key, whereas OpenSSH on
POSIX takes the home directory from `passwd`, so the POSIX command is unchanged. HTTPS
has no credential-helper integration, so authenticated HTTPS is not yet supported.
Use an explicit SSH URL with an already authorized agent for private remotes. The
selected remote is a trusted service; local bare fixture hooks are used only for
testing remote rejection. Real SSH/HTTPS authentication is not tested here.

Both plan and execution require a clean scan from Gitleaks 8.30.1. The existing
reviewed `--scanner ABS_EXECUTABLE` override remains available; it is trusted code,
not a way to skip scanning. Missing/invalid/inconsistent reports fail closed and
raw scanner/tool errors never reach console output. Commit metadata is scanned via
a neutral allowed snapshot slot, so a metadata finding may name the shared
instructions slot rather than a repository file. See [scanner details](secret-scanner.md).

## Platform layer

Every dependency on the operating system lives in one section of `scan-secrets.py`
(since 2026-10-09, #33), which `sync-write.py` and `sync-migrate.py` already load as
their shared module: the temporary root (`/tmp`; the user's temporary directory on
Windows), the symlink test behind every `BLOCKED_SYMLINK` and layout check, the path
format accepted in the parameter file, the owner and permission tests for the
parameter file, plan files and manifests, directory `fsync`, atomic `replace` and the
minimal child environment. On macOS and Linux each function does exactly what the
inline code did before, so console output, plan documents and `status` are unchanged.
On native Windows only the obviously correct branches exist: `%TEMP%`, no directory
`fsync`, a few retries of `replace` while another program holds the target, the
variables Git and chezmoi need (`SystemRoot`, `PATHEXT`, `TEMP`, `COMSPEC`, with
`USERPROFILE` pointing at the isolated home), a drive-absolute path format and the
scanner run through the current interpreter. `status` runs through the same layer
since it moved to Python.

Ownership and permissions on Windows (since 2026-10-09, #38) are ACLs. The equivalent
of POSIX `600`/`700` is: the owner is the current user, and every allow entry in the
DACL names the user, SYSTEM, Administrators or OWNER RIGHTS; an inherited entry for any
other principal, even read-only, makes the file not private, exactly as a group-readable
`640` would on POSIX. The engine reads the owner and DACL through `ctypes` as an SDDL
string and interprets it in Python; it never parses the localized output of `icacls`.
Files and directories the engine creates privately (plan files, `plan_dir`, the journal,
the lock, the `check` state, migration backups and every temporary directory) get a
protected DACL through `icacls <path> /inheritance:r /grant:r *<sid>:F ...` with SIDs,
and the result is read back; a failure is an error, never a silent skip. "Group or other
writable" on Windows means that another principal holds a write-class right (write,
append, delete, WRITE_DAC, WRITE_OWNER, GENERIC_WRITE or GENERIC_ALL). The parameter
file is written by the user, so on Windows it has to be protected once with the command
that `doctor` prints for `plan_dir`, with the file path in place of the directory.
On Windows a redirection is any reparse point (symlink, junction, mount point), and the
temporary root is the user's `%TEMP%`: it lies under the profile, so the POSIX rule that a
root must not contain the scratch area becomes "the scratch area must not overlap the
source or a deployment region" (since 2026-10-09, #39); every scratch directory is
protected the moment it is created.

Windows has no mode bits, so a snapshot there records the expected mode instead of a
filesystem value (since 2026-10-09, #15 W4c): a source file carries its mode at `HEAD`
(`644` for a new file), a deployed file the canonical mode of its mapping, anything else
`644`. Content alone decides whether a source or target changed; the executable bit is
owned by Git (`status` reads it from the index) and looser permissions are the ACL
question above. No `mode=` line appears in a plan on Windows, `doctor` reports the
chezmoi umask as not applicable, and a refused parameter file names the `icacls`
command that makes it private. The entry point on Windows is unchanged: the Bash tool of
Claude Code there is Git Bash, which runs `sh ~/.config/ai-agent/bin/sync.sh` and hands
`~` paths to the native Python in Windows form; `scan-secrets.py --make-private PATH`
protects the parameter file and `plan_dir` during bring-up (ACL on Windows, `chmod`
elsewhere).

## Transactions and recovery

Before changing files, the engine rechecks the approved state and acquires Git's
`index.lock`. It stores private old/new bytes, modes, hashes, paths and old/new ref
IDs in `.git/ai-agent-sync-transaction/manifest.json` and numbered backup files.
For a file that a change of the skill set creates or removes, the missing side has
`null` hash and mode and no backup file: a `null` old value means "remove the file again"
during recovery, a `null` new value means "restore it from `old-N`".
Files are replaced atomically one at a time. Generated outputs are canonically `644`,
or `755` when executable (since 2026-09-27). An existing mode that is equal to or
stricter than that (for example `600` or `700`) is kept. A looser mode, with group or
other write (for example `664` from a `chezmoi apply` under umask `002`, or `777`), is a
change: the plan lists it as `TARGET: <path> sha256=... mode=664->644`, execution
tightens it, and `status` reports it as `TARGET: <path> mode`. `in` applies the same
rule to the source files it writes. The executable bit of a source file belongs to
Git: a push commit takes each path's mode from `HEAD`, and `644` for a path `HEAD`
lacks, never from the filesystem (since 2026-10-09, #31; a Windows `stat` reports
`666` for every file). When the filesystem disagrees, the plan lists the file as
`SOURCE: <path> ... mode=0o755` and execution sets Git's mode, keeping a stricter
existing one. Set `umask = 0o022` in the machine's chezmoi config
so chezmoi itself never deploys looser modes; `doctor` warns when it is missing. The
branch ref update compares the
expected old OID; see [Git update-ref](https://git-scm.com/docs/git-update-ref).
The isolated index becomes the real index only within this guarded transaction.
For local-only `in`, the original index bytes are preserved.

An ordinary failure rolls changed files and index back only if they still match
this transaction's writes. It never restores over a later external edit. If the
ref update may already have succeeded, or safe rollback cannot be established,
`RECOVERY_REQUIRED` preserves the journal and blocks later writes. These are
multi-file transactions with recoverable intermediate state, not an atomic
filesystem-wide swap; an external reader may observe the intermediate files.

After SIGKILL, power loss or an ambiguous failure:

1. Stop other sync/Git/editing activity. Inspect the lock owner and make sure that
   process is no longer running. Never delete an active lock or auto-expire it.
2. Keep a copy of the transaction directory outside Git. Inspect its manifest and
   current HEAD/index/recorded file hashes. Do not publish the backup contents.
3. If HEAD is the recorded old head, restore only files matching the recorded new
   hashes from their numbered old backup, with the recorded old modes. Leave
   already-old files alone. A third value requires manual reconciliation.
4. If HEAD is the new head, verify/complete the corresponding new files/index from
   the backups rather than automatically rewinding HEAD. If HEAD is neither,
   reconcile with the concurrent work first. No automatic reset is provided.
5. Only after verifying the entire manifest, remove this transaction's journal and
   stale sync/index locks, then create a fresh plan. Never remove agent directories.

The journal is a local recovery aid, not a power-loss durability guarantee or a
replacement for the separately required migration backup. Cooperative sync callers
share the lock; arbitrary external writers do not. Rechecks, index locking and ref
CAS reduce races but cannot prevent a same-user process deliberately bypassing them.

If the remote rejects a push or the connection fails after local commit, return
`NETWORK_ERROR` and retain the approved local commit, clean index and generated
outputs. The remote may have accepted before a connection failure; fetch/re-plan
before retry. No rollback, automatic retry, remote history rewrite or success claim
occurs. A refusal due to concurrent remote advancement requires resolving that
history separately.

## Results and validation

| Result | Exit |
| --- | --- |
| `OK`, `NO_CHANGES` | 0 |
| `DRIFT` | 2 |
| `USAGE` | 64 |
| `INVALID_*` (except `INVALID_CONFIG`), `UNSUPPORTED_*`, `BLOCKED_LAYOUT`, `BLOCKED_OVERRIDE`, `BLOCKED_SYMLINK` | 65 |
| `BLOCKED_CONFLICT`, `BLOCKED_STAGED_CHANGES`, `BLOCKED_INDEX_FLAGS`, `BLOCKED_BRANCH`, `BLOCKED_LOCAL_CHANGES`, `BLOCKED_*HISTORY*`, `BLOCKED_NON_FAST_FORWARD`, `BLOCKED_TARGET_COLLISION`, `BLOCKED_MIGRATION_BASELINE`, `BLOCKED_INCOMPLETE_MIGRATION`, `PLAN_NOT_FOUND` | 66 |
| `BLOCKED_SECRET` | 67 |
| `BLOCKED_STALE_PLAN`, `BLOCKED_EXPIRED_PLAN`, `BLOCKED_STALE_BASELINE` | 68 |
| `MISSING_DEPENDENCY` | 69 |
| `GIT_ERROR`, `SCANNER_ERROR`, `RENDER_ERROR`, `IO_ERROR` | 70 |
| `NETWORK_ERROR`, `PREPARATION_TIMEOUT` | 71 |
| `RECOVERY_REQUIRED` | 72 |
| `BLOCKED_LOCK`, `BLOCKED_UNSUPPORTED_COORDINATION` | 73 |
| `NOT_WRITER`, `PENDING_APPROVAL` | 77 |
| `INVALID_CONFIG` | 78 |
| `INTERRUPTED` | 130 |

Unknown nonzero exits are failures. Missing files may report `IO_ERROR`; they are
never auto-created as a deployment side effect. Run the tests with pinned Gitleaks
on PATH:

```sh
sh tests/test-render.sh
sh tests/test-status.sh
sh tests/test-status-golden.sh
sh tests/test-preflight.sh
python3 tests/test-offline-status.py
python3 tests/test-scanner.py
python3 tests/test-write.py
python3 tests/test-layout.py
python3 tests/test-migration.py
```

Write tests create real commits and push **only to disposable local bare fixtures**.
They never use a personal home, private chezmoi source, SSH login or external remote.
macOS and local file transport are tested. Linux, Git Bash/WSL, real SSH/HTTPS,
product loading and migration/legacy caller cutover remain separate acceptance gates.


## Agent-driven memory checkpoints (2026-09-25)

This is the current daily-sync requirement, replacing the goal of automatic
pre-CLI launch family tracking. It uses the existing Shared Core instructions and
single [dotfiles-sync skill](../examples/chezmoi/.chezmoitemplates/ai/shared/skills/dotfiles-sync/SKILL.md).
Bootstrap/installation is separate. No new launcher, guardian, hooks, process tracker,
service or installer is required. Historical loading research/tests remain; their
mixed-revision gate is still BLOCKED, not repaired or waived by this workflow.
The writer lock and recovery journal remain binding; known concurrent configuration
use requires deferring application. Unmanaged concurrent sessions are not automatically
detected, and no cross-session live-reload guarantee is made.

Phase 3 capability check used the deployed skill read-only, the public engine/adapter
code and the retained Phase 3H validation record; it did not rerun private production
validation. Phase 3 already has shared instruction/skill rendering, offline status,
quarantined incoming plans, approved in/push, scanner, writer lock, drift/history
checks, scoped publication and rollback. The missing capability was the agent's
three-checkpoint instruction policy. Public instructions prohibited session-start
sync and the skill referred to the experimental launch controller; those directives
are replaced. The engine and historical loading implementation are unchanged.

| Checkpoint / condition | Required agent behavior | Verification boundary |
| --- | --- | --- |
| First turn, before substantive work | Proactively invoke skill; resolve reviewed roots/profile; local status, then permitted remote in plan; review and apply within authorization; re-read changed rules/skills | Isolated scripted incoming + two-agent render/readback; not proof that every model automatically invokes the skill |
| No updates | Remote plan unchanged plus local state consistent: begin work without execution/empty commit | Existing no-change test; local status alone cannot establish remote freshness |
| Confirmed important memory | Authorized edit to existing authoritative global source or project documentation as appropriate; distinguish recorded from applied/published | Scripted source-only edit remains absent from deployed targets until approved sync |
| Task completion / explicit end | Check local edits and pending outbound commits; reviewed push only when authorized; otherwise report pending | Scripted publication/readback and no-op finish; forced exit is not covered |
| Offline / unreachable remote | Report freshness unknown, defer sync and use existing memory for unrelated work | Existing network-failure test proves no mutation; reporting wording is instruction review |
| Conflict / staged changes / drift | Preserve state, defer writes; no reset/stash or automatic conflict resolution | Existing real-engine refusal tests |
| Missing approval | Produce reviewable plan if allowed; mark pending, do not execute | Missing --approve rejected in fixture; human authorization remains an agent obligation |
| Missing scanner / invalid report | Block; no installation or passing substitute | Existing scanner failure and real pinned scanner tests |
| Existing barrier/journal / known concurrent use | Defer application; never remove the barrier | Existing engine lock tests; known unmanaged concurrency is a policy obligation, not automatic family detection |
| Successful sync | Re-read changed source and deployed rules/skills; verify status; identify restart-needed or unverified native reload | Scripted readback/render consistency, not runtime hot reload |

Approval compatibility: v2 already allows existing explicit task authorization OR
approval of a concrete reviewed plan. It does not require a fresh question for each
unchanged, already-authorized operation. However PLAN_ID is only a content identity;
the engine cannot verify human consent. Automatic checkpoints do not confer arbitrary
write/push consent, broaden mapping or reuse the completed Phase 3 publication approval.
If authorization does not cover the actual roots/profile/remote/branch/changes, the
agent must stop the write at pending approval. Plan changes require fresh review,
with another question only when existing authorization no longer covers the action.
There is no newly invented standing-policy format or approval bypass.

Report recorded locally / applied locally / synchronized remotely / pending approval /
blocked distinctly. Push failure can leave a local commit; an uncertain remote outcome
is unconfirmed, not synchronized. A clean worktree can still have unpublished commits.
Project-only memory outside the mapping is not publishable through v2. Never save raw
chat, credentials, session state or project trust as shared memory.

Validation results for this change are recorded in the archived
[implementation status](history/implementation-status-2026-09-25.md). This is a
public instruction/skill change only; production has not received these triggers.
Model-driven automatic invocation is a behavioral requirement, not a deterministic
process hook; no new Claude/Codex model runtime qualification is claimed here.
