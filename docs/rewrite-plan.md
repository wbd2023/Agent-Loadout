# Agent Loadout Rewrite Plan

## Status

This document defines the accepted target architecture and clean migration from the current v0.4.0
implementation. It is implementation guidance, not a description of the current runtime.
`CONTEXT.md` remains authoritative for domain language, `docs/audit.md` remains authoritative for
accepted product decisions and unresolved findings, and the LikeC4 sources under `architecture/`
remain authoritative for modeled architecture relationships and generated views.

The `rewrite` worktree now contains pure Python domain values alongside the reviewed architecture.
It has no runnable CLI or Publication machinery; implementation proceeds against isolated homes.
The explicit migration inputs at the end block real-home cutover.

## Goal

Agent Loadout maintains one trusted Library of reviewed Skills and one cross-Harness Loadout. It
must prepare third-party updates for human Review, plan exact state transitions, publish complete
coherent state, and recover safely without allowing Rollback to resurrect revoked trust.

The final architecture must be smaller conceptually than the current six-target transaction system:

```text
Sources -> preparation -> Reviews
                         |
desired configuration --+-> Planner -> saved Plan -> Applier -> immutable generation
                                                           |
                                                           +-> current selector -> Harnesses
```

## Guarantees and limits

Agent Loadout guarantees:

- A saved Plan describes the complete transition from an observed managed state to one exact target.
- Applying a Plan refuses changed desired semantics, Reviews, topology, owned OMP setting,
  Sources, or managed runtime state.
- Every published generation contains a complete Library, Loadout, canonical documents, and Harness
  views.
- A retained view resolves only to Skill files in its own immutable generation.
- A completed Publication leaves every managed path and the owned OMP setting in the verified state
  recorded by its descriptor.
- Rollback and Recovery never restore current Review authority or first-observed update state.
- Rollback refuses content prohibited by current Reviews.
- Generated JSON has one deterministic representation; human formatting is not behavior.

Agent Loadout does not guarantee:

- A filesystem snapshot across a Harness scan racing a selector replacement.
- Instantaneous activation in running Harness processes. A documented reload or restart is the
  observation boundary.
- Protection against the same user or root deliberately editing private state.
- Transactional coordination with an independent process editing OMP configuration concurrently.
- Absence of project-local or plugin collisions in every future working directory.

## Domain state

### Desired configuration

Agent Loadout has two human-owned configuration documents with no precedence stack:

```text
$XDG_CONFIG_HOME/agent-loadout/desired.json
$XDG_CONFIG_HOME/agent-loadout/locations.json
```

`desired.json` is portable policy:

```json
{
  "schema_version": 1,
  "sources": {},
  "library": {},
  "loadout": {
    "shared": [],
    "additions": {"omp": [], "claude": []}
  }
}
```

`locations.json` is machine-local acquisition binding:

```json
{
  "schema_version": 1,
  "directory_roots": {}
}
```

Unknown fields, duplicate JSON keys, non-finite numbers, invalid names, and unsupported versions are
errors. The parser, not a permissive JSON Schema interpreter, is authoritative. Packaged schemas
must match parser behavior and are tested as contract fixtures.

#### Providers and Sources

Provider is the clean, stable identity of the person or organization accountable for supplied Skill
content. Desired schema version 1 supports exactly one configured Source per Provider. The `sources`
map is therefore keyed directly by Provider ID; there is no separate Provider object, Source ID, or
duplicated Provider field inside a Source.

A directory Source is portable policy and contains no machine path:

```json
{
  "sources": {
    "local-provider": {
      "kind": "directory"
    }
  }
}
```

The same Provider is resolved on one machine through `locations.json`:

```json
{
  "schema_version": 1,
  "directory_roots": {
    "local-provider": "/absolute/path/to/skill-root"
  }
}
```

A Git Source is:

```json
{
  "sources": {
    "matt-pocock": {
      "kind": "git",
      "repository": "https://github.com/example/skills.git",
      "skill_roots": ["skills"],
      "minimum_soak_seconds": 604800
    }
  }
}
```

The example wait is illustrative. Migration requires an explicit nonnegative value for every Git
Source; the implementation supplies no silent default. Git Source definitions do not contain a
moving selected revision or a user-selected cache path.

The in-memory `GitPolicy.minimum_soak` is a `datetime.timedelta`; portable JSON keeps an explicit
nonnegative integer `minimum_soak_seconds`. Configuration parsing converts that boundary value
once and refuses values it cannot represent exactly as whole seconds.

`skill_roots` narrows Git discovery. For example, `["skills"]` scans `skills/`: a selected
`skills/reviewer` path is inside the boundary, while `docs/reviewer` is outside it. `["."]` scans
the entire repository. Directory Sources instead have a machine root in `locations.json`, not
`skill_roots`.

Provider and Source remain distinct concepts even though their schema-v1 address is shared. The
Provider identifies accountability; desired Source policy describes acquisition kind; machine-local
locations finish resolving Directory acquisition. A configuration change never rewrites resolved
provenance stored in Reviews, Plans, generations, or Publications.

Source and location invariants are:

- Provider IDs are globally unique clean names.
- `directory_roots` contains exactly the configured Directory Providers and no Git or unknown keys.
- `locations.json` may be absent only when desired policy contains no Directory Sources.
- Directory roots are normalised absolute real POSIX directories when inspected. Literal backslashes
  are allowed in machine-local root names; portable relative selection paths remain stricter.
- There is no fallback search, path template, Provider-name-derived path, environment overlay, or
  precedence stack for Directory roots.
- Git origins use a narrowly normalized credential-free HTTPS URL.
  Parsing requires an ASCII host and repository path, valid DNS labels or an IPv6 literal, and
  rejects credentials, controls, whitespace, percent-encoded paths, queries, and fragments. It
  lowercases scheme and host and removes a default HTTPS port or trailing slash; other ports
  and normalized paths remain part of Source identity.
- Every Git Source supplies a nonempty `skill_roots` list; omission and `[]` are errors. These roots
  bound where Skills are scanned at an exact commit. `"."` denotes the repository root and must
  be the only root when used. Other roots are normalized, unique, non-overlapping relative POSIX
  paths. A selected Skill path must equal or descend from one configured root; `"."` also denotes
  the selected Skill when `SKILL.md` is at the repository root.
- Cache placement, Git configuration URL rewrites, and working-tree state are not desired fields.
- A Library selection names its Provider; the configured Source kind determines the valid selection
  fields.
- A desired-based Plan binds only the relevant resolved Directory roots. Changing an unrelated root
  does not stale it.

