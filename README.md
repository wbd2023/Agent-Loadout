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

`sources.inspect_directory_skill` resolves the configured Provider, selected Skill and machine root.
It composes consumers and observes the tree. After rechecking the Source binding, it compares the
declared name and expected tree-hash v2 digest. Source owns provenance and maps observation failures
to structured policy, mismatch, unsafe-tree and I/O refusals at their existing diagnostic scopes.

`filesystem.py` owns checked I/O, not content processing. `inspect_tree` accepts file and directory
consumer factories, pins the selected tree through no-follow descriptors, and refuses symlinks,
unsupported entry types and special permission bits. It explicitly visits every child in native
directory order before passing completed values to its directory consumer; an uninterested reducer
cannot skip safety checks. Each factory creates fresh, single-use state after classification and
permission checks.

`FileConsumer` receives every original byte chunk and finishes only after successful EOF.
`DirectoryConsumer` receives completed named child values and finishes after its full traversal.
Completion stays inside checked scopes; results propagate only after stability checks and descriptor
cleanup succeed. Consumers receive no descriptors or escaping chunk iterators, and cannot request
early termination. Their result type is generic; filesystem does not require hash results.

`integrity.py` owns fresh `FileHashConsumer` and `DirectoryHashConsumer` state and the canonical v2
framing. File digests bind content SHA-256 and checked permissions. Directory digests bind sorted
names, completed child digests, permissions and lengths. The directory consumer sorts its own list
in place and shares one framing implementation with the pure `directory_node_digest`; it does not
copy another child list. Existing pure digest functions remain available without file I/O.

`metadata.py` owns `MetadataConsumer` and `parse_skill_name`. Metadata retention is capped at 65,536
characters, but strict UTF-8 decoding continues through the entire stream. A following-character
probe prevents a capped line from manufacturing an EOF delimiter. Successful EOF publishes the
prefix, not a successful whole-tree inspection; Source uses it only after all observation and
binding checks succeed. Name extraction remains the existing literal frontmatter rule, not YAML.

Source attaches metadata only to an immediate regular `SKILL.md` of the selected tree root; nested
same-named files remain binary payload. Its composite feeds hashing before metadata and completes
UTF-8 before file framing. Read failures never invoke EOF completion. Missing or directory metadata
does not skip unsafe descendants. Source parses metadata after the binding recheck, preserving the
existing name/hash refusal order.

An immutable `DirectoryInspection` records checked `{root, path, tree}` provenance; it does not
freeze a mutable Source. These filesystem, metadata and integrity components are independent of
Source policy and can be reused by offline verification. Git acquisition, Reviews, Plans and
Publication are not implemented here.

Development uses CPython 3.14.8, selected by the worktree-local `.python-version`. The supported
minimum is Python 3.14, and Ruff uses its `py314` target. Python 3.12 and 3.13 are no longer
supported by this rewrite; the deployed v0.4 tool and system Python are unchanged.

From the root of this `rewrite` worktree, create the isolated environment and run the Python tests.
`uv` uses the pinned interpreter and can download a managed installation if it is not available:

```sh
uv sync --locked &&
uv run --locked python -m unittest discover -s tests
```

For Python function-naming guidance, see [the naming guide](docs/python-function-naming.md).

For parent-folder VS Code workspaces, enable Pylance's supported
`python.analysis.useNearestConfiguration` setting. The tracked `[tool.pyright]` configuration in
this worktree's `pyproject.toml` limits analysis inputs to `src` and `tests` and resolves imports
through its own `src`. Do not add sibling checkouts to global search paths or `PYTHONPATH`.

Nearest configuration does not select an interpreter. With a rewrite file active, use
**Python: Select Interpreter** to choose this worktree's `.venv/bin/python`. Confirm it with
`.venv/bin/python --version`; it should report `Python 3.14.8`. The editable installation points to
this checkout, while `src/agent_loadout/py.typed` declares inline typing for installed consumers.
Hatchling includes that marker in the package wheel.

New worktrees inherit the project configuration and marker only from commits containing them.
Virtual environments and editor interpreter selections remain local setup; no workspace rewrite,
environment recreation or global source-path injection is required for an already-correct setup.

## Worktrees

```text
../current/  Current v0.4 implementation on main
./           Architecture-first rewrite on rewrite
```
