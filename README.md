# Agent Loadout (`next`)

Agent Loadout maintains a reviewed personal Library of agent Skills and publishes a cross-Harness
Loadout through immutable generations and pure symlinks.

See [`CONTEXT.md`](CONTEXT.md) for domain vocabulary, [`docs/rewrite-plan.md`](docs/rewrite-plan.md)
for the target design and milestones, [`docs/python-function-naming.md`](docs/python-function-naming.md)
for Python conventions, and [`architecture/`](architecture/) for the LikeC4 model.

## Status

- **Implemented (Milestone 1 + Milestone 2 — full Directory and Git lifecycle):** 100% XDG-pure
  placement (`config`, `state`, `cache`, `data`), schema-2 portable `desired.json` and
  pure-`HarnessBinding` `locations.json`, two-lock exclusion (`locks.py`), hardened bare-mirror Git
  object streaming (`git_source.py`), local `observations.json` soak enforcement with monotonic
  `clock_floor` (`observations.py`), `reviews.json` approvals & sticky revocations, display-safe
  tree diffs, immutable layout-4 generations, interactive + saved-ID
  `prepare`/`review`/`plan`/`apply`/`rollback`, idempotent `recover`, `verify`, and `prune`.
- **Next (Cutover):** End-to-end verification in an isolated `$HOME`, backup of `~/.agents/`,
  cutover from v0.4 (`../current/`), and fresh-session verification across every local Harness.

The live v0.4 tool remains untouched in the sibling `../current/` worktree.

## Architecture model

[`architecture/`](architecture/) holds a concise LikeC4 model (`specification.c4`, `model.c4`,
`views.c4`) with 5 views:

- `context` — actors, untrusted Sources, Agent Loadout, and Harness consumers
- `modules` — module layering and implementation status (green implemented, amber partial, muted planned)
- `storage_and_discovery` — on-disk stores, layout-4 generations, `current`, and `HarnessBindings`
- `review_flow` — prepare, soak, diff, approve, and opt-in `--write-desired`
- `publish_and_recovery` — plan, two-lock apply, atomic `current` swap, rollback, and recovery

Validate or preview the model (requires Node >= 22.22.3 and pnpm):

```sh
corepack pnpm install --frozen-lockfile &&
corepack pnpm run architecture:check
corepack pnpm run architecture:dev
```

## Development

Requires Python 3.14 (zero runtime dependencies):

```sh
uv sync --locked &&
uv run --locked python -m unittest discover -s tests
```