##### Git Source relocation

Changing a normalized Git origin is a real provenance change, not a cosmetic edit. Existing
approvals and retained generations continue to describe and trust their original origin; they are
never reinterpreted through the changed desired Source.

The new origin must independently provide the requested exact commit. Assisted preparation records
the old and new origins, revision, path, and tree identity. Even when the commit and Skill tree are
unchanged, a focused provenance-only Review must explicitly approve the new subject before a
Plan may adopt it. The content and mode diff is empty in that case, so unchanged bytes do not
require a pretend second content review.

First-observed state is keyed by normalized origin and exact commit. A real origin change starts a
new observation and soak period. A syntactic URL spelling normalized to the same origin, or an
internal cache relocation, does not.

Provider changes, rewritten commit IDs, and repository-relative Skill path changes also produce new
Review subjects. Equal Skill bytes make their content diff empty but do not silently transfer
provenance approval. Sticky tree revocation continues to block the same revoked bytes everywhere.

Relocation support is delivered in two honest stages. Before assisted relocation exists, ordinary
planning detects a changed normalized origin and refuses with a structured
`source-relocation-review-required` error that identifies the Provider, old origin, new origin, and
affected Library names; it never inherits old approval. The assisted update workflow then owns the
complete relocation preparation, observation, soak, provenance diff, Review material, and canonical
desired-entry proposal described above. The rewrite is not feature-complete until this supported
workflow and its user documentation exist.

Once command spelling is settled, the user documentation must cover same-history relocation,
mirrors, rewritten history, path moves, Provider changes, unavailable old origins, rollback to
retained generations, and internal cache relocation. It must state which cases require content
Review, provenance-only Review, a new soak, or no action.

##### Directory Source relocation

Changing a Directory Provider's absolute root changes resolved provenance but not portable desired
policy. The new root is inspected independently. If the selected Skill trees are unchanged, assisted
preparation reports an empty content diff and requires a focused provenance-only Review of the new
exact `{root, path, tree}` subject. There is no Git soak.

Old approvals and generations retain their original roots and remain historical truth. Planning
stales any unexecuted Plan that depends on the changed root. Rollback and Recovery of intact
retained generations do not require the current Directory root or Source availability.

##### Deferred scoped Sources

Schema version 1 deliberately does not support several simultaneous Sources for one Provider. If a
real Provider later needs multiple repositories, a schema-version migration may nest stable scopes:

```json
{
  "sources": {
    "matt-pocock": {
      "main": {
        "kind": "git",
        "repository": "https://github.com/example/skills.git"
      },
      "experiments": {
        "kind": "git",
        "repository": "https://github.com/example/experimental-skills.git"
      }
    }
  }
}
```

Library selections would then add a scope such as `"source": "experiments"`. For scoped Directory
Sources, `locations.json` would migrate in the same schema change to Provider -> scope -> absolute
root. Immutable Review and generation provenance already stores resolved origins, so this future
migration would not rewrite history. Version 1 reserves no speculative scope, alias, mirror, or
repository-identity fields.

#### Library

The Library is keyed by clean Skill name and contains at most one selected Provider for that name.
Each Git-selected entry contains:

```json
{
  "provider": "matt-pocock",
  "revision": "0123456789abcdef0123456789abcdef01234567",
  "path": "skills/example",
  "tree_sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "state": "available"
}
```

Directory selections contain `provider`, a normalized relative `path`, `tree_sha256`, and `state`,
but no `revision`. `archive_reason` is required for archived Skills and forbidden for available
Skills. `former_names` is optional and omitted when empty. Selection kind is derived from the
configured Source and is not duplicated. Desired schema version 1 fixes tree-hash version 2;
immutable Reviews and generations record the tree-hash version explicitly.

Library invariants:

- The map may be empty, including after complete revoked-content removal.
- Every key, selected Provider, Source path, and frontmatter name agrees.
- Selection fields match the configured Source kind.
- `state` is `available` or `archived`.
- An archived Skill requires a nonempty `archive_reason` and has no Loadout exposure.
- Available Skills may remain unexposed.
- Former names are globally unique, do not name a current Skill, and are never runtime aliases.
- Alternative Provider choices remain outside the Library until explicitly selected.

The Python desired-policy model groups these entries by Provider: `DirectoryPolicy` owns
Directory selections, and `GitPolicy` owns Git selections. The Provider key remains the
identity; neither group is a second Provider object. This does not change the human-owned
`desired.json` layout: its `sources` map stays Provider-keyed and its `library` map stays
Skill-keyed. `config.parse_desired` strictly checks the authored record using private typed
Directory/Git construction drafts. Common Library fields become one private immutable value before
Source-specific selection validation. Each concrete draft owns selection validation, correctly typed
entry insertion and final policy construction through `add_entry()` and `finish()`. Global Library
and Loadout validation retain their authored traversal and refusal order. Only after success does
the coordinator finish drafts into complete policies over read-only mappings. Mutable drafts never
escape the parse, and neither the flat JSON maps nor draft state become a second authority.

The common loader uses one draft protocol rather than matching draft kinds. One Source constructor
dispatch owns metadata interpretation, and one exhaustive Provider-policy encoding dispatch owns
matching Source/selection projection. The common entry-record helper returns a typed record; only
the narrowed Git branch adds revision. Shared field validation, global relationships, Library-state
rules and canonical JSON encoding remain independent of Source kind. There is no heterogeneous codec
registry, optional revision parameter, callback selection parser or runtime acquisition dependency.

The external v1 field vocabulary lives in `schema.py`, independently of the Provider-grouped
domain model. Its immutable field objects are shared by fixed-record reads and writes,
required/optional key specifications, and diagnostic addresses. The neutral `fields.py` supplies
owner-checked `Record` access and shape-checked `Address` navigation for record fields, dynamic map
keys and sequence indices. Reads remain untrusted `object` values until the existing validators
check them; the schema mechanism does not generate domain validation or model serialisation.

Generic raw JSON materialisation uses raw addresses without consulting configuration declarations.
Known and unknown diagnostics share one renderer, preserving existing root labels, dot-separated
array indices and printable/non-printable component treatment. Typed addresses are carried
internally and rendered by `LoadoutError.at()`, leaving the public error fields and string paths
unchanged. Canonical bytes, ID domains, optional omissions and authored array order remain
v1-compatible.

