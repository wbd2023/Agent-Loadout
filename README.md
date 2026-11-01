# Agent Loadout

Agent Loadout will maintain a trusted Library of reviewed agent Skills and one cross-Harness
Loadout.
See the [domain glossary](CONTEXT.md) for the project-specific language.

## Rewrite status

This branch is model-first. The complete target covers domain types, interfaces, ownership,
resource lifetimes, refusal/recovery and versioned records before further runtime coding.
Python still implements schema-1 configuration and read-only Directory inspection only.
There is no runnable rewrite CLI, schema-2 parser, preparation or Publication engine yet.

The current v0.4 implementation remains runnable in the sibling `current` worktree.

Authoritative design artifacts:

- [`CONTEXT.md`](CONTEXT.md): domain vocabulary
- [`architecture/`](architecture/): modeled architecture relationships and generated views
- [`docs/rewrite-plan.md`](docs/rewrite-plan.md): invariants, lifecycle and manual changeover
- [`docs/adr/`](docs/adr/): consequential technical decisions
- [`docs/audit.md`](docs/audit.md): findings and accepted product-policy decisions

## Architecture model

The hand-authored LikeC4 sources under [`architecture/`](architecture/) form one navigable program
model: module ownership, significant domain types, structural contracts and selected runtime
collaborations. It is not an exhaustive class/function inventory or generated source-code mirror.
Domain meaning, decision rationale, exact signatures and executable proof retain their own owners.

Start with **Program modules and implementation status**. Every module navigates into its important
typed contracts:

- Policy and Harness bindings: `program_target_policy`, `program_harness_bindings`.
- Source content and Review: `source_materialization_contracts`,
  `preparation_inventory_and_provenance`, `review_authorization_contracts`.
- Application entry points: `program_installed_read_contracts`, `program_authority_use_cases`,
  `program_cli_contracts`.
