# Antigravity CLI (`agy`) overlay reference

This directory holds the reference files added to an existing v2 chezmoi source
when enabling Antigravity CLI (`agy`) support: the `agy` adapter, the
`dot_gemini/` wrappers and the target exclusions appended to `.chezmoiignore`.

It is **not** a standalone chezmoi source. Do not run `chezmoi init` or
`chezmoi apply` against this directory. Apply it to an existing v2 source through
`sync.sh migration plan --mode enable-agy` as described in
[`docs/sync-v2.md` (Enabling agy)](../../docs/sync-v2.md#enabling-agy).