Read-only Directory inspection uses the four-module split: `sources.py` composes processing and
checks selected policy/provenance; `filesystem.py` owns checked traversal and execution;
`metadata.py` owns strict UTF-8 prefix collection and literal frontmatter parsing; `integrity.py`
owns fresh hash consumers and canonical v2 framing. Filesystem imports neither processing module.
The file and directory consumer interfaces remain structural protocols owned by filesystem.
Concrete content consumers need not import or inherit from traversal. Explicit subclasses instead
receive abstract-method enforcement and empty protocol slots; static analysis checks signatures at
typed seams, while traversal enforces execution and completion order.

`sources.inspect_skill` is the selected-inspection entry point. One construction function narrows
Source policy, retrieves the typed entry and resolves its machine binding before constructing a
bound tree reader. Missing-entry refusal remains ahead of missing-root refusal. The private reader
protocol exposes `observe()`; Directory is the real implementation, with no placeholder Git reader.
Backend acquisition owns its resource and binding lifetime. A shared observation helper owns content
processing and deferred name parsing, and common selected inspection owns name/hash acceptance.

Private observations do not escape as successful inspections. `SkillInspection` contains the
Provider/name association, tree identity and the resolved `SourceProvenance` data union. Directory
provenance binds root/path; Git provenance binds repository/revision/path. These are closed data
records, not runtime acquisition implementations or authorization. Future preparation can use
observation without an invented expected hash; materialization still requires fresh checked copying
and independent verification rather than treating an observation as retained bytes.

Native filename observation requires UTF-8 filesystem encoding with `surrogateescape`. Both public
filesystem entry points check that runtime precondition before opening or traversing paths. Hashing
itself remains pure: directory names retain string ordering and use explicit UTF-8/surrogateescape
encoding, preserving the supported v2 format independently of native filesystem encoding.

One owned component traversal and one entry pin/classify/read route serve the complete walk.
Filesystem explicitly visits children in native directory order, delivers completed values to a
fresh directory consumer, then finishes it inside the checked scope. Processing cannot skip unsafe
descendants by ignoring a lazy iterator. Canonical name sorting and framing belong to the directory
consumer's finish operation, without a second sorted child list. The one-shot directory digest
function delegates to that consumer.

Every regular file gets a fresh hash consumer. Source attaches metadata only to an immediate regular
SKILL.md of the selected tree root. Its private composite takes a result-producing primary and an
immutable tuple of observers whose finish methods return None. Original chunks reach the primary
first, then observers in tuple order. Observers finish in that order before the primary; its result
alone propagates to directory hashing. For selected markdown, metadata completes before file framing
inside the checked file scope, before stability verification and later siblings. A read/update
failure never invokes completion. Other files use their hash consumer directly.

The metadata consumer uses an append-only text buffer holding at most 65,537 decoded characters. Its
position supplies the character count, eliminating separate budget and lookahead fields. Only the
first 65,536 characters can enter the parsing prefix; the extra character distinguishes a real line
boundary from truncation. Line endings are preserved, and strict decoding continues through EOF even
after the buffer fills. Source requests the declared name only after the complete walk and final
root-binding recheck, before policy comparisons.

Directory recursion clears root-entry selection: nested SKILL.md remains binary payload, and missing
or directory metadata never short-circuits safety traversal. Consumer results remain provisional
until their checked scopes succeed. Descriptor cleanup and root/Skill diagnostic attribution stay
with their existing owners. This inspection does not freeze the mutable Source.
Generic traversal propagates processing exceptions. Source's hash/metadata consumers do not recurse,
so Source maps inspection recursion exhaustion to the existing unsafe-tree nesting refusal.

The streaming composition spike is retained on branch `prototype/stream-fanout-0247984` at
`prototypes/stream_fanout.py`; it is not part of the runtime implementation.

#### Loadout

The one cross-Harness Loadout is:

```json
{
  "loadout": {
    "shared": ["skill-a"],
    "additions": {
      "omp": ["skill-b"],
      "claude": ["skill-c"]
    }
  }
}
```

The arrays are sorted unique name sets. Shared is disjoint from each additions set. OMP and Claude
additions may overlap. Every selected name exists in the Library and is available.

Effective exposure is:

```text
Codex and Gemini = shared
OMP              = shared union OMP additions
Claude           = shared union Claude additions
```

These are concrete supported Harnesses, not a generic adapter configuration language.

##### Deferred configurable Harness homes

- [ ] Explore passing a configured collection of Harness homes and per-Harness extras, including
  OMP and Claude, into integration instead of hardcoding the supported destinations and additions.
  Define the configuration shape and ownership after checking each Harness's discovery and setting
  requirements. Preserve path-ownership checks and exact Plan, apply and Recovery semantics.

This is requested future work, not a change to the current version-1 format or fixed integration
contract. Revisit the concrete Harness/topology decisions explicitly before implementing it.

#### Desired identity

`desired_id` is a domain-separated SHA-256 hash of normalized portable policy. `locations_id` is a
separate domain-separated hash of normalized machine-local bindings. Canonical schema-v1 document
bytes reconstruct the validated JSON layout from domain values. Encoding uses UTF-8 JSON with sorted
object keys, no optional whitespace, unescaped Unicode except required JSON escapes, and no BOM or
trailing newline. Non-finite numbers are refused. The hash inputs are respectively
`b"agent-loadout-desired-v1\0" + encode_desired` and
`b"agent-loadout-locations-v1\0" + encode_locations`; IDs are lowercase SHA-256 hex. A generated
document may append one newline, but the newline does not enter the hash. Absent and explicitly
empty locations documents yield the same bindings and identity.

In version 1, Git `skill_roots` and Library `former_names` retain authored order and that order
affects `desired_id`; it is not a Source precedence rule. Loadout arrays must already be sorted.
Changing array identity semantics requires a new ID-version contract.

Unused Source policy does not change a generation. A desired-based Plan binds the desired semantics
and only the resolved Directory root entries its target uses; unrelated machine-location changes do
not stale it. Changing relevant policy or a relevant root stales the saved Plan.

### Reviews

Current Review authority is independent from Publications:

```text
$XDG_STATE_HOME/agent-loadout/reviews.json
```

The private directory is mode `0700`; the file is mode `0600`. Publication, Rollback, and Recovery
never restore it. Missing Review authority after initialization fails closed.

The schema contains two logical append-only fact sets:

```json
{
  "schema_version": 1,
  "approvals": [],
  "revocations": []
}
```

An approval binds:

- clean Skill name and Provider
- tree-hash version and exact tree hash
- resolved Source provenance: `{root, path}` for Directory Sources or
  `{repository, revision, path}` for Git Sources
