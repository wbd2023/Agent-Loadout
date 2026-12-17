# Agent Loadout

Agent Loadout maintains a reviewed personal Library of agent Skills and publishes a cross-Harness
Loadout through immutable generations and pure symlinks.

See [`CONTEXT.md`](CONTEXT.md) for domain vocabulary, [`docs/design.md`](docs/design.md) for the
storage layout, schemas, and CLI workflow,
[`docs/python-function-naming.md`](docs/python-function-naming.md) for Python conventions, and
[`architecture/`](architecture/) for the LikeC4 model.

## Highlights

- **100% XDG-pure placement:** `$XDG_CONFIG_HOME` (`desired.json`, `locations.json`),
  `$XDG_STATE_HOME` (`reviews.json`, `observations.json`, `publications.json`, `journals/`,
  `plans/`, `preparations/`), `$XDG_CACHE_HOME` (bare Git mirrors), `$XDG_DATA_HOME` (immutable
  layout-4 `generations/<id>/` and atomic `current` symlink).
- **Zero-checkout Git & no-follow Directory safety:** Untrusted Skills are streamed through pinned
  `O_NOFOLLOW` descriptors or Git objects directly into canonical tree-hash v3 (read-only
  canonicalised modes) and `SKILL.md` frontmatter checks.
- **Explicit human trust boundary:** Exact approvals + sticky tree revocations in `reviews.json`,
  plus local `first_observed_at` soak enforcement with a monotonic `clock_floor` for Git commits.
- **Harness-agnostic bindings:** Pure `HarnessBinding(path, view)` symlinks targeting
  `current/views/{shared,additions/<group>,effective/<group>}`—zero hardcoded harness CLIs.

## Package layout

```text
src/agent_loadout/
  cli/             # interactive & saved-ID CLI commands and JSON/terminal output
  core/            # pure domain models, schema-2 codecs, tree-hash v3, XDG paths
  storage/         # pinned O_NOFOLLOW traversal, atomic writes/swaps, two-lock flock
  sources/         # untrusted Directory & hardened bare-mirror Git readers
  review/          # soak observations, approvals/revocations, diffs, preparations
  lifecycle/       # layout-4 generations, harnesses, publications, plans, publish, recovery
```

## Installation & usage

Requires Python 3.14 (zero runtime dependencies):

```sh
uv tool install .
agent-loadout status
agent-loadout verify
```

Day-to-day workflow:

```sh
# Local Directory Skill edit
agent-loadout review william --approve <skill> --write-desired [--expose shared]
agent-loadout apply

# Compare selected Git Skills with HEAD, then prepare and review an exact revision.
agent-loadout check
agent-loadout check <provider> --fetch  # Inspect an uncached HEAD without starting soak.
agent-loadout prepare <provider> --revision <40-hex-sha>
agent-loadout review <prep-id>
agent-loadout review <prep-id> --approve <skill> --confirm <prep-id> \
  --write-desired [--expose shared]
agent-loadout apply

# Attach or detach an Addition set in a project directory
agent-loadout attach <group> [project-dir] [--target .agents/skills]
agent-loadout detach [project-dir] [--target .agents/skills]

# Rollback, crash recovery, and cleanup
agent-loadout rollback
agent-loadout recover
agent-loadout prune --confirm
```

`check` separates revision drift from changed content, moves, renames and removals. It does not
assume every older pin was kept deliberately. Set `retain_reason` on a Git Library entry to explain
a hold. See [Checking upstream Skills](docs/design.md#checking-upstream-skills) for rename evidence
and the version 1 JSON fields.

`review <prep-id>` shows retained changes without approving them. To expose a Skill to just one
group, use `--expose additions/<group>`. If a group is named `shared`, choose `additions/shared`
for that group or `loadout.shared` for everyone. Only `apply` publishes the updated policy.

## Architecture & development

[`architecture/`](architecture/) holds a concise LikeC4 model with 5 views (`context`, `modules`,
`storage_and_discovery`, `review_flow`, `publish_and_recovery`).

```sh
uv run --locked python -m unittest discover -s tests
uvx ruff check . && uvx ruff format --check .
uvx pyright
corepack pnpm install --frozen-lockfile && corepack pnpm run architecture:check
corepack pnpm run lint:md
```
