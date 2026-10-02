# Agent Loadout

Agent Loadout will maintain a trusted Library of reviewed agent Skills and one cross-Harness
Loadout.
See the [domain glossary](CONTEXT.md) for the project-specific language.

## Rewrite status

This branch remains architecture-first. It now contains the reviewed LikeC4 model, strict
configuration parsing, and read-only Directory Skill inspection. There is no runnable Agent Loadout
CLI in this worktree yet.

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

## Python configuration and Source inspection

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
Directory existence and no-follow checks happen during Source inspection, not parsing.

`config.encode_desired(policy)` and `config.encode_locations(locations)` reconstruct compact,
newline-free UTF-8 JSON from validated values. `config.desired_id` and `config.locations_id` hash
those bytes under separate versioned domains. Whitespace, object-key order, and JSON escape spelling
in authored input do not affect these IDs; Git `skill_roots` and Library `former_names` retain their
authored order in version 1.

`records.decode_json` preserves duplicate keys long enough to refuse them. Domain dataclasses are
simple values constructed only after validation; their annotations do not validate arbitrary
direct Python calls.

`sources.inspect_directory_skill` checks one selected Directory Skill against its configured root,
SKILL.md name, and tree-hash v2 digest. `filesystem.py` reads the selected tree through pinned
no-follow descriptors and refuses symlinks, unsupported entry types, and special permission bits.
Shared checked-entry scopes verify modes and observed stability before returning results, and close
readable descriptors on success or failure.
The selected-root inspector reads and hashes its regular SKILL.md once, validates UTF-8 through EOF,
and retains at most 65,536 characters for frontmatter parsing. Descendant hashing returns only
digests; nested SKILL.md files are ordinary binary payload, not metadata for the selected Skill.
`integrity.py` owns the versioned hash framing. An immutable `DirectoryInspection` records the
checked `{root, path, tree}` provenance. It does not freeze a Source that another process can
mutate. Git acquisition, Reviews, Plans, and Publication are not implemented here.

From the root of this `rewrite` worktree, create the isolated development environment and run
the Python tests:

```sh
uv sync &&
uv run python -m unittest discover -s tests
```

For Python function-naming guidance, see [the naming guide](docs/python-function-naming.md).

In VS Code, use **Python: Select Interpreter** to choose this worktree's `.venv/bin/python`.
The editable installation then resolves `agent_loadout` even when the workspace is a parent or
your home directory; no `python.analysis.extraPaths` setting is needed.

## Worktrees

```text
../current/  Current v0.4 implementation on main
./           Architecture-first rewrite on rewrite
```