- basis: `assisted_review`, `owned_review`, or `baseline_import`
- preparation ID for assisted approval or baseline import ID for migration approval
- UTC recorded time

Portable desired policy does not make trust portable. A Directory approval is bound to the resolved
machine root. Moving or recreating that Source on another machine requires exact inspection and
a new approval, even when the tree is unchanged; the resulting Review may be provenance-only.

A revocation binds:

- tree-hash version and exact tree hash
- required reason
- UTC recorded time

Approval and revocation IDs are canonical hashes derived from their records and are not duplicated
as stored fields. Records are immutable, duplicates are rejected, array order is explanatory
rather than authorization precedence, and approval after revocation does not restore trust.

Source equality is necessary evidence, not approval. A revocation is sticky for the versioned tree
hash regardless of Provider, name, or Source and cannot be undone by a supported command. Rejection
does not change current authority and remains in immutable preparation history instead.

Saved Plans bind the exact derived approval IDs required by their finite target Library. Apply
requires those approvals to remain present and every target tree to remain absent from current
revocations. Unrelated approval, rejection, or revocation activity does not stale the Plan.

The tool atomically replaces and synchronizes the complete file while holding the lifecycle lock,
but supported operations only add facts. Baseline import appends its complete confirmed approval
set in one all-or-none write.

Archived Skills remain approved. Rejected and revoked content is outside the current Library, though
its Source, approval, preparation material, or unreachable historical generation may remain.

### First-observed update state

Third-party revision observation is independent from Publications:

```text
$XDG_STATE_HOME/agent-loadout/observations.json
```

The private directory is mode `0700`; the file is mode `0600`. The tool atomically replaces and
synchronizes the complete document while holding the lifecycle lock.

```json
{
  "schema_version": 1,
  "clock_floor": "2026-09-16T12:00:00Z",
  "observations": [
    {
      "repository": "https://github.com/example/skills.git",
      "revision": "0123456789abcdef0123456789abcdef01234567",
      "first_observed_at": "2026-09-16T12:00:00Z"
    }
  ]
}
```

Each immutable unique observation binds a narrowly normalized, credential-free HTTPS repository and
full commit object ID to the first local UTC time at which Agent Loadout successfully fetched, read,
and identity-validated that exact commit. Git author and committer timestamps are never used.
Refetching, retrying, or replacing the internal cache preserves the first-observed time. A real
normalized-origin change creates a separate observation and soak; Provider, Skill name, Source path,
and cache changes do not alter observation identity.

`minimum_soak_seconds` remains current Source policy rather than copied observation data. Review
approval requires the current time minus `first_observed_at` to satisfy the current wait. Changing
policy affects pending content but never re-soaks a completed exact approval. Plans bind approvals,
not observation records, time, or soak policy.

`clock_floor` is the greatest local wall-clock value durably recorded by this document. A clock
below that floor fails closed before observing or approving new third-party content; successful
writes advance but never reduce it. This detects backward clock movement but cannot prove that a
forward clock jump is genuine, which is an explicit local-time limitation.

Missing or corrupt observation state after bootstrap blocks new third-party preparation and approval
but does not block verification, Rollback, or Recovery of already approved generations. Repair
restarts affected soak periods rather than inventing historical times. Baseline import has one
explicit migration exemption and creates no fabricated observations.

### Prepared updates

Review material is durable private state, not an evictable cache:

```text
$XDG_STATE_HOME/agent-loadout/preparations/<preparation-id>/
  preparation.json
  material/
```

Every preparation records:

- Source kind, Provider, selected path, and exact current and proposed resolved provenance
- complete before and after Skill inventories
- every added, removed, changed, renamed, and colliding clean name
- complete file entry manifests including type, mode, length, and digest
- full safe textual diffs and inspectable binary identities and bodies
- explicit rename decisions rather than inferred authority
- for relocation, old and new Git origins or Directory roots, affected Library names, and proof of
  equal or changed path, tree, file, and mode identities
- one hash binding all Review material

A Git preparation additionally records the explicitly requested full commit ID, first-observation
record, and current soak interval. A Directory preparation records the exact resolved root and
has no Git revision, observation, or soak requirement.

Preparation does not edit human configuration, approve content, create a Plan, or publish. Git
approval is unavailable until the current configured wait has elapsed; Directory approval has no
soak gate. Approval records exact trust and emits complete canonical proposed changes:

- content or Git provenance changes propose affected `desired.json` entries
- Directory root changes propose affected `locations.json` entries
- a change affecting both proposes both documents

Planning accepts the update only after the operator applies every exact proposed semantic change to
the owning human configuration document. A root-only Directory relocation leaves `desired.json`
unchanged and proceeds through the new exact approval plus the relevant `locations.json` binding.

Git preparation disables replacement objects and refs, hooks, filters, text conversion, external
diff, submodule execution, and checkout execution. It accepts only an explicitly requested full
commit ID from the configured HTTPS origin.

## Exact Plans

Plans are immutable private records:

```text
$XDG_STATE_HOME/agent-loadout/plans/<plan-id>.json
```

A Plan record contains informational `recorded_at` metadata and a canonical identity-bearing body.
The body contains only:

- schema and lifecycle-semantics versions
- one typed intent
- exact immutable before-state references plus fingerprints of relevant mutable external state
- one intent-specific exact target, by value or validated immutable content reference
- only the desired, Source, and approval requirements relevant to that target
- required generation, topology, document, and tree-hash format versions

Supported intent values are:

- `publish_desired`
- `initialize`
- `rollback`
- `recover`
- `remove_revoked`
- `prune`

Migration is a one-shot executable and receipt, not a legacy intent in the normal runtime.

A Plan ID is a domain-separated canonical hash of the complete identity-bearing body. `recorded_at`
does not affect identity. Replanning from identical bound inputs produces the same Plan ID. Changing
the before-state, target, relevant requirements, or lifecycle semantics produces a different ID.

Plans do not persist a second change model or a low-level operation program. CLI changes derive from
the immutable before and target descriptors. Apply derives fixed operations according to the bound
lifecycle-semantics version. This keeps the semantic transition as the only approval authority.

`apply` requires both `--plan <id>` and `--confirm <same-id>`. Under the lifecycle lock it reloads
the saved record, verifies its ID, reloads authoritative state, reconstructs the same semantic Plan
body, and requires exact equality before mutation. It also rechecks every required approval and
relevant tree revocation. A semantic no-op creates neither a Plan, attempt, Publication, nor
journal.

