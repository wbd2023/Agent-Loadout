# Agent Loadout

Agent Loadout will maintain a trusted Library of reviewed agent Skills and one cross-Harness
Loadout.
See the [domain glossary](CONTEXT.md) for the project-specific language.

## Rewrite status

This branch remains architecture-first. It now contains the reviewed LikeC4 model and strict
configuration parsers. There is no runnable Agent Loadout CLI in this worktree yet.

The current v0.4 implementation remains runnable in the sibling `current` worktree.

Authoritative design artifacts:

- [`CONTEXT.md`](CONTEXT.md): domain vocabulary
- [`architecture/`](architecture/): modeled architecture relationships and generated views
- [`docs/rewrite-plan.md`](docs/rewrite-plan.md): invariants, persistence, lifecycle, and migration
- [`docs/adr/`](docs/adr/): consequential technical decisions
- [`docs/audit.md`](docs/audit.md): findings and accepted product-policy decisions

## Architecture model

The hand-authored LikeC4 model under [`architecture/`](architecture/) is the authoritative source
for architecture relationships and generated views. It does not replace domain language, decision
rationale, prose invariants, or future executable verification.

From the root of this `rewrite` worktree, with Node >=22.22.3 and Corepack available, install
the pinned toolchain and validate the architecture model and Markdown:

```sh
corepack pnpm install --frozen-lockfile &&
corepack pnpm run architecture:check &&
corepack pnpm run lint:md
```

Use `corepack pnpm run architecture:dev` for local interactive preview. Static-site output from
`corepack pnpm run architecture:build` is generated under `.likec4-dist/` and is not committed.

## Python configuration values

`src/agent_loadout/model.py` groups portable desired policy by Provider. `DirectoryPolicy` and
`GitPolicy` each own one Source policy and Skill-name-keyed entries with matching selection types.
`DesiredPolicy` holds those groups and the one cross-Harness Loadout. The Library is the globally
unique union of their selected entries, not a separate Library for each Provider.

`LibraryEntry` holds `Available` or `Archived(reason)` as its state. The portable `desired.json`
still has separate Provider-keyed `sources` and Skill-keyed `library` maps.

`config.parse_desired(data)` is the fallible seam for UTF-8 desired JSON. It rejects malformed
records, validates names, Source kinds and Git origins, checks Library and Loadout relationships,
and returns either a copied immutable `DesiredPolicy` or a structured `LoadoutError` value.

`model.DirectoryLocations` holds machine-local Directory roots separately from portable desired
policy. `config.parse_locations(data, desired)` accepts a locations JSON document or `None` for an
absent document. It requires exactly one root per configured Directory Provider; absence is valid
only when there are no Directory Providers. Roots must be lexically normalised absolute POSIX paths.
Directory existence and resolution are checked later at inspection, not during parsing.

`records.decode_json` preserves duplicate keys long enough to refuse them. Domain dataclasses are
simple values constructed only after validation; their annotations do not validate arbitrary
direct Python calls. Source content, Reviews, Plans, and Publication are not implemented here.

From the root of this `rewrite` worktree, create the isolated development environment and run
the configuration tests:

```sh
uv sync &&
uv run python -m unittest discover -s tests
```

In VS Code, use **Python: Select Interpreter** to choose this worktree's `.venv/bin/python`.
The editable installation then resolves `agent_loadout` even when the workspace is a parent or
your home directory; no `python.analysis.extraPaths` setting is needed.

## Worktrees

```text
../current/  Current v0.4 implementation on main
./           Architecture-first rewrite on rewrite
```
