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
Source metadata and matching entry dictionaries accumulate in two private typed drafts, one per
Source kind. Each draft receives a fresh entry dictionary explicitly at construction. Entries are
inserted where their selection kind is known. After global Library and Loadout validation, direct
constructors produce the complete immutable Provider policies once.
Drafts never escape parsing; failed parses discard them. No broad entry attachment or `replace`
operation is used to bypass constructor field checking.

Closed-union construction, encoding and Loadout eligibility use explicit `match` cases with a
final `typing.assert_never`. Extending a handled union without covering its new variant is a
type-check error. Untrusted JSON values still receive structured refusals, not these internal
exhaustiveness assertions; ordinary error guards and single-kind filters remain simple checks.

`model.DirectoryLocations` holds machine-local Directory roots separately from portable desired
policy. `config.parse_locations(data, desired)` accepts a locations JSON document or `None` for an
absent document. It requires exactly one root per configured Directory Provider; absence is valid
only when there are no Directory Providers. Roots must be lexically normalised absolute POSIX paths;
literal backslashes in machine-local directory names are supported. Portable relative Skill paths
retain their stricter grammar. Existence and no-follow checks happen during inspection, not parsing.

`config.encode_desired(policy)` and `config.encode_locations(locations)` reconstruct compact,
newline-free UTF-8 JSON from validated values. `config.desired_id` and `config.locations_id` hash
those bytes under separate versioned domains. Whitespace, object-key order, and JSON escape spelling
in authored input do not affect these IDs; Git `skill_roots` and Library `former_names` retain their
authored order in version 1.

`records.decode_json` preserves duplicate keys long enough to refuse them. `records.field_path`
escapes non-printable key components in diagnostics, including controls and unpaired surrogates,
while leaving ordinary field locations unchanged. Domain dataclasses are simple values constructed
only after validation; their annotations do not validate arbitrary direct Python calls.

`sources.inspect_directory_skill` resolves the configured Provider, selected Skill and machine root,
observes the directory through a private checked-read operation, then validates the declared name
and expected tree-hash v2 digest. The checked read owns filesystem-error translation and the final
root-binding recheck; policy validation runs only after observation succeeds.
Module-local factories construct policy, mismatch, unsafe-tree and I/O refusals with fixed codes.
Callers retain the diagnostic paths, messages and exception-handling scopes.

`filesystem.py` reads the selected tree through pinned no-follow descriptors and refuses symlinks,
unsupported entry types and special permission bits.
One owned component-traversal scope resolves both the absolute root and relative Skill path.
One checked directory fold visits every child; one entry inspector pins, classifies and completes
each directory or regular file. Checked scopes verify modes and observed stability before returning
results, and close readable descriptors on success or failure. Root and selected-Skill error scopes
remain separate for accurate refusal paths.

The selected-root coordinator requests metadata only for its immediate SKILL.md. The entry inspector
selects a SHA-256 consumer for every regular file, adding a UTF-8 collector for that candidate.
One synchronous processor supplies each original chunk to the selected consumers.
Metadata retention is capped at 65,536 characters, but decoding continues through the entire file.
One following-character probe distinguishes a real final line from a line cut by the retention cap;
an incomplete retained last line is omitted rather than interpreted as an artificial EOF delimiter.
UTF-8 EOF validation completes inside that file's checked scope before later siblings are processed.
Directory recursion uses ordinary entry processing, so nested SKILL.md remains binary payload.
Missing or nonregular root metadata does not skip traversal or unsafe-entry refusals.

`integrity.py` owns the versioned hash framing. `file_node_digest` and `directory_node_digest`
construct node digests from content SHA-256 or named child digests; neither performs file I/O.
Node digests bind permissions and content or named children, not just plain content SHA-256.
An immutable `DirectoryInspection` records the checked `{root, path, tree}` provenance. It does
not freeze a Source that another process can mutate. Git acquisition, Reviews, Plans, and
Publication are not implemented here.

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