Execution creates a unique attempt ID after the locked checks pass. The journal stores the derived
operation program and write-ahead progress for that attempt. Recovery binds the exact source
journal, its bound Plan, and observed progress. Retrying the same Plan after safe restoration
creates a new attempt and journal rather than reusing execution identity.

## Observed state

Inspection classifies the managed installation as:

- `absent`
- `managed`
- `interrupted`

Any other partial or unmanaged state is an error unless a validated migration record owns it.

An observed fingerprint includes:

- current selector text and resolved Publication ID, or clean absence
- complete Publication descriptor and selected generation verification
- generated discovery-root link texts and topology
- semantic OMP `skills.customDirectories` array only
- resolved installation state root and persistent lock identity
- relevant resolved Directory root bindings for desired-based Plans
- unresolved journal ID

Unrelated OMP settings, YAML bytes, and desired JSON formatting are not observed state.

## Location ownership

Agent Loadout does not expose a generic installation-path framework.

Configurable machine input is limited to Directory Provider roots in `locations.json`. Tool and
consumer paths derive from established environment or integration contracts:

| Path or value                    | Owner                                                  |
| -------------------------------- | ------------------------------------------------------ |
| `$XDG_CONFIG_HOME/agent-loadout` | standard-derived human configuration                   |
| `$XDG_STATE_HOME/agent-loadout`  | standard-derived private authority and lifecycle state |
| `$XDG_CACHE_HOME/agent-loadout`  | standard-derived disposable Source cache               |
| `$HOME/.agents/agent-loadout`    | versioned Agent Loadout runtime geometry               |
| `$HOME/.agents/skills`           | supported shared Agent Skills discovery root           |
| `$HOME/.claude/skills`           | supported personal Claude discovery root               |
| OMP `skills.customDirectories`   | one setting owned through OMP's native CLI             |
| `catalog.lock`                   | persistent inode in the resolved state root            |

Relative XDG values are not interpreted as path templates. Changing the resolved state root of an
existing installation is a separate state migration and must not silently create a second Review
authority or lock for the same runtime. Staging occurs beside each final destination;
cross-filesystem rename is never assumed between unrelated roots.

Authored Directory roots may live anywhere and need not follow a
`~/.agents/skill-sources/<provider>` layout. Research, principles, project-local Skills, upstream
checkouts, and the Agent Loadout repository are outside the generated runtime unless explicitly
modeled for another purpose.

## Immutable generations

### Runtime layout

Generated runtime material is:

```text
~/.agents/agent-loadout/
  generations/
    <generation-id>/
      generation.json
      library/
        <skill-name>/
          SKILL.md
          ...
      views/
        shared/
          <skill-name> -> ../../library/<skill-name>
        omp/
          <skill-name> -> ../../library/<skill-name>
        claude/
          <skill-name> -> ../../library/<skill-name>
  publications/
    <publication-id>/
      publication.json
      views -> ../../generations/<generation-id>/views
  current -> publications/<publication-id>

~/.agents/skills -> agent-loadout/current/views/shared
~/.claude/skills -> ../.agents/agent-loadout/current/views/claude
```

OMP `skills.customDirectories` contains the absolute path:

```text
~/.agents/agent-loadout/current/views/omp
```

The OMP view contains additions only; OMP also discovers the shared root. The Claude view contains
its full effective set. Every inner view link resolves only within the same generation and never
passes through `current` or another mutable path.

The generation Library is keyed physically by clean Skill name. Selected Provider and Source
provenance live in `generation.json`, not in the discovery path.

### Generation descriptor and identity

Generation layout version is 3 and tree-hash version remains 2. `generation.json` contains exactly:

- generation schema, layout, and tree-hash versions
- every Library Skill's clean name, Provider, resolved Git or directory provenance, `tree_sha256`,
  lifecycle state, archive reason when archived, and former names when nonempty
- the complete Loadout

The generation ID is a domain-separated SHA-256 hash of the canonical descriptor bytes.
`generation.json` does not store its own ID; verification requires the recomputed ID to equal the
generation directory name. Each versioned Skill tree hash commits its payload bytes, names,
structure, and reviewed POSIX modes. The layout version commits the fixed wrapper geometry, wrapper
modes and entry types, exact child sets, and derived relative View link text.

The descriptor excludes approvals, revocations, preparations, observations, soak state, time,
Plans, attempts, Publications, journals, cache or runtime paths, and unused Sources. Changed
resolved provenance changes generation identity even when Skill bytes are equal; changed approval
metadata does not.

### Generation verification and installation

Full verification parses the canonical descriptor, recomputes its ID, enforces exact wrapper
entries, types, and modes, recomputes every Skill tree hash and frontmatter name, and verifies every
derived relative View link. It is offline and independent from current desired configuration,
Sources, and authorization. Authorization against current approvals and revocations is a separate
check performed before selection.

Skill payloads preserve reviewed modes. Source acquisition and generation verification independently
reject symlinks, devices, FIFOs, sockets, unsupported file types, unsupported mode bits, and paths
escaping a Skill root; matching a hash never makes an unsafe entry type acceptable. Installed
generations are immutable by tool ownership and complete drift detection, not by changing reviewed
payload modes.

A generation is materialized in a unique private sibling stage on the generation-store filesystem,
fully verified, synchronized, and installed with a no-replace rename. A Publication wrapper may
reference it only after durable verified installation. An existing same-ID generation is reused only
after full verification; corruption refuses rather than repairing or overwriting it. Incomplete
private stages are non-authoritative and cleaned separately from generation pruning.

### Honest discovery guarantee

Replacing `current` is atomic, but it does not provide a process-wide snapshot to a Harness scan
that races the replacement. The supported guarantee is:

- every retained immutable view continues resolving to its own retained bytes
- completed Publication establishes one exact managed filesystem state
- a fresh discovery after completion and before another mutation sees the intended managed sets

Publication output requires documented OMP reload and Claude restart. Codex and Gemini reload
behavior is tied to the client versions already verified in `docs/audit.md`.

If Claude fails the preferred selector chain in its final acceptance check, its root may point
directly to one immutable generation view and become an independently journaled operation. There
is no generic Harness adapter framework.

OMP is intrinsically a two-root consumer: native shared discovery plus custom additions. A fallback
that changes only its custom root cannot provide generation isolation. If OMP fails the preferred
selector topology, migration stops for an explicit ownership or quiescent-handoff decision rather
than silently claiming atomic effective exposure.

## Publications and journals

Generated Publication history is:

```text
~/.agents/agent-loadout/
  publications/
    <publication-id>/
      publication.json
      views -> ../../generations/<generation-id>/views
  current -> publications/<publication-id>
```

