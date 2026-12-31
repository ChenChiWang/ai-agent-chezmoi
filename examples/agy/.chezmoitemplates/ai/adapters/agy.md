
## Antigravity CLI

Keep Antigravity CLI settings, permissions and MCP configuration (`~/.gemini/antigravity-cli/`, `~/.gemini/config/`) separate from the shared source: the CLI rewrites them itself, and they are outside the shared mapping by design. Do not widen permissions or change the execution mode merely to run synchronization.

When invoking the dotfiles-sync skill, pass `--agent agy`. Unless the local parameter file names `agy` as `writer`, this agent only records confirmed durable memory in the shared source, runs `status` and `check`, prepares plans, and reports what is pending for the writer agent to apply and publish. If a sync command is denied or cannot reach the network in the current execution mode, report that result and continue with the existing memory instead of trying another way.