- Plan/Apply collaboration: `program_control_contracts`; call order: `plan_and_commit`.
- Private stage disposal: `ResourceLifetimeTransfers` in `program_generation_lifetime`;
  complete branching: `generation_stage_and_install`;
  [ownership rationale](docs/rewrite-plan.md#private-stage-ownership).
- First Publication: `initialization`; TWO independent bootstrap elections and their identity
  rationale: `program_bootstrap_binding`, `bootstrap_binding` and
  [ADR0002](docs/adr/0002-separate-portable-policy-and-machine-locations.md).
- Interrupted work: `recovery_before_commit`, `recovery_after_commit`,
  `recovery_revoked_predecessor`, `recovery_prune`.
- Built-in private orphan inspection/reclamation: `program_orphan_reclamation`,
  `orphan_reclamation`; [contract](docs/rewrite-plan.md#built-in-orphan-reclamation).
  This is not generation Prune or automatic cleanup.

The five existing implemented views remain available: `program_policy_values`,
`program_configuration_construction`, `program_inspection_contracts`,
`directory_selected_inspection` and `checked_consumer_lifecycle`. They are the schema-1/Directory
baseline, not a claim that planned schema-2 and lifecycle symbols already exist.

Use **Sequence** for call order, or **Start** to step through modeled calls and focus participants.

Green marks implemented capabilities, amber marks partial modules, and muted marks planned work.
`internal` identifies private implementation contracts, not supported public extension surfaces.
The [complete contract coverage index](docs/rewrite-plan.md#complete-program-contract-coverage)
links the remaining proof views and owning invariants. The entry views summarize responsibilities;
specialized views retain initialization, Recovery, process, trust and resource-lifetime detail.

The [extension and change map](docs/rewrite-plan.md#extension-and-change-ownership) distinguishes
mechanical adapters from provenance, trust, native-effect or identity changes. Inventory readers,
selected material bindings, shared Harness projection and Planner-owned reports/prerequisites keep
change local without making safety-critical contracts dynamically pluggable.

Git policy/provenance and pure processing values are implemented data; Git acquisition, private
mutation, target parsers and every lifecycle/native integration remain planned. Actual configured
client/reload behavior and power-loss durability are later proof gates, not model-validation claims.

Planned generation staging derives material from saved intent: Source for every newly staged
Desired/Initialize Library entry, exact retained survivors for revoked removal/safe Recovery,
and no preparation input or persisted per-name route map. The four-argument stage interface takes
an immutable `StateRootBinding` solely for canonical bound stage naming, not a live guard.
Root writers explicitly seal before consumer completion; immutable install consumes only the
direct candidate child, not its outer lease. Recovery normalizes exact journal evidence before
constructing a checkpoint, and terminal receipts retain original unused staging operands.

The planned `orphans` and exact-confirmed `reclaim-orphans --stage ... --snapshot ... --confirm ...`
workflow uses directory-flock liveness plus a strict complete claim scan and fresh snapshot.
It excludes installed/borrowed/cache/shared-bootstrap/unknown material, has no force/age/all
selector, and adds no orphan ledger or resume command. A later stable empty inventory does not
retroactively settle historical root-removal/parent-sync uncertainty.

Implemented nodes name real Python symbols and metadata. Planned nodes instead declare intended
ownership, important fields, typed inputs/results, effects, lifetimes, identity and refusals.
Structural conformance is not inheritance/imports; supplied-callable dispatch is not filesystem
coupling to processors. The module projection filters detail rather than inventing import cycles.
The complete contract coverage index links the supported normal-workflow and implemented views.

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

This section describes the implemented schema-1 baseline. The target schema-2 replacement is
designed above and in the canonical model; no normal-runtime compatibility alias is promised.

`src/agent_loadout/model.py` groups portable desired policy by Provider. `DirectoryPolicy` and
`GitPolicy` each own one Source policy and Skill-name-keyed entries with matching selection types.
`DesiredPolicy` holds those groups and the one cross-Harness Loadout. The Library is the globally
unique union of their selected entries, not a separate Library for each Provider.

`LibraryEntry` holds `Available` or `Archived(reason)` as its state. The portable `desired.json`
still has separate Provider-keyed `sources` and Skill-keyed `library` maps.

`config.parse_desired(data)` is the fallible seam for UTF-8 desired JSON. It rejects malformed
records, validates names, Source kinds and Git origins, checks Library and Loadout relationships,
and returns either a copied immutable `DesiredPolicy` or a structured `LoadoutError` value.
Source metadata and matching entry dictionaries accumulate in private typed drafts, one per
configured Provider. Common Library fields are validated into a private immutable value before a
draft checks its selection and inserts the matching typed entry. Each draft receives a fresh entry
dictionary at construction.

Drafts implement `add_entry()` and `finish()`; the loader does not branch on draft kind. After
global Library and Loadout validation, `finish()` constructs the complete immutable Provider policy
over its read-only entry mapping. Drafts never escape parsing; failed parses discard them.

One Source-definition constructor chooses the draft implementation. One exhaustive Provider-policy
encoding dispatch projects both Source metadata and its matching entries; the Git branch alone adds
revision fields. Common entry projection, global relationships and canonical JSON mechanics stay
shared. Encoding and Library-state decisions use `match` with `typing.assert_never`, so missing
handled variants are type-check errors. Draft conformance and concrete entry dictionaries preserve
construction typing without a configuration-level union of completed entries. Untrusted JSON
receives structured refusals, not internal exhaustiveness assertions. There is no codec registry,
selection callback, broad entry attachment, or `replace` operation bypassing constructor typing.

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

`fields.py` owns immutable field definitions, structural record specifications, owner-checked
`Record` access and typed `Address` navigation. `schema.py` declares the complete
desired/locations v1 vocabulary once. The parser, encoder and Source diagnostics use those same
field objects; model dataclasses do not define the external format.

A fixed-record read still returns `object`: field selection does not validate a value or replace
domain checks. Required-field order, conditional revision/archive rules, authored map traversal and
canonical encoding remain explicit in `config.py`. Dynamic maps stay ordinary dictionaries.
Addresses use typed indexing for owned record fields, string map keys and integer sequence indices.
Indexing builds locations, not value lookups; field ownership and shape are checked statically.
Addresses are not iterable. Unknown fields continue through explicit raw JSON navigation.

```python
from agent_loadout.schema import LIBRARY, LibraryEntry

address = LIBRARY["reviewer"][LibraryEntry.path]
assert address.render() == "library.reviewer.path"
```

`records.decode_json` preserves duplicate keys and materialises the entire JSON tree before
configuration validation, including unknown subtrees. `Address.render()` is the sole diagnostic
renderer, preserving dot-decimal indices, contextual roots and escaping of non-printable components.
`LoadoutError.at()` renders only at error construction; its public `path` remains a string. Domain
dataclasses are ordinary values constructed after validation.

`sources.inspect_skill` resolves the configured Provider, selected entry and machine binding in that
order, then constructs a reader for that exact tree. Its private `observe()` protocol keeps backend
acquisition separate from common selected-name/hash acceptance. Directory is implemented;
Git acquisition remains unsupported rather than using a placeholder.

A Directory reader owns checked I/O and root-binding verification. Shared observation processing
owns consumer composition and deferred name parsing. Its private report contains measured content
and provenance, not approval. Only a successful selection check returns `SkillInspection`;
callers do not receive an unchecked report or need to perform a second acceptance step.

A frozen `SkillInspection` records Provider/name association, tree identity and typed provenance:
`DirectoryProvenance(root, path)` or `GitProvenance(repository, revision, path)`. Defining the Git
provenance record does not implement Git acquisition. An inspection does not freeze a mutable Source
or grant approval. Filesystem, metadata and integrity remain reusable for offline verification
without a Source reader. Git acquisition, Reviews, Plans and Publication are not implemented here.

`filesystem.py` owns checked I/O, not content processing. `inspect_tree` accepts file and directory
consumer factories, pins the selected tree through no-follow descriptors, and refuses symlinks,
unsupported entry types and special permission bits. It explicitly visits every child in native
directory order before passing completed values to its directory consumer; an uninterested reducer
cannot skip safety checks. Each factory creates fresh, single-use state after classification and
permission checks.

Native observation requires Python's filesystem encoding and error handler to be UTF-8 and
`surrogateescape`. Both `open_directory_root` and `inspect_tree` check this before native I/O and
raise `UnsupportedRuntimeError` otherwise. Source returns an `UNSUPPORTED_RUNTIME` refusal at `"$"`,
not a Source-field error. Start Python with `-X utf8` or `PYTHONUTF8=1` when needed; a UTF-8 locale
already satisfies the requirement without that flag. Binary payloads and raw non-UTF-8 filenames
remain supported; this restriction concerns native filename decoding, not file contents.

`FileConsumer` receives every original byte chunk and finishes only after successful EOF.
`DirectoryConsumer.add(name, value)` accepts completed child results; `finish()` follows traversal.
Completion stays inside checked scopes; results propagate only after stability checks and descriptor
cleanup succeed. Consumers receive no descriptors or escaping chunk iterators, and cannot request
early termination. Their result type is generic; filesystem does not require hash results.
Processing exceptions propagate unchanged. Source translates recursion exhaustion of its known
hash/metadata route into the existing Skill nesting refusal.

The consumer interfaces are structural protocols, not mandatory inheritance hierarchies. Pyright
checks conformance at Source's typed factories and composite parameters. Their methods are abstract
for explicit subclasses, so omitted operations prevent runtime construction; empty protocol slots
preserve slotted subclass layouts. Signature compatibility remains a static check, and traversal
enforces lifecycle ordering. Pure metadata and integrity modules do not import filesystem.

`integrity.py` owns fresh `FileHashConsumer` and `DirectoryHashConsumer` state and canonical v2
framing. A private SHA-256 factory creates fresh state for every content and node hash. File digests
bind content SHA-256 and checked permissions. `DirectoryHashConsumer.finish()` owns directory
sorting and framing; `directory_node_digest()` feeds batch input through that consumer without
mutating the caller's collection. Streaming traversal sorts its owned child list in place without
creating another sorted list. Names retain string ordering and are encoded explicitly with UTF-8 and
`surrogateescape`, preserving v2 on supported runtimes without using native filesystem encoding.
Both digest functions remain usable without file I/O, including under other filesystem encodings.

`metadata.py` owns `SkillMetadataConsumer`. Its incremental decoder validates the whole UTF-8
stream. An append-only text buffer retains at most 65,537 characters: a 65,536-character parsing
prefix and one character of cutoff evidence. The buffer position supplies the character count, and
line endings are preserved. `finish()` validates EOF, closes the working buffer and publishes
complete retained lines or a true EOF line. `parse_name()` extracts one literal `name:` field
between `---` delimiter lines; it is not a general Markdown or YAML parser.

Source attaches metadata only to an immediate regular `SKILL.md` of the selected tree root; nested
same-named files remain binary payload. Its private composite has a result-producing primary and
an immutable tuple of observers. Updates reach the primary first, then observers in tuple order.
Observers finish in that same order before the primary; only the primary result is returned.
For selected markdown, hashing is primary and metadata is an observer. Other files use hashing
directly. A failure stops processing, and failed reads or updates never invoke EOF completion.
Missing or directory metadata does not skip unsafe descendants. Source parses the name after the
complete walk and root-binding recheck, preserving the existing name/hash refusal order.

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