Private lifecycle state is:

```text
$XDG_STATE_HOME/agent-loadout/
  catalog.lock
  journals/<attempt-id>.json
```

The existing persistent lock inode is retained. All mutations of Reviews, observations,
preparations, Plans, generations, topology, Publications, journals, and retention take the same
exclusive nonblocking lock. Read operations needing a coherent cross-file observation take it too.
Network fetches, diff construction, and private immutable generation staging do not hold the
lifecycle lock. They use unique non-authoritative stages. The operation acquires the lock before
recording or installing results, then revalidates every bound input and exact staged identity.

A Publication wrapper is immutable. Its descriptor records:

- unique attempt, Plan, and target generation IDs
- the exact approval IDs that authorized the target Library
- intent
- immediate predecessor Publication and generation IDs, both null only for initialization
- target topology and semantic owned OMP value
- Publication, topology, and lifecycle format versions
- explanatory completion time

The Publication ID is the domain-separated hash of the canonical descriptor. The descriptor does
not store its own ID; verification requires the recomputed ID to equal its directory name. The
unique attempt ID makes repeated selection of one generation distinct Publication history. Rollback
creates a new wrapper selecting a retained generation and never edits an old Publication or Review.

The wrapper's `views` link is fixed by its descriptor and resolves only to the named immutable
generation. A fully verified and synchronized wrapper may exist before commitment, but it is
uncommitted and orphaned until `current` selects it.

`current` is both the live runtime selector and the sole Publication-history head. Its durably
synchronized atomic replacement is the only commit point. Before replacement, failure is
uncommitted and Recovery restores the exact before-state. After replacement, the Publication is
committed; Recovery verifies and settles journal bookkeeping and never restores its predecessor.

A journal binds one unique attempt to its saved Plan and lifecycle-semantics version. It stores the
derived fixed operation program and, for every operation:

- exact expected before and after fingerprint
- write-ahead in-flight operation and index
- completed operation count
- observed failure
- terminal outcome and resolution attempt when applicable

The journal is atomically replaced and synchronized before and after each operation. A crash during
an operation permits only that operation's exact before or after state. Any third value is unrelated
drift and Recovery refuses it. Phase-name strings and broad historical prefix sets are not Recovery
authority. The journal's current record has a derived checksum that excludes the checksum field.

Normal Publication durability ordering is:

1. Synchronize the complete verified generation.
2. Install and synchronize the complete verified Publication wrapper.
3. Journal intent to replace `current`.
4. Atomically replace and synchronize `current`.
5. Observe that it selects the exact wrapper and generation.
6. Acknowledge commitment and settle the journal.

## Lifecycle operations

### Initialization

Initialization requires clean absence of all owned runtime paths and no arbitrary Claude Skills
root. Unrelated OMP configuration may exist. Partial old or manual state is refused rather than
adopted. Initialization and migration are quiescent operations: Harnesses must not scan the
not-yet-committed managed roots.

The Plan shows every new root and the previous and target OMP arrays. Apply installs and verifies
the generation and Publication wrapper, installs stable shared and Claude roots, and changes the
owned OMP setting while `current` is still absent. Those stable roots may temporarily resolve
through the absent selector. Creating and synchronizing `current` is the final step and sole commit
point.

A crash before `current` is created is uncommitted. Recovery removes only journal-owned setup,
restores the previous semantic OMP array, and retains unselected staged bytes only for explicit
cleanup. A crash after durable `current` creation is committed; Recovery verifies the selected
Publication and settles success rather than undoing it. The first descriptor has null predecessor
Publication and generation IDs. Ordinary Rollback is unavailable until a later Publication exists.

### Normal Publication

From verified managed state, normal Publication:

1. Installs or reuses the fully verified target generation.
2. Installs the fully verified immutable Publication wrapper.
3. Journals the selector replacement.
4. Atomically replaces and synchronizes `current`.
5. Verifies the selected descriptor, generation, Views, topology, owned OMP value, and current
   Reviews.
6. Settles the journal as committed.

Stable discovery roots and OMP configuration normally do not change. A semantic no-op creates no
attempt, Publication, or selector replacement.

### Rollback

Rollback targets the current Publication descriptor's immediate predecessor, not the latest
directory by timestamp and not current desired configuration. It requires the complete retained
generation and current approval of every target tree. Missing, corrupt, unsupported, or revoked
predecessors refuse.

Rollback is a new exact Plan and Publication. It retains the displaced current generation, so the
immediate reverse transition remains available.

### Recovery

While a journal is unresolved, only inspection, revocation, and Recovery planning are permitted.
Before the journaled `current` replacement commits, normal Recovery restores the exact state from
before the interrupted operation, including before a failed Rollback. It uses retained generations
and current Reviews, not mutable desired configuration or Sources. After durable `current`
replacement, the Publication is committed; Recovery verifies and settles that success and never
restores its predecessor merely because journal acknowledgement is absent.

If an uncommitted exact before-generation now contains revoked content, Recovery does not restore or
silently filter it. `recover` with `exclude_revoked` builds a separately displayed Plan equal to the
previous Library minus revoked Skills and all their exposure. It may produce an empty Library. The
operator confirms that exact safe target, and Recovery creates a new Publication whose predecessor
is the last committed `current`. Additional revocation stales an unexecuted safe Recovery Plan.

### Revocation removal

Revocation itself changes Review authority but not live files. Status immediately reports any
exposed revoked content. Normal Publication and Rollback refuse a target containing it.

`remove_revoked` plans from observed current state, removes every revoked Skill and all exposure,
and shows when human-owned desired configuration still requests the removed names. It never
silently edits `desired.json`. Exact confirmation publishes the reduced complete generation.

### Retention

Always retain:

- the current generation
- its immediate predecessor when present
- every generation referenced by an unresolved journal
- every generation required by a still-executable saved Plan
- migration recovery material until explicit retirement

Publication, Rollback, Recovery, and revoked removal never prune implicitly. A prune Plan names
exact verified unrooted generation IDs, paths, and byte counts. Apply atomically renames those
generations into generation-local managed trash; that rename is the authoritative transition. The
attempt journal then records resumable recursive deletion from trash as non-authoritative cleanup.
Reviews and observations are never pruned.

## OMP setting ownership

The concrete OMP adapter exposes:

```text
read() -> tuple[str, ...]
compare_and_set(expected, replacement) -> tuple[str, ...]
```

It uses only `omp config get`, `set`, and `reset` for `skills.customDirectories`, with isolated
`HOME` and `PI_CODING_AGENT_DIR` and cleared profile variables. It never parses, copies, hashes, or
replaces the full YAML file.

Absent and default normalize to `[]`. Reset may materialize an explicit empty array; exact key
absence and YAML formatting are outside Agent Loadout ownership. The adapter re-reads before and
after a write. Agent Loadout cannot make an independent OMP writer transactional, so operators
must not edit OMP configuration during the short owned-setting mutation.

## Application structure

The policy-centered Planner is the implementation core. It maps concrete validated inputs to one
exact Plan; it is not a generic rule engine, command bus, or plugin framework.

```text
cli
 |
 v
application coordinator
 |-- config
 |-- reviews
 |-- updates -> sources
 |-- planning
 |-- generations
 |-- inspector
 |-- Harness topology and OMP setting
 |-- applier
 +-- filesystem, integrity, paths
```

Target modules are:

- `model.py`: pure frozen domain values
- `records.py`: strict JSON primitives, canonical encoding, and domain-separated hash mechanics
- `config.py`: strict desired and locations parsing, cross-validation, canonical policy projection,
  and typed identities
- `reviews.py`: exact approval and sticky revocation authority with strict atomic persistence
- `sources.py`: Directory and pinned-Git acquisition from explicit resolved inputs, consumer
  composition, Source binding checks and selected-policy/provenance comparison
- `metadata.py`: Source-independent streaming UTF-8 prefix collection and Skill frontmatter parsing
- `integrity.py`: hash consumers and one canonical implementation of versioned node framing
- `filesystem.py`: processing-independent checked traversal, byte delivery, completion and cleanup
- `updates.py`: first-observed state, preparation, soak enforcement, and complete Review material
- `planning.py`: pure typed intents, semantic before/target Plans, derived changes, and construction
- `generations.py`: immutable generation materialization and verification
- `inspector.py`: coherent managed-state observation, fingerprints, Generation and Publication
  integrity checks, journal inspection, and Harness-topology verification without mutation policy
- `harnesses.py`: fixed discovery topology and concrete OMP setting adapter
- `application.py`: use-case coordination, authoritative loading, locking, re-observation, exact
  Plan reconstruction, Plan persistence, status assembly, and calls into the Planner and Applier
- `applier.py`: private journaled attempt execution, Generation and Publication installation,
  selector commit, restoration, settlement, revoked-content removal, and pruning
- `paths.py`, `errors.py`, `cli.py`: focused supporting modules

Current `manager.py`, `planner.py`, `staging.py`, `runtime.py`, `transactions.py`, and
`documents.py` are replaced rather than wrapped. The exact useful filesystem, integrity, and Git
object-reading code is retained behind the new responsibilities. No public test-only failure
parameter remains.

The CLI remains a thin renderer. Proposed workflows are:

```text
agent-loadout status
agent-loadout validate
agent-loadout hashes
agent-loadout prepare <provider-id> --revision <full-commit-id>
agent-loadout review <preparation-id> --approve <names...> --confirm <preparation-id>
agent-loadout plan
agent-loadout plan initialize
agent-loadout plan rollback
agent-loadout plan recover <journal-id> [--exclude-revoked]
agent-loadout plan remove-revoked
agent-loadout apply --plan <plan-id> --confirm <plan-id>
agent-loadout verify
agent-loadout schema <record-kind>
```

Exact spelling remains subordinate to workflow tests, but these operations and separation are fixed.
`validate` concerns desired and Source readiness; `verify` concerns current published state and
does not require mutable Sources or desired configuration to match.

## Error and refusal model

Expected validation and operational refusals are returned as `LoadoutError` values, not raised.
The error value has a finite `StrEnum` code, actionable message, structured details, and optional
journal and Recovery hint when those workflows exist. `config.parse_desired` returns a validated
desired policy or a value coded `INVALID_RECORD`, `UNSUPPORTED_RECORD`, or `INVALID_POLICY`.
Strict JSON decoding rejects duplicate keys and non-finite numbers before domain validation.
Required future codes cover unmanaged state, busy lock, stale Plan, unapproved or revoked trees,
pending soak, Source mismatch, unsafe trees, collisions, corrupt generations, journal mismatch,
Recovery drift, unsupported Harness topology, OMP setting drift, and I/O failure. Unexpected
programmer defects still raise exceptions.
Unsupported native filename decoding returns `UNSUPPORTED_RUNTIME` at `"$"`, rather than attributing
the process precondition to a configuration field, unsafe tree, or changed Source content.

Unsafe-tree refusals escape included filesystem entry names as ASCII, so non-UTF-8 names and control
characters cannot disrupt UTF-8 diagnostics.

Argparse usage errors return 2, returned operational refusals return 1, and success or semantic
no-op returns 0. JSON output exposes the same structured code. Tests assert codes and observable
state, not incidental prose.

There is no force bypass for trust, identity, unsupported formats, foreign path ownership, partial
unmanaged state, or Recovery drift.

## Clean migration from v0.4.0

### 1. Capture the deployed baseline

Before source implementation changes affect the installed tool, capture and verify:

- exact deployed desired catalog and evidence semantics
- every selected name, Provider, tree ID, Source origin, revision, and path
- equality among selected Sources, installed bodies, and live documents
- current Loadout membership and discovery topology
- existing transaction, generated roots, lock inode, Claude root, and semantic OMP array
- every resolved Directory Provider root and the exact state-root/catalog.lock binding

Commits `b8cc66b` and `08f9bd0` identify code and documentation history only. They do not contain
the external deployed Skill inventory and cannot establish Review subjects.

Every Git Source must receive an explicit initial soak duration before migration configuration is
complete.

### 2. Implement privately

Develop the replacement against isolated homes and new-layout fixtures. The installed v0.4.0
tool and real home remain unchanged. There is no dual-read, dual-write, alias, or normal-runtime
compatibility layer.

Retain the tree-hash v2 algorithm and useful no-follow filesystem and Git-object logic. Replace old
module ownership and tests rather than retaining six-target lifecycle concepts.

### 3. Prove actual Harness topology and crash behavior

Before touching the real home:

- run fresh and retargeted discovery through the complete stable-root -> `current` -> Publication
  wrapper -> generation View chain on installed OMP and Claude versions
- preserve the recorded Codex and Gemini checks, then repeat them through the final wrapper chain
- inspect complete relative assets, names, Provider precedence, and duplicates
- verify OMP setting changes preserve unrelated configuration
- verify interrupted OMP set/reset behavior when `current` is absent
- prove atomic selector replacement and parent-directory synchronization on the actual filesystem
- inject failure before and after every durable operation and Recovery operation, including the
  `current` commit point

AL-CHECK-004 verifies the final wrapper chain on installed Gemini, Codex, OMP, and Claude versions
at their documented reload boundaries. AL-CHECK-005 verifies interrupted OMP configuration with
absent `current`, atomic selector visibility, and explicit parent synchronization in an isolated
home.
Implementation must still verify complete assets and precedence, inject every durable-operation
failure, and run platform-specific filesystem durability acceptance; user-space tests do not prove
survival of an actual kernel or power loss.

If OMP cannot consume the preferred selector topology, stop for an explicit design decision. A full
custom View cannot hide an old native shared root. Do not weaken the consistency claim silently.

### 4. Import baseline trust explicitly

A one-shot migration executable builds an immutable receipt containing:

- exact deployed baseline subjects and tree IDs
- verified Source provenance
- canonical digests of old desired and live records
- old runtime fingerprint and topology
- imported Review records
- unresolved legacy alternatives
- generated desired ID
- generated locations ID and resolved Directory root map
- complete migration backup inventory
- exact confirmation Plan ID

The operator confirms that exact subject list once. Imported Reviews use `baseline_import` and state
this is a new starting trust decision, not evidence of historical file-by-file Review. Every new or
changed third-party hash uses normal preparation afterward.

The import is idempotent for the exact same receipt and refuses divergent reruns. First-observed
times start honestly at migration; they are not backdated from Git or old labels.

### 5. Perform one journaled layout cutover

Quiesce Harness reloads and stop using the old CLI. Keep the existing lock inode. Preserve verified
old generated roots and the previous semantic OMP array in non-discoverable migration recovery
state.

Install the replacement CLI snapshot before cutover. Its normal lifecycle commands refuse the old
layout; only its one-shot migrator may operate until migration completes.

Build and verify the complete first generation and Publication wrapper. The confirmed migration Plan
then journals every operation that:

- moves old generated roots and old live documents out of discovery
- installs converted portable desired policy and machine-local Directory bindings
- installs private trust, observation, Plan, journal, and receipt state under the preserved state
  root
- installs stable shared and Claude roots while `current` is absent
- changes only the owned OMP array
- creates and synchronizes `current` last as the sole migration commit point

There is no period in which old and new tools may publish concurrently and no live legacy aliases. A
crash before `current` restores the exact old layout and OMP setting; a crash after durable
`current` settles committed success. The one-shot migrator alone understands old-layout
restoration. Normal new lifecycle code rejects layout version 2.

### 6. Verify and terminate migration machinery

Verify the new generation, actual Harness discovery, complete assets, initialization semantics, a
new-layout change, Rollback, reapply, and migration Recovery.

Then:

- replace the historical `docs/architecture.md` with the verified current architecture
- update layout and security documentation and changelog
- delete superseded source modules, schemas, tests, paths, terminology, and one-shot migration code
- reinstall the final package after deleting the one-shot migration entry point
- retain the immutable migration receipt and non-discoverable backup until explicit deletion
  approval

The old v0.4.0 executable may be restored only together with verified old-layout restoration.
Once new operational changes exist, do not run it against new state.

## Finding termination

The rewrite must close every recorded finding:

- AL-001: strict filename, decoded ID, referenced Plan, and recomputed journal identity agreement
- AL-002: canonical semantic generated documents
- AL-003: internal fault seams rather than public `fail_phase`
- AL-004: authoritative format constants
- AL-005: `StrEnum` and deletion of obsolete enums
- AL-006: explicit clean absence and initialization
- AL-007: setting-only OMP ownership
- AL-008: assisted exact update preparation and Review
- AL-009: persistent first-observed soaking
- AL-010: remove Bundle terminology
- AL-011: explicit Library and Loadout
- AL-012: separate Provider and Source
- AL-013: separate trust, provenance, compatibility, and lifecycle
- AL-014: replace Candidate with preparation, alternative, or collision language
- AL-015: Loadout membership and concrete Harness views
- AL-016: exact saved Plan confirmation
- AL-017: separate desired, Reviews, observations, preparations, and provenance records
- AL-018: explicit fingerprints, retained generations, targets, and operations
- AL-019: immutable generation-local view targets

A finding moves to resolved only after implementation and focused behavioral proof.

## Required behavioral proof

The replacement must prove at least:

- formatting-only desired edits are no-ops while every semantic mutation appears in the Plan
- all relevant state, Source, topology, OMP, and required-approval drift stales a saved Plan;
  unrelated Review activity does not
- clean initialization, partial-state refusal, empty Library, and null-predecessor Rollback refusal
- available-unexposed and archived-unexposed retention
- selected-only collision publication and complete Provider change
- old retained Views still resolve old bytes after update, removal, and Provider switch
- complete wrapper-chain discovery and atomic retargeting on installed OMP, Claude, Codex, and
  Gemini
- Source worktree independence, complete assets and modes, and unsafe-tree refusal
- normalized-equivalent Git URL spellings are no-ops, while a real origin change starts a new
  observation and requires explicit provenance Review even when commit and Skill tree are unchanged
- Provider changes, rewritten commits, and Skill path moves appear as exact provenance changes;
  cache relocation does not alter provenance or observation age
- retained generations verify and Rollback from immutable provenance after current Source relocation
  or removal, without network access
- exact approval requirements and sticky revocation across Provider or name changes
- baseline import exactness, idempotence, and one-time availability
- first-observed soak boundaries, retries, clock rollback, and policy changes
- crash before `current` restores the before-state; crash after durable `current` settles success
- crash and Recovery before and after every other durable operation
- desired and Source independence of Rollback and Recovery
- revoked predecessor refusal and confirmed safe Recovery
- OMP unrelated-setting preservation, interrupted set/reset handling, and semantic array restoration
- selector replacement and parent-directory synchronization on the actual filesystem
- retention roots and exact confirmed pruning
- installed OMP, Claude, Codex, and Gemini discovery at documented reload boundaries

## Inputs required before real migration

The architecture is implementable without additional design choices. Real migration still requires:

1. An explicit `minimum_soak_seconds` for every Git Source.
2. Confirmation of the generated exact deployed baseline Review subject list.
3. Successful OMP and Claude discovery through the final Publication-wrapper selector chain.
4. Successful OMP interrupted set/reset and actual-filesystem selector durability gates.

Failure of the OMP topology gate is a new design input, not permission to silently use mixed native
shared and custom roots.
