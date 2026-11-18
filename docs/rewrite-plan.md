# Agent Loadout Rewrite Plan

## Status

This document defines the accepted complete target design and a later manual changeover from v0.4.0.
The target uses desired/locations schema 2, generation layout 4 and tree-hash version 2.
`CONTEXT.md` remains authoritative for domain language, `docs/audit.md` remains authoritative for
accepted product decisions and unresolved findings, and the LikeC4 sources under `architecture/`
remain authoritative for modeled architecture relationships and generated views.

The `rewrite` worktree implements schema-1 policy values/parsers and read-only Directory inspection.
The complete schema-2/lifecycle design is modeled before further runtime coding; it is not an
implementation claim. There is no runnable rewrite CLI or Publication machinery. Development and
future acceptance use isolated homes. Verified backups and explicit manual preparation precede
real-home use.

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
- Applying a Plan refuses drift in its relevant desired/Source requirements, exact approval
  witnesses, topology, owned OMP settings or managed runtime state. Unrelated valid inputs and
  completed-approval soak policy do not stale it.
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
  "schema_version": 2,
  "sources": {},
  "library": {},
  "loadout": {
    "shared": [],
    "additions": {"coding": [], "research": []}
  }
}
```

`locations.json` owns machine-local acquisition and Harness integration bindings:

```json
{
  "schema_version": 2,
  "directory_roots": {},
  "harness_bindings": {
    "shared-user": {
      "kind": "view_link",
      "path": "/home/example/.agents/skills",
      "view": {"kind": "shared"}
    },
    "claude-personal": {
      "kind": "claude_home",
      "home": "/home/example",
      "addition_set": "coding"
    },
    "omp-main": {
      "kind": "omp_profile",
      "home": "/home/example",
      "agent_directory": "/home/example/.omp/agent",
      "addition_set": "research"
    }
  }
}
```

Unknown fields, duplicate JSON keys, non-finite numbers, invalid names, and unsupported versions are
errors. The parser, not a permissive JSON Schema interpreter, is authoritative. Packaged schemas
must match parser behavior and are tested as contract fixtures.

#### Providers and Sources

Provider is the clean, stable identity of the person or organization accountable for supplied Skill
content. Desired schema version 2 supports exactly one configured Source per Provider. The `sources`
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
  "schema_version": 2,
  "directory_roots": {
    "local-provider": "/absolute/path/to/skill-root"
  },
  "harness_bindings": {}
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

The example wait is illustrative. Every Git Source requires an explicit nonnegative value; the
implementation supplies no silent default. Source definitions contain no moving selected revision
or user-selected cache path.

The in-memory `GitPolicy.minimum_soak` is a `datetime.timedelta`; portable JSON keeps an explicit
nonnegative integer `minimum_soak_seconds`. Configuration parsing converts that boundary value
once and refuses values it cannot represent exactly as whole seconds.

`skill_roots` narrows Git discovery. For example, `["skills"]` scans `skills/`: a selected
`skills/reviewer` path is inside the boundary, while `docs/reviewer` is outside it. `["."]` scans
the entire repository. Directory Sources instead have a machine root in `locations.json`, not
`skill_roots`.

Provider and Source remain distinct concepts even though their schema-2 address is shared. The
Provider identifies accountability; desired Source policy describes acquisition kind; machine-local
locations finish resolving Directory acquisition. A configuration change never rewrites resolved
provenance stored in Reviews, Plans, generations, or Publications.

Source and location invariants are:

- Provider IDs are globally unique clean names.
- `directory_roots` contains exactly the configured Directory Providers and no Git or unknown keys.
- An absent `locations.json` means empty machine bindings only when there are no Directory Sources.
  It never implicitly installs native roots; removing existing bindings is still a confirmed Plan.
- Directory roots are normalised absolute real POSIX directories when inspected. Literal backslashes
  are allowed in machine-local root names; portable relative selection paths remain stricter.
- There is no fallback search, path template, Provider-name-derived path, environment overlay, or
  precedence stack for Directory roots.
- Git origins use a narrowly normalised credential-free HTTPS URL.
  Parsing requires an ASCII host and repository path, valid DNS labels or an IPv6 literal.
  Bracketed authorities select IPv6 validation; unsupported literals refuse instead of becoming
  DNS origins. Credentials, controls, whitespace, percent-encoded paths, queries and fragments
  refuse. Scheme/host lowercasing, IPv6 compression and default HTTPS port/trailing-slash removal
  preserve supported origins; other ports and normalised paths remain part of Source identity.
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

Schema version 2 deliberately does not support several simultaneous Sources for one Provider. If a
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
migration would not rewrite history. Version 2 reserves no speculative scope, alias, mirror, or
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
configured Source and is not duplicated. Desired schema version 2 fixes tree-hash version 2;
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

In the target, `resolve_selected_skill` is the pure Source-owned projection from checked policy to
one exact expected subject. Its Git revision request derives from that subject, not from a second
Application lookup. Application can group acquisitions before any reader exists. Under the final
guard it runs the same resolver on fresh inputs, checks relevant expectations by selected key and
borrows only already-matching sessions. A changed pair never triggers fetch or retry under the
guard. This is not the inventory route used by Prepare or the broader diagnostics of `hashes`.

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

The one portable cross-Harness Loadout contains a shared name set and named addition sets:

```json
{
  "loadout": {
    "shared": ["skill-a"],
    "additions": {
      "coding": ["skill-b"],
      "research": ["skill-c"]
    }
  }
}
```

Every array is a sorted unique name set. Shared is disjoint from each addition set; addition sets
may overlap each other. Every selected name exists in the one Library and is available. Group IDs
are clean string keys, not Provider identities, machine-profile IDs or adapter class names.

The closed `ViewSelection` values are `Shared`, `Additions(group)` and `Effective(group)`.
Effective means shared union the named addition set. All portable groups, even empty or locally
unbound groups, belong to the complete Generation Loadout. The descriptor stores this Loadout once;
View membership and relative link text are derived, not a second stored policy.

#### Harness bindings

`MachineBindings` replaces the implemented schema-1 `DirectoryLocations` at the target cutover.
It contains `directory_roots` and `harness_bindings`; the latter maps clean binding-instance IDs to
one of three correlated records:

- `ViewLinkBinding(path, selection)`: one explicit destination and a `ViewSelection`. It guarantees
  the exact generated link, not native discovery or launcher configuration for an arbitrary client.
- `ClaudeHomeBinding(home, addition_set)`: derive `home/.claude/skills` and force the complete
  effective View. No undocumented Claude configuration-directory override is invented.
- `OmpProfileBinding(home, agent_directory, addition_set)`: derive the native `home/.agents/skills`
  Shared root and use the native CLI for the profile-scoped additions-only custom directory.
  `agent_directory` is the `PI_CODING_AGENT_DIR` scope, not the native shared root.

`home` is a real launch HOME, not a request to provision a user account. The operator must launch
the actual client in that context. Binding-instance IDs and portable addition-set IDs have distinct
roles: several profiles may use one group, and one native kind may have several groups. An empty
binding map means no requested local exposure, not fallback to historical fixed destinations.

Resolve physical resources once. Identical destination/selector pairs may share one leaf while
retaining all owning binding IDs; conflicting selectors refuse even if their current members match.
OMP always requires native Shared plus its profile extras. Multiple profiles sharing HOME share
that native leaf but may have distinct settings scopes and addition sets. A native scope cannot have
conflicting HOME or target-array identities.

Reject aliases, nested owned leaves, authority/runtime/lock overlap, foreign existing directories
or links, and replacement of selected Source payloads. Broad unused Source roots do not make every
unrelated destination invalid. Generic destination parents must exist; fixed native parent creation
is an exact journaled operation, never arbitrary home-directory chmod or deletion.

Readiness canonicalizes the supplied binding policies once and returns that immutable map, with
IDs derived from its keys. One private pure `_project_bindings` lowers both readiness inputs and
recorded topology through the same per-kind geometry and shared owner/conflict aggregation.
`resolve_topology(paths, binding, readiness)` only correlates that complete projection and binds
the same map to the installation ID; it performs no second readiness pass and stores no measured
evidence. Projection equality does not prove freshness: Application supplies the same current
policy/Loadout/selected payload inputs and paths within each admitted reconstruction, then makes
independent guarded observations. Readiness never survives release, staging or reacquisition.

Readiness checks placement, not whether the prospective selector already owns a leaf. For a
handoff, observe the named before and target sides: lower each independently, then join by freshly
checked root address or exact native setting context. Same-side owner disagreement still refuses.
A changed selector at the same checked address is one retarget, not two measured roots or a
remove/add gap. Reuse one measured preimage and derive the target from its own policy; the scope
anchor is the before spec where present, otherwise the target spec. Compare against installed
before-state or exact folded attempt evidence, not whichever side happens to match.
PublishDesired and Rollback save the verified selected wrapper's topology with the exact before
Publication reference and admitted union, once in `ManagedPlanBefore`. The installed subset must
agree with the installed observation; target-only scopes retain actual pre-arrays and root
evidence. The Plan identity binds both topology sides and the preimage. Journal validation uses
these typed values and the same captured paths, not a digest or a live historical wrapper read.

Changing bindings can reuse an identical Generation but still requires a Plan and new Publication.
Adding, retiring or retargeting roots/settings requires an explicit quiescent handoff over the union
of old/new resources. Only `current` selection is atomic, not the whole multi-root handoff.

Retiring an OMP scope detaches its managed `skills.customDirectories` value to semantic `[]`,
explicitly shown and confirmed in the Plan. There is no hidden pre-tool baseline store or historical
array restoration. Before-commit Recovery still restores the exact pre-transition array. Other OMP
settings are untouched. Shared discovery may remain when another binding still owns that leaf;
removing one binding is not a promise to disable a native client's other discovery mechanisms.

#### Desired identity

`desired_id` identifies the complete canonical portable document; `locations_id` identifies the
complete canonical machine-binding document. Target domains are `agent-loadout-desired-v2` and
`agent-loadout-locations-v2`, each followed by NUL and canonical UTF-8 JSON. The implemented v1
domains/vectors remain as-built evidence until the later clean runtime cutover.

Object keys are sorted; optional empty fields are omitted as specified; there is no insignificant
whitespace, ASCII escape rewriting, BOM or trailing newline in identity bytes. Non-finite numbers
and Unicode surrogates refuse. An emitted document may append one newline outside its hash.
Absent and explicitly empty machine documents have the same allowed empty semantics.

Git `skill_roots` and Library `former_names` keep authored order. Loadout name arrays are sorted
sets, and group/binding map key order has no semantic precedence. A new binding-instance ID changes
topology identity, not Generation bytes. Portable groups remain identity-bearing even if unbound.

Whole-document IDs are reports/proposal identities, NOT saved Plan requirements. Planning owns one
relevant projection: the complete target Library/Loadout and topology, used Source constraints and
ordered roots not already in immutable target provenance, and used Directory roots. It excludes
unused Providers/roots, soak, observations, clock, cache/preparation paths, rejection history
and unrelated Review facts. Exact bound approval IDs are checked separately without reselection.
Relevant content/provenance/policy/topology drift stales a Plan; changing only completed-approval
soak policy or unrelated valid inputs does not.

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
- the exact confirmed preparation ID supporting creation of that approval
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

`Approval` stores `subject`, `preparation_id` and `recorded_at` directly; there is no basis union or
import discriminator. Retrying the same logical subject/preparation pair reuses the original fact,
time and ID. Completed matching exact-subject authority may be reused without a new fact or re-soak,
preserving its original preparation reference. That reference is historical evidence, not a
continuing requirement to reopen preparation material during authorization.

Source equality is necessary evidence, not approval. A revocation is sticky for the versioned tree
hash regardless of Provider, name, or Source and cannot be undone by a supported command. Rejection
does not change current authority and remains in immutable preparation history instead.

Saved Plans bind the exact derived approval IDs required by their finite target Library. Apply
requires those approvals to remain present and every target tree to remain absent from current
revocations. Unrelated approval, rejection, or revocation activity does not stale the Plan.

Every ordinary approval, including self-authored Directory content, requires exact retained
preparation material and explicit Review confirmation. Directory kind never proves ownership, and
there is no ownership shortcut, self-attestation or imported approval route.
Directory Review has no Git soak; the ordinary Git route keeps observation/clock/soak gates.

Fresh planning chooses a deterministic exact matching approval, using the least derived ID.
Replay validates each saved ID against its exact target subject and current revocations; it never
substitutes a newer/preferred matching approval. A missing bound fact refuses even when another
matching approval exists. Authorization precedes semantic no-op detection.

Authority persistence outcomes are explicit. If replacement is visible but synchronization or
response delivery fails, report the intended record/fact identity and old/new/unknown observation;
do not claim approval definitely did not happen. Resolve exact after-state under the guard and
synchronize before acknowledgement. Identical logical retry reuses the original fact/ID/time;
never compensate by deleting a possibly committed approval, revocation or observation.

The tool atomically replaces and synchronizes the complete file while holding the lifecycle lock,
but supported operations only add facts. Ordinary preparation-backed approval appends the complete
eligible missing-subject set all-or-none; one failing new subject prevents any partial batch.

#### Approval ownership and ordering

Application confirms the preparation, resolves exact selectable proposed item keys, loads current
checked desired/machine values and validates the COMPLETE configuration proposal before calling
`reviews.approve`. This includes unchanged/AlreadyApplied proposals. It forwards those existing
values and the `utc_clock` callable without sampling it, classifying authority or loading
observations. Private `_LoadedConfiguration` does not cross the module interface.

Reviews strictly reads authority first within `approve`, independently validates confirmation and
every requested subject/material role, and checks sticky revocation for ALL requested trees before
reuse. It alone derives the missing set. Exact retries preserve facts/times/IDs; other matching
exact-subject witnesses use deterministic derived-ID selection. IDs remain associated with exact
subjects, not a name-keyed map, so approved alternatives select no configuration winner.

| Case          | Inputs / gate                        | Effects / clock                      |
| ------------- | ------------------------------------ | ------------------------------------ |
| Exact reuse   | No Source/observation eligibility.   | Exact sync; no clock or replacement. |
| New Directory | Current kind/root; no observations.  | One UTC after eligibility; no floor. |
| New Git       | Observations + current policy + UTC. | Same UTC for floor and batch.        |

For missing facts, the existing pure Updates eligibility gate owns comparison of
`body.proposed_inventory.scope` with the checked configuration: Provider/kind, Directory root, or
Git origin and ORDERED roots plus current `GitPolicy.minimum_soak`. It does not look up current
selected Library entries, reconstruct another CaptureSpec, read Source bytes or acquire a session.
Its `current_source` result retains the prepared scope only after proving relevant configured
fields match; proposed revision/explicit paths remain preparation-owned facts.

Only new Git facts read strict observations, then sample UTC once and check Source drift, exact
observation association, rollback and current wait. Historical `prepared_minimum_soak` is never
eligibility authority. Directory samples UTC only after its pure gate, for explanatory timestamps.
After every missing fact is eligible, complete the write-time authority/base check and prepare the
entire batch BEFORE dependent writes. New Git floor durability precedes ONE all-or-none authority
replacement; reuse and Directory invoke no floor operation. A durable floor may survive a later
authority failure; never compensate or claim the entire invocation effect-free.

Public refusal order is confirmation/material/keys, configuration/complete proposal, then
authority and required trust/eligibility gates. This deliberately replaces the old planned
authority preflight before proposal. Proposal refusal calls no approval, observation, clock or
dependent write. Exact reuse skips eligibility, not public proposal validity. Application maps
existing write results to its resource-free report with the SAME precomputed proposal and closes
retained borrowers before callback finalisation. Reject, current authorisation and saved-Plan
witness dependencies remain unchanged.

Approval and revocation both confirm exact authority durability before acknowledging reuse.
They synchronise and recheck the same verified entry without replacing it. Ordinary authority
reads still report checked visibility, not confirmation of a previous write.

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
restarts affected soak periods rather than inventing historical times. There is no import or
manual-changeover exemption from the ordinary approval rules.

Repair takes the single authored damage ID from `--confirm`. Updates compares it with a freshly
checked missing or corrupt record, retains that exact replacement preimage, then samples UTC.
A diagnostic from an earlier read cannot authorise replacement; healthy, changed, unsupported
or unreadable state stops before the clock sample or write.

For a new origin/revision, record a conservative serialized local UTC sample after exact acquisition
and identity verification. Durably advance floor before dependent new approvals. A failed later
preparation leaves this true observation intact. Compare `now - first_observed_at >= minimum_soak`,
not overflow-prone `first + wait`; remaining duration need not be a representable future datetime.

### Prepared updates

Review material is durable private state, not an evictable cache:

```text
$XDG_STATE_HOME/agent-loadout/preparations/<preparation-id>/
  preparation.json
  material/
  decisions/       # Separate append-only rejection history.
```

Every preparation records:

- Source kind, Provider, selected path, and exact current and proposed resolved provenance
- complete before and proposed Skill inventories over explicitly declared Review/scan scopes
- every added, removed, changed, renamed, and colliding clean name
- complete file entry manifests including type, mode, length, and digest
- full safe textual diffs and inspectable binary identities and bodies
- explicit rename decisions rather than inferred authority
- for relocation, old and new Git origins or Directory roots, affected Library names, and proof of
  equal or changed path, tree, file, and mode identities
- one hash binding all Review material

`PreparationBody.choices` is the sole sealed decision owner. Runtime preparation requests carry
authored build inputs but are never persisted whole; `proposed_inventory.scope` already owns the
resolved capture context, including empty inventories. Build resolves authored references once.
Retained verification checks those canonical keys without reselection, and proposal generation
reads choices from the verified body rather than accepting another copy.

Before material is the affected selected Library from one independently verified published
Generation, including archived/unexposed entries and explicitly affected cross-Provider subjects.
The full Library index supplies collision context; unrelated payloads are not falsely reported as
removals. Clean initial absence provides an empty before Library. Unpublished desired entries are
claims, not installed baseline evidence. Per-Skill old Git revisions remain independent.
Following [the private phase contract](#private-application-catalog-phases), Application opens one
checked `RetainedMaterial` lease for exactly those affected names only AFTER successful initial
scope finalisation and lends it to the unlocked builder. Its synchronous
`copy_tree(name, destination, file_consumer_factory=..., directory_consumer_factory=...)` is the
actual byte producer and returns the original descriptor-owned `SkillSubject` plus the completed
processing result. It checks the live lease, permitted name and original store/root/subject binding
before and after the shared native copy. No per-tree locator or root-fd accessor supplies bytes,
and no old Source is fetched. Empty affected scope needs no fake lease. Application closes the
lease on every build return, refusal, exception or cancellation after copy scopes unwind.

`read_preparation` verifies immutable body/material and safe fixed wrapper geometry, including the
bound private real `decisions` directory. It does not enumerate or parse rejection-history entries
as a material-access prerequisite. The private Updates `_read_rejections` reader is used only by
history inspection, while the verified preparation lease is live. It returns complete validated
history in derived-record-ID order or a history refusal, never filtered partial history.

An `Inspected` report retains intact body/material if that separate history read fails, exposes the
history refusal instead of an invented empty history, and exits 1. Approval, prepared-byte copying
and same-ID immutable verification do not invoke the history reader. A rejection append validates
its requested subjects, safe namespace and exact retry occupant, not unrelated prior contents.

The timestamp is part of a rejection event's identity. An exact retry keeps it; a submission
with a new timestamp is a different event. A matching occupant is reusable only after exact
entry synchronisation and recheck. Verification alone cannot settle an earlier uncertain
append. Reuse never rewrites the entry or scans unrelated history. A failed check or sync
preserves the actual refusal or uncertainty; a later close failure preserves an already
durable event in the existing Rejected report with ordered finalisation errors.

The proposed inventory includes bounded Source discovery plus explicit selection paths. Automatic
discovery stops below an immediate regular root `SKILL.md`; capture still checks its entire payload.
Explicit nested selections remain legal. Retain path/name alternatives; never choose by scan order.
Historical unselected upstream inventories are not invented when old origins are unavailable.

Raw manifest paths are byte-component tuples encoded as canonical padded base64 component arrays;
the root is `[]`. Refuse empty, slash, NUL, dot and dot-dot components. This is reversible identity,
not lossy display escaping. File records contain path, mode, length and content SHA-256; directory
records include root/empty directories. Reconstruct tree-hash-v2 ordering from decoded
UTF-8/surrogateescape names, never base64 or raw-byte lexical order.

A Git preparation additionally records the explicitly requested full commit ID, first-observation
record and its preparation-time minimum soak. Application captures the checked initial Git
policy's `minimum_soak` in `GitPreparation` under the initial guard, before acquisition/build.
The builder retains that one historical `prepared_minimum_soak` in Git observation evidence.
Canonical JSON stores only `prepared_minimum_soak_seconds`: an integer excluding bool in
`0..86_399_999_999_999`, encoded exactly as `days * 86400 + seconds` with zero microseconds,
never floating-point conversion. The builder loads no policy, derives no wait from acquisition
and never copies the whole request.
Wait-only policy drift does not stale capture or installation, nor overwrite the frozen value.
Current configuration validity and other Source/baseline checks still apply.

Retained reading validates that evidence's shape/range without current policy. It is historical
context, never a later eligibility input: NEW approval uses the current configured wait; completed
approvals and saved Plans do not re-soak. Existing preparation identity includes its sealed
evidence, so a newly captured different wait may produce another preparation ID without making
older retained material invalid. A Directory preparation has no Git observation or soak field.

Preparation does not edit human configuration, approve content, create a Plan, or publish. Git
approval is unavailable until the current configured wait has elapsed; Directory approval has no
soak gate. Approval records exact trust and emits complete canonical proposed changes:

- content or Git provenance changes propose affected `desired.json` entries
- an unapplied Directory root change proposes `locations.json`; exact approval reuse can
  complete that Review without a new root eligibility check
- changes still needed in both documents propose both

For the first approval at a relocated Directory root, author the new root before Prepare and
keep it configured through Review. If the root is the only change, Review reports `AlreadyApplied`
with the old/new provenance comparison intact; `desired.json` is unchanged. Reverting the root
before Review makes a new approval ineligible, even when the tree hash did not change.

Planning separately rechecks the authored documents and exact approval. It accepts the proposed
selection only after the operator applies any remaining edits to their owning documents.

Inventory and selected-content interfaces have different coverage. `bind_inventory(CaptureSpec)`
is the one inert Source-owned factory for genuine discovery workflows. Directory definitions
provide an immediately usable reader; Git definitions project a real revision-only acquisition
request and bind a matching LIVE session. `BoundInventorySource` owns inspection, private capture
and full revalidation over its complete declared scope plus explicit paths. Updates receives that
reader, not raw Git object mechanics. Directory operations own real checked native handles per call,
without dummy contexts or completion; Git readers borrow and expire with their session.

Selected validation and desired/Initialize replay instead use the target `inspect_skill` facade
and existing one-selected-tree observation interface. They inspect every selected payload, including
archived/unexposed entries, but do not discover or reject unrelated unselected payload siblings.
Git ancestor object framing/identity is still verified; selecting `"."` includes every descendant.
The implemented schema-1 Directory facade remains honest baseline evidence, not claimed Git support.

`GitRevisionSpec(repository, revision)` contains only the checked real origin/full OID needed for
acquisition. It is a runtime request, not supply proof, discovery context or persisted snapshot.
Application reuses one operation-local acquisition per exact normalized origin/OID across selected
entries and separately bound inventory queries; mixed OIDs remain distinct. No fabricated roots,
CaptureSpec, global cache manager or per-Skill fetch is introduced. Genuine Git observation ordering
and pure eligibility stay with Application/Updates/Reviews; readers grant no trust or elapsed age.

Source-backed generation material uses typed `SourceMaterial` bindings. Directory material carries
its real provenance; Git material borrows the matching LIVE session and selected path, deriving
origin/revision from that session rather than copying another subject. Source-owned
`materialize_skill(subject, destination, source)` copies the complete selection and compares
its subject/provenance. It independently verifies the destination; no discovery/acquisition/close.
`GenerationMaterial` is the closed runtime-only sum `Source(SourceMaterial)` or
`Retained(borrowed RetainedMaterial)`. Generations does not branch on Directory versus Git.
`PreparedTreeRef` is only an Updates/Review inspection locator, never a generation input.
There is no `RetainedTreeRef` or persisted per-name material route map.

Application derives the entire material map from the saved intent and target. Every newly staged
Desired/Initialize Library name uses Source, including archived/unexposed entries. RemoveRevoked
and safe Recovery copy only the exact saved before/input generation's surviving names, with no
Source fallback. Rollback uses its whole verified retained predecessor and does not stage.
Permitted non-Initialize same-ID whole-generation reuse requires separate complete verification;
it is not partial per-name reuse and never exempts Initialize from installed-absence proof.
Before any new attempt can claim a staged Generation, check the exact destination slot is absent
under the final guard. Initialise uses the already checked runtime absence. If another attempt
installed the same ID while staging was unlocked, refuse before journal creation; do not adopt it
or change the staged route to reuse. Keep the stage caller-owned and still use NOREPLACE at install.

#### Private destination writing

The following mutation interface is planned, not part of the implemented read-only Directory route.
Filesystem `copy_tree` and `inspect_tree` share one checked native walker. The explicit
`open_tree_destination(stage: OwnedStage, slot: tuple[bytes, ...])` context creates an absent root
provisionally `0700` below a live private stage. Its internally generated slot is nonempty and
confined; components exclude empty, slash, NUL, dot and dot-dot. `PrivateTreeDestination` exposes
`child_directory(raw, mode)` and explicit `seal(mode)`, not a caller-owned child-file protocol.
Native and retained copy and the Git object walker use the SAME file operation:

```text
filesystem.write_stream[Result](
    destination: PrivateTreeDestination, raw: bytes, mode: int,
    chunks: Iterable[bytes], consumer: FileConsumer[Result]
) -> Result
```

`write_stream` borrows the parent tree destination, producer and consumer synchronously. It owns
the exclusive child-file writer and every output descriptor. `child_file` and
`PrivateFileDestination` are filesystem-private mechanics, not a Source borrowing interface.
Sources never creates a file writer or calls file `seal()` across that interface.

| Point             | Required action                        | Failure / ownership              |
| ----------------- | -------------------------------------- | -------------------------------- |
| Entry             | Validate parent, leaf and mode.        | No child or producer read.       |
| Creation          | Create absent no-follow child.         | Close partial owned output fds.  |
| Each chunk        | Write ALL bytes, THEN update.          | Stop; skip seal and finish.      |
| Producer complete | Validate EOF/stability or Git framing. | Stop; skip seal and finish.      |
| File seal         | Apply bound mode; sync; recheck.       | Skip finish; close owned fds.    |
| Finish            | Retain consumer Result privately.      | No accepted Result; close fds.   |
| Output closure    | Close ALL owned output fds once.       | No accepted Result on failure.   |
| Return            | Output closure has succeeded.          | Producer closure still required. |

Native producer completion requires full EOF AND stability against the ORIGINAL checked-entry
baseline. A private generator invokes the same captured-baseline validator before exhaustion and
again at normal checked-scope exit. The current `_read_chunks` reaches raw EOF before
`_open_checked_entry` validates at exit; passing that iterator unchanged would violate this order.
There is no second walker, replacement baseline, payload pass or caller validation flag. Git
completion requires exact body length, trailer and recomputed object ID, not process stdout EOF.

Native failures and precise Source-private stream-failure carriers reach their semantic owner for
attribution; error values are never raised or yielded. Arbitrary exceptions/cancellation remain
original across secondary closure. No failed producer is drained or resumed. The writer neither
deletes bytes nor closes its borrowed parent, stage, producer scope or Source session.

The returned file result remains provisional until its owner validates and closes required
producer/read scopes, before parent `add` or enclosing acceptance. Directory/root seal is explicit:
validated children must be sealed AND closed, source stability must pass, and child-before-parent
synchronisation and binding checks precede directory `finish()`. Native copy preserves checked
modes; Git supplies `0755` directories and `0644`/`0755` files. Context exit never implicitly
seals or deletes bytes; partial effects remain under the semantic owner's disposal decision.

Sources composes manifest/hash/metadata processing and independently verifies its destination.
Updates and Generations retain their independent complete-destination/candidate reread contracts.
Input hashing or file/directory seal alone is neither destination verification nor Git acquisition
success. Application still owns terminal SourceSession completion: final Plan/Desired/Initialize
callbacks close/check Sources under the SAME guard BEFORE Inputs, planning, reconstruction or
attempt protection. Preparation's later post-install Source diagnostics remain distinct and
unchanged. No Source observation becomes retained or approved data.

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

The body is a closed sum of six correlated intent/target families:

- `publish_desired`: managed before-state to complete Generation/topology target.
- `initialize`: proven absent runtime to first Publication with no predecessor.
- `rollback`: managed before-state to its immediate retained predecessor and recorded topology.
- `recover`: exact checkpoint to restore, settle, safe reduction, prune or receipt completion.
- `remove_revoked`: observed current Library minus every relevant revoked tree and its exposure.
- `prune`: finite verified unrooted Generation operands, not a Publication target.

Each family accepts only its relevant typed inputs; no optional target/desired/recovery field bag
or hidden I/O loader is permitted.

A Plan ID is a domain-separated canonical hash of the complete identity-bearing body. `recorded_at`
does not affect identity. Replanning from identical bound inputs produces the same Plan ID. Changing
the before-state, target, relevant requirements, or lifecycle semantics produces a different ID.

Application uses one private `_save_plan` for all six intents, under the same held guard.
It creates only at checked absence, with a no-replace write, and never overwrites a Plan.
For an occupied slot, use the shared strict reader and require the requested identity, binding
and exact canonical body. Compare neither the hash alone nor the whole record envelope.
Synchronise and recheck that exact existing entry, then return its original `PlanRecord`
and timestamp without claiming a new write. A corrupt, different, changed or unreadable
occupant refuses. An unexpected no-replace conflict or uncertain save stops confirmation.

The report uses the actual durable record returned by the save. If closing an owned scope
fails after durability is established, preserve the record in the complete report with
ordered finalisation failures; the command still cannot proceed to confirmation.

Plans do not persist a second change model or a low-level operation program. CLI changes derive from
the immutable before and target descriptors. Apply derives fixed operations according to the bound
lifecycle-semantics version. This keeps the semantic transition as the only approval authority.

`describe_changes(body, inputs)` receives the SAME finalized matching intent-specific Inputs used
to construct the body. Full before descriptors, Recovery evidence and prune witnesses come from
those immutable values, not a fingerprint assumed to contain them. This is pure projection:
no second planning pass, CLI reload, live handle or additional persisted before/Changes copy.
Publication reports carry complete before/after `GenerationSkill` values, so a former-name-only edit
is visible without another parallel list of metadata fields.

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

Installed `Absent` establishes visible bound runtime/store/selector absence; `Managed` establishes
the visible selected wrapper, Generation and exact topology. Neither is a durable settlement
claim. `Interrupted` includes the validated authority-bearing lineage and folded frontier when
its terminal is not yet visible. Read-only status/verify never sync journals or call a visible
terminal durable. Unowned partial, corrupt or foreign state still refuses.

Installed fingerprints include only the relevant evidence actually measured:

- runtime/selector absence, or current text and resolved canonical Publication/Generation
- generated roots and semantic OMP arrays for recorded installed or active-attempt scopes
- canonical installation binding, resolved state root and persistent lock identity
- exact checked unresolved journal fingerprint, validated active-leaf lineage and folded frontier,
  not a durable Recovery checkpoint inferred from read-only validation

Application separately supplies desired-based Source requirements and prospective Harness-resource
observations to planning. They are not invented by source-free installed inspection. Unrelated OMP
settings, YAML bytes and desired JSON formatting are not observed installation state.

## Location ownership

Consumer destinations are configurable; Agent Loadout installation geometry is not a generic path
framework. `locations.json` owns Directory Source roots and concrete Harness bindings. Standard
tool placement still derives once per invocation:

- `$XDG_CONFIG_HOME/agent-loadout`: human configuration.
- `$XDG_STATE_HOME/agent-loadout`: private authority and lifecycle records.
- `$XDG_CACHE_HOME/agent-loadout`: disposable Source cache.
- `$HOME/.agents/agent-loadout`: versioned runtime geometry.
- `$HOME/.agents/agent-loadout.binding.json`: the canonical installation/state binding anchor.
- `catalog.lock`: the one permanent inode in the bound state root.

Consumer HOME/profile/destination values do not relocate the tool's runtime, state, cache or lock.
Empty/relative XDG values use standard defaults, not path templates. A changed state-root request
must refuse before creating a second authority. State relocation is not an ordinary binding edit.
Stage beside each final destination; never assume rename across unrelated filesystems.

`paths.py` owns only `InvocationEnvironment`, `ResolvedPaths` and `resolve_paths`: captured
invocation and placement, not installation admission or process execution. `installation.py` owns
binding records, routing/probing, Pending election, bootstrap and `LifecycleLock`. `process.py`
owns `ExternalToolInvocation`, `ProcessRunner`, `ScopedProcess` and `ProcessExit`.

Filesystem owns the physical `LockGuard` and private `_hold_catalog_lock` mechanics. Installation
interprets binding records and `StartupRoute`, performs canonical admission/rechecks and supplies
the guard's read-only binding/phase evidence through a private producer. The same physical lock fd
survives `EmptyBootstrapStage` -> `BoundStage` -> `ReadyFinal`; filesystem never imports a binding
parser or interprets startup routes. Bound acquisition never creates a missing lock.

The canonical anchor is `PendingBinding(version, runtime_root, state_root, bootstrap_nonce)` or
`BoundBinding(version, runtime_root, state_root, bootstrap_nonce, lock_identity)`. Its derived ID
binds Plan/Publication/journal topology; it owns a different fact from Review authority.

Bootstrap has TWO independent no-replace elections:

1. The fixed HOME-derived Pending anchor selects one state root for that HOME, including competing
   invocations with different XDG state locations.
2. Promotion of the nonce-stage to the final state root selects one claim-owned root and permanent
   lock for that storage namespace, including different HOMEs sharing one XDG state location.

The second election cannot be replaced by filling an empty final directory in place. A native
two-HOME/one-XDG probe showed HOME B could otherwise adopt HOME A's lock inode without an attacker.
The first election alone protects neither shared storage nor that lock identity.

Before any guard, Installation's `_claim_pending_binding(paths, proposed)` handles explicit
bootstrap's fixed-anchor election. `CheckedDirectory.open_storage_parent` creates only missing
tool-storage parents `0700`, preserves existing modes, synchronizes new children before parents
and rechecks ancestry. Read-only routes never create parents. XDG section 4 recommends private
creation with SHOULD, not MUST; the stricter creation rule is this tool's own contract
([specification](https://specifications.freedesktop.org/basedir/latest/#referencing)).

Shared private filesystem `_write_record(parent, name, expected, data, mode)` and
`_synchronize_entry(parent, name, expected)` return truthful `AtomicMutationOutcome` values.
Ordinary public facades still require the real guard; there is no optional or fabricated guard.
The pre-lock Installation owner writes a complete canonical private sibling, synchronizes it and
publishes the fixed Pending leaf with expected absence and `NOREPLACE`. A losing contender checks
the winner's runtime/state placement and uses the WINNER's nonce, never its own. Recheck and
synchronize that exact winner and ancestry before candidate state creation.

Installation keeps one `BootstrapMilestone` during entry: `PendingCreated`, `BoundWritten` or
`StagePromoted`. Each comes from the original durable result of a mutation by this invocation.
Reusing or resuming an existing claim is not a write. A failed or uncertain mutation never
supersedes an earlier milestone; its actual outcome remains in the failure.

If entry fails after a milestone, `BootstrapRefusal` retains that milestone and the actual cause.
Attach only actual additional close failures in order. Without a milestone, keep the original
refusal. Neither result establishes a current phase, a usable guard or any new resume permission.
Scaffold and individual sealing writes do not form an effect log. After `ReadyFinal` is yielded,
the existing callback and finalisation contracts apply.

Pending acquisition creates/opens only that nonce scaffold, then rereads the canonical anchor
BEFORE creating its lock, and rereads it again under the acquired flock. A delayed Pending reader
after Bound/final installation cannot create a second lock or authority. Only a positively
self-created exact empty scaffold can be contained on failure; shared/unproven leftovers refuse.
Under the staged guard synchronize the complete empty initial state, then durably replace Pending
with Bound containing the exact staged lock inode BEFORE final state-directory `NOREPLACE`.
Fresh setup and Bound-stage resume share promotion and final verification. Record a durable
move of the exact stage before checking the final location, anchor, held inode, sealed records
and consumed stage. A failed final check keeps the durable move and actual error without admitting
`ReadyFinal`. Unconfirmed or unknown promotion retains its original outcome, not `StagePromoted`.

Bound is identity-bound, not permission to recreate authority. Pending with a present final refuses;
Bound with an absent final may finish only the exact existing sealed EMPTY nonce-stage. Missing
both paths, conflicting stages or the wrong root/lock inode refuse. Initial sealing and stage
promotion require complete valid empty Reviews/observations/stores and existing durability order.

Ordinary acquisition of an already installed final state instead checks canonical Bound, existing
root ownership/mode/confinement/path binding and recorded HELD lock inode. `ReadyFinal` proves this
identity, not all-record health, initialized runtime or approved content. Each
owner checks the records its operation needs: damaged observations can block new Git preparation
or approval without preventing acquisition for explicit observation repair, retained verification,
Rollback/Recovery or receipt-only cleanup. Missing Review authority still fails closed where
needed and is never reset. No PID expiry, lock breaking, header proof or readiness replica.

Unbound `status` is read-only. `verify` refuses not-initialized; schema needs no HOME/state.
Prepare/review/initial planning may explicitly bootstrap. Bound damage is not bootstrap; observation
repair has its own exact damage confirmation and never fabricates earlier observation times.

Authored Directory roots may live anywhere and need not follow a
`~/.agents/skill-sources/<provider>` layout. Research, principles, project-local Skills, upstream
checkouts, and the Agent Loadout repository are outside the generated runtime unless explicitly
modeled for another purpose.

## Immutable generations

### Runtime layout

Generated runtime material uses layout 4:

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
        additions/
          <group>/
            <skill-name> -> ../../../library/<skill-name>
        effective/
          <group>/
            <skill-name> -> ../../../library/<skill-name>
  publications/
    <publication-id>/
      publication.json
      views -> ../../generations/<generation-id>/views
  current -> publications/<publication-id>
```

Every portable group has additions-only and effective directories, including empty/unbound groups.
Configured destinations link through stable `current/views/...` selectors; no selector path is
derived from membership hashes or machine binding IDs. Native OMP uses Shared at its launch HOME
and an absolute `current/views/additions/<group>` path through its profile-scoped native setting.
Native Claude receives `current/views/effective/<group>`. Generic links select their explicit View.

Every inner View link resolves only within its own Generation, never through `current` or an
external Source. Machine destination/profile changes can reuse the same verified Generation;
changed topology still requires a Plan and Publication.

The generation Library is keyed physically by clean Skill name. Selected Provider and Source
provenance live in `generation.json`, not in the discovery path.

### Generation descriptor and identity

Generation descriptor schema is 1, layout is 4, and tree hash remains 2. It contains exactly:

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

The new private formats start at schema 1: Reviews, Revision observations, preparations, Plans,
Generation/Publication descriptors, attempt journals and installation bindings.
These schema numbers are independent of layout 4, topology format 2 and lifecycle semantics 2.
Desired/locations use schema 2 because the implemented schema-1 contracts are being replaced.

Final generated Generation/Publication wrapper directories are `0755`, descriptors are `0644`,
and ordinary Linux generated symlinks are `0777` with exact derived text. Payload modes, including
each Skill root, remain exactly reviewed. Runtime/store and OUTER owned stage containers are `0700`;
seal an installable candidate child with final wrapper modes inside that private ancestry.

### Private stage ownership

The shared restart-material protocol is owned by `ResourceLifetimeTransfers` in
[`architecture/model/lifecycle.c4`](../architecture/model/lifecycle.c4). The
`generation_stage_and_install` sequence carries its complete branching and teardown order; other
workflow views show their local ordering and navigate there instead of defining another copy.

`GenerationStage` contains concrete OUTER and direct `candidate` CHILD `OwnedStage` operands with
one shared cleanup disposition. Freeze `AttemptFacts.restart_refs`, the finite Program and original
bindings before protecting those SAME lifetimes and attempting initial journal persistence:

| Event / evidence          | Disposition / physical fact       | Disposal rule               |
| ------------------------- | --------------------------------- | --------------------------- |
| Built; no attempt I/O     | CallerOwned; outer/child unmoved. | Semantic owner may dispose. |
| BEFORE initial I/O        | CallerOwned -> Protected.         | Caller disposal prohibited. |
| NotPerformed + exact      | Revalidate ORIGINAL bindings.     | Then restore CallerOwned.   |
| NotPerformed + unproved   | Keep Protected; no checkpoint.    | Refusal, descriptor-only.   |
| Visible/unknown/raised    | Keep Protected; no durable claim. | Descriptor-only teardown.   |
| Observed candidate move   | Consume CHILD only, not outer.    | No caller disposal.         |
| Terminal/receipts durable | Exact unused ORIGINAL operands.   | Receipt owner, not caller.  |

`NotPerformed + exact` requires positive nonexecution AND positive revalidation of ALL original
outer/candidate/parent/destination bindings. If any check mismatches or is unavailable, keep
Protected and return a contextual `LoadoutError`; return classification grants no disposal.
`InitialJournalRefusal` retains the SAME NotPerformed outcome/cause, AttemptRef, frozen restart
references and first actual mismatch or attributed read refusal. It is not persisted progress,
uncertainty, a checkpoint, ReobserveAttempt or orphan permission. Existing fresh orphan assessment
stays unchanged. Exceptions/cancellation preserve protection. Protected proves neither journal
durability nor permission for dependent effects; Recovery uses persisted evidence, not disposition.
Only the candidate is passed to `install_immutable`; an observed move consumes that child alone.
The outer's lifetime remains live for its exact cleanup owner. Temporary writer closure does not
close either required parent/root lifetime lease.

Resource closure and byte disposal are separate responsibilities. The semantic lifetime owns
deletion eligibility, while `OwnedStage.close` releases handles. This prevents a lower finalizer
from discarding restart material. Preparation, disposable Git-object stages and record stages keep
their existing explicit disposal owners; they do not acquire journal-style protection merely by
being temporary stages.

`OwnedStage.close() -> tuple[LoadoutError, ...]` is descriptor-only: empty means success. Each
stage owns a root fd AND parent duplicate, so it attempts BOTH closes exactly once and retains
every error in actual attempt order, including two errors from one stage. No recursive deletion,
`LOCK_UN`, fd-close retry, new completion method or `FinalizationFailure[None]` is introduced.
The semantic lifetime collects candidate/outer close vectors once and uses the SAME pure
`FinalizationFailure.attach` only after its original pending result/error is known. Arbitrary
exceptions/cancellation remain original after all teardown attempts. A single-fd
`CheckedDirectory.close()` remains `None | LoadoutError`.

`RetainedMaterial.close()` likewise returns the complete ordered read-descriptor failure tuple.
Application collects it after staging and before execution; no live retained lease enters the
execution handoff. Descriptor-finalization errors belong to the outer failure value, not both
that value and preparation's Source/disposal diagnostics.

#### Directory identity and restart scope

Filesystem owns directory fingerprint construction and comparison. A directory fingerprint binds
the original confined parent/leaf and installation/destination binding, root device/inode/type,
owner and ordinary mode. Live checks compare the named entry with its held inode and checked
ancestry. Holding the inode prevents reuse during that lease; device/inode is NOT globally unique
over time and an inode tuple or basename alone never grants disposal authority.

For authorised partial disposal, compare the ORIGINAL address, parent/root identity and owner.
The original ordinary mode or that mode with owner-write added is permitted only by that disposal
authority. Directory size, mtime and ctime may change through legitimate chmod/unlink and are not
restart incarnation discriminators. Other owner/type/mode changes or unavailable required binding
refuse. This rule is not Source stability or regular-record CAS: `_check_unchanged` and
`RecordToken` retain their stricter complete-stat/digest checks.

Restart safety also requires allocation and Recovery to preserve single-use addresses. Choose
fresh stage nonces and never-reused attempt IDs under the existing uniqueness assumptions; never
recreate an original outer, candidate, trash or abandoned-runtime slot while frozen facts or
receipts can name it. A same-ID generation reinstallation uses its installed address, not an old
attempt's trash address. A lost allocation race refuses without recreating or adopting the name.
Filesystem checks supplied binding evidence; Applier owns validated origins and authority, and
Orphans owns fresh eligibility. None may infer those facts from inode equality.

Pending cleanup rechecks current original-root eligibility after restart. An earlier observed
absence is not a permanent tombstone: an original root may reappear after unconfirmed parent sync.
Only currently absent roots take exact original-parent absence synchronisation. Arbitrary
same-user/root recreation of private entries remains outside the stated guarantee, including
undetectable inode ABA. No birth-time or exported-handle dependency is selected. Reconsider that
choice if a supported execution must reuse an actionable original address or the threat model
expands; actual lifecycle restart tests remain required.

Reclaimable outer names use
`.agent-loadout-stage-v1.<binding_id>.<role>.<nonce>`: exactly 64 lowercase hex binding characters,
one closed role (`generation`, `preparation`, `publication`, `initial-runtime`, `native-parent`)
and 32 lowercase hex nonce characters, at most 137 ASCII bytes. `StageID.new(binding, role)`
requires the immutable canonical `StateRootBinding`; `parse(str)` checks pure CLI grammar and
`parse_leaf(binding, bytes)` additionally checks the current Bound namespace. Naming is not
disposal permission. Parents derive only from fixed roles, `ResolvedPaths` and supported saved
Plan topology, never operator-supplied cleanup paths.

One allocator backs three constructors: `OwnedStage.create(parent, StageID)` for bound outers,
`create_disposable(parent)` for Git-object stages, including unbound commands, named
`.agent-loadout-objects-v1.<nonce>` (at most 58 ASCII bytes), and
`create_child(outer, b"candidate")` without an independent StageID. It borrows the parent, owns a
CLOEXEC duplicate, exclusively creates `0700`, opens an operational
`O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC` root, takes exclusive nonblocking directory flock and
rechecks original path/inode/ancestry/mode/physical binding BEFORE exposing the stage or writing.
`O_PATH` is not a flock-capable substitute. Child parent duplicates retain the OUTER open-file
description and its lease. Every alias is close-only: NEVER `LOCK_UN`, which would prematurely
unlock shared aliases. Root flock proves liveness exclusion only, not catalog authority or NoRef.

A reclaimer can win the mkdir-to-flock gap. The creator then refuses Busy/drift before writes;
it must not recreate/adopt the name or unlink an unlocked allocation. Unsupported locking refuses.
Git-object stages live in a separate checked cache hierarchy outside every reclaimable ancestor.
Excluding only a child name would not protect its writers from ancestor deletion. They are excluded
from orphan reclamation because transport writers may outlive Application; this design adds no
ProcessRunner inheritance protocol.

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

`stage(descriptor, material, paths, binding: StateRootBinding)` runs unlocked with exactly four
arguments. Application captures the immutable Bound view from its initial successful ReadyFinal
guard; this is read-only naming identity, not a retained guard, session owner or freshness proof.
The portable descriptor contains no installation namespace and `ResolvedPaths` supplies placement
only. Generations checks their placement agreement, chooses its own `generation` role and allocates
the concrete outer/child pair on the destination filesystem. Every Library slot is copied through
the explicit destination writer. After all writer scopes close and complete descriptor/View
assembly, sealing and synchronization finish, ONE Generation-owned canonical full-candidate walk
verifies all copied trees and the complete payload/layout. It uses the same private pinned-root
verifier as installed verification, not a public installed-ID facade on an arbitrary private path.
There is no additional unconditional per-tree Generation reread. Source-owned independent
destination verification remains a distinct guarantee; retained copies are independently verified
by the whole-candidate walk.

Application closes every borrowed `RetainedMaterial` input after synchronous staging unwinds on
success, refusal, exception or cancellation, BEFORE the final catalog phase/install/execution.
Execution accepts only `GenerationStage`, `VerifiedGeneration` or no material; no retained input
lease enters reconstruction or Applier. Initial opening and refusal precedence follow
[the private phase contract](#private-application-catalog-phases).

Under the final guard, independently verify an eligible existing same-ID target before compiling
the Program. This reuse branch has no `InstallGeneration`, and Initialise cannot take it. An
unusable existing target refuses rather than being repaired, overwritten or treated as absent.
The compiled move instead rechecks the same binding, exact candidate and destination. A late
`AlreadyExists` is `NotPerformed` with the actual occupant fingerprint, not reuse, even if the
occupant could verify. No successful frontier or related wrapper follows it.

`GenerationInstallResult` in the [Generations model](../architecture/model/lifecycle.c4) owns the
complete effect handoff to Applier. A durable move followed by failed final verification remains a
durable move, not uncertain installation or verified integrity. Generations preserves that actual
outcome, exact references and verification failure before returning; Applier stops publication and
retains them through its existing failure/frontier machinery. Candidate consumption and protected
outer teardown do not substitute for effect evidence or grant disposal.

Construct installation success only after the whole installer-owned verification and closure.
Keep provisional verification evidence local. A failed handoff retains the original
mechanical fact and actual refusal; it does not describe a close-only failure as content corruption.
Filesystem remains the single owner of mutation-parent synchronisation and mechanical
classification. Candidate sealing, independent installed verification and explicit Recovery
settlement establish different evidence and remain required.

A precondition refusal can occur before that effect facade is invoked, after a real InFlight
checkpoint already exists. Unknown current resource state is not unknown invocation: preserve the
bounded no-invocation evidence defined by FailureObservation, rather than inventing a fingerprint
or weakening AtomicMutationOutcome. Its planned codec alternative is limited to the actual compiled
Generation operation; it grants neither progress nor fresh Recovery permission.

Incomplete private stages are non-authoritative and use the separate reclamation contract below,
not generation pruning.

Placement stays explicit through dependent calls. `verify_publication(guard, paths, ref)` and
`install(guard, paths, stage)` forward the same `paths` into canonical installed-generation
verification. `observe_integration` likewise receives `paths` for recorded-topology projection.
Application and Inspector forward their captured value; Applier forwards `exact.paths`. The guard
supplies identity, not a hidden `ResolvedPaths`, resolver or second verification route.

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
selector topology, real-home activation waits for an explicit ownership or quiescent-handoff
decision rather than silently claiming atomic effective exposure.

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

The installation's permanent lock inode is retained. All authority writes, final installs, topology,
Publication/journal/retention mutations and coherent cross-file reads take the same exclusive
nonblocking guard. Network fetches, diff construction, bulk capture/copy and unique private staging
stay outside it. Reacquire the same binding/inode and reload exact relevant inputs before authority.

### Private Application catalog phases

This is the canonical planned Application phase contract, not implemented runtime behaviour.
Each public use case explicitly selects an existing final-state `LifecycleLock.acquire` context
or, only where first setup is allowed, `bootstrap_state`. Both factories ALWAYS return an inert
context: construction performs no operational validation, allocation, I/O or effects. Installation
remains the sole acquisition owner; filesystem retains physical guard mechanics.

One private `application.py` function, `_catalog_phase`, owns Application's repeated mechanics:

```text
_catalog_phase[T](
    acquisition: AbstractContextManager[
        LockGuard | LoadoutError | FinalizationFailure[LoadoutError]],
    work: Callable[
        [LockGuard], T | LoadoutError | FinalizationFailure[T | LoadoutError]],
) -> T | LoadoutError | FinalizationFailure[T | LoadoutError]
```

The use case passes its selected context and a named private whole-phase function or bound method.
Tiny expression callbacks are acceptable; nested orchestration closures and `nonlocal` result cells
are not. The helper is the ONLY Application code that enters catalog/bootstrap contexts and reads
`guard.completion()`. Its mechanical sequence is:

1. Enter the selected context once. An entry `LoadoutError` or `FinalizationFailure[LoadoutError]`
   is already fully finalised; return it unchanged without work or another completion query.
2. Lend the SAME successfully entered guard to the callback and retain its pending value. All
   nested borrowers unwind before the whole-phase callback returns.
3. Exit the selected acquisition, THEN return
   `FinalizationFailure.attach(pending, guard.completion())`. Completion exposes every physical
   guard/parent close error in actual attempt order, without I/O or remaining permission.

There is no broad catch around work or exit. Unexpected exceptions/cancellation unwind nested
borrowers and the selected owner, then propagate unchanged, not as operational errors or an
`ExceptionGroup`. Expected operational errors remain VALUES, never raised `LoadoutError`.
Every owned close is attempted once; never retry a Linux fd close that may have released it.
The borrowed guard is never entered or closed separately.

Checked directory opens transfer one live lease only after temporary descriptor closure. Failed
entry returns the actual refusal and any ordered closes; the receiving scope closes a successful
lease once and handles its result. Borrowers do not close it.

`read_regular` owns only its file descriptor. A bare present result ties the bytes to the full
fingerprint of that checked parent and leaf. Use the contained token for compare-and-replace
and the full fingerprint for exact-entry sync; do not take evidence from a second probe. A close
failure never returns bytes, a fingerprint or absence. Preserve an existing error and attach only
the actual later close failures. Keep established effects and report facets with their owners.

The helper does not choose or construct acquisition, interpret effects, close external Sources,
dispose bytes, choose stage disposition, retry, extend authority or own an effect/transfer registry.
It is not a resource framework, new startup route, generic result cell, `finish` method or
always-Outcome algebra. Named callbacks contain the WHOLE guarded phase, not just its final write.
Where Source acquisitions must close/check under the final guard, that gate stays INSIDE the final
callback before pure Inputs, planning, NoOp, save, reconstruction, RevalidatedPlan, attempt or
ownership protection. Preparation's later Source completion has different semantics, below.

Callbacks return resource-free values only: no live guard, RetainedMaterial, OwnedStage,
GenerationStage, session, iterator or continuation escapes, including inside FinalizationFailure.
Private immutable Inputs/configuration/baseline/VerifiedGeneration may transiently be helper
primaries within Application. Their concrete phase owner MUST project before any public return;
the helper itself has no semantic projection policy:

- Terminal public reports, errors, orphan results and ExecutionResult preserve the EXACT original
  primary and ordered later guard errors, flattening an existing FinalizationFailure once.
- An effect-free initial private snapshot may continue only as a bare success. Preserve an
  existing error unchanged. For `FinalizationFailure(private_snapshot, failures)`, use the first
  close LoadoutError as primary and attach the remaining errors. No public failure contains
  private Inputs, configuration or snapshots.
- ONLY an explicitly successfully completed bootstrap branch preserves its EXISTING
  StateRootBinding as a finalisation-error-only primary. A binding inside an ordinary snapshot
  proves no new bootstrap effect. Installation owns the entry refusal and its evidence;
  Application preserves it unchanged.
- A durable first-observation callback returns the EXISTING RevisionObservationState. Helper
  failure stops before build. Retain direct FF[state] with no later Source/disposal diagnostic;
  otherwise project FF[NotCreated(SAME state, Source, disposal)] with the SAME stopping tuple.
  Append only later owned closes. Bootstrap effect projection is INITIAL-phase-only, before
  retained opening/stages/Source; no speculative binding arm or invocation-wide effect log.
- Preparation installation returns Updates-owned immutable `InstalledPreparation` facts, original
  visible/unknown outcome or refusal, possibly inside the SAME conditional FF. Updates closes its
  entire installed-verification read lifetime before returning; Application no longer extracts or
  closes an installation `VerifiedPreparation`. A positive durable installation followed by
  failed required read acquisition/verification preserves its installed facts, with that failure
  and later close failures attached. A failed same-ID verification before successful reuse remains
  a refusal. No live lease enters either ordinary or FF handoff.
  On helper failure, stop new operational work but finish REQUIRED Source completion, permitted
  disposal and owned closure. Application.prepare applies its ONE construction table, then keeps
  the installation/helper failure vector around that complete public primary and appends later
  own closes in actual order. No generic mapper, private CLI primary, effect erasure or duplicate
  diagnostic. Source/disposal/history retain their independent semantic roles.

For retained input, the initial callback returns only immutable installed baseline, exact
VerifiedGeneration, affected/survivor names and captured binding. It does NOT open a lease.
Only after the helper returns and that phase's projection permits continuation does Application
call the EXISTING unguarded `open_retained_material` with that EXACT VerifiedGeneration and names.
There is no guard argument or second resolver. The operation rechecks the full observed
runtime/store/root binding, identities, descriptor and content. Missing, drifting or concurrently
pruned bytes refuse closed, without fallback, retry or reservation. Concurrent pruning can change
which refusal is observed first, not acceptance or freshness guarantees; opening under the old
initial guard did not protect later unlocked copying from pruning either. Use None exactly when
the name set is empty, not a fake lease.

Application owns the real retained lease around unlocked building/staging and closes it on EVERY
exit after borrowers unwind and BEFORE any final catalog phase, install or execution. A close
failure stops that next phase while retaining necessary existing stage cleanup. Reacquisition
still checks the same bound inode and reloads exact relevant evidence; final baseline freshness
and Plan revalidation are unchanged. No authority or observation proof survives release.

There is no migration namespace or separate mutation-admission wrapper. Use-case owners still
enforce their own interrupted-state, authorization and record requirements. Receipt-only cleanup
needs only its live identity guard and exact durable lineage/receipts, not current, native-tool,
Review/configuration/Source or clock health.

Fresh checked local Directory re-observation is allowed and required during locked revalidation;
a stat-only token cannot prove unchanged content. Git objects are revalidated offline under the
guard, with no fallback fetch. A consumer's prior observation never freezes a mutable Source.

A Publication wrapper is immutable. Its descriptor records:

- unique attempt, Plan, and target generation IDs
- the exact approval IDs that authorized the target Library
- intent
- immediate predecessor Publication and generation IDs, both null only for initialization
- exact resolved binding instances, immutable installation-binding reference and View selections
- Publication schema 1, topology format 2 and lifecycle semantics 2
- explanatory `recorded_at` fixed when the attempt/wrapper is created, not a future completion time

The Publication ID is the domain-separated hash of the canonical descriptor. The descriptor does
not store its own ID; verification requires the recomputed ID to equal its directory name. The
unique attempt ID makes repeated selection of one generation distinct Publication history. Rollback
creates a new wrapper selecting a retained generation and never edits an old Publication or Review.

The wrapper's `views` link is fixed by its descriptor and resolves only to the named immutable
generation. A fully verified and synchronized wrapper may exist before commitment, but it is
uncommitted and orphaned until `current` selects it.

`current` is both the live runtime selector and the sole Publication-history head. Its durably
synchronized atomic replacement is the only Publication commit point. Exact before-state permits
precommit restoration. A visible after-selector whose parent synchronization failed is
durability-unconfirmed, never a plain uncommitted failure or permission to reverse selection.
Recovery re-observes under the guard: synchronize/verify/settle exact after; restore exact before;
refuse third or unreadable state. After durable commitment, never restore the predecessor merely
because acknowledgement, verification or current authorization later failed.

Committed retained integrity checks canonical wrapper identity, geometry and modes, its complete
Generation, supported intent/predecessor pairing, installation-bound topology and recorded IDs.
`verify_publication` does not require a historical saved Plan or execution journal. This integrity
result grants no trust: current authorization separately checks recorded approval IDs and sticky
revocations. Active execution and Recovery still require complete
Plan/journal/compiler/wrapper/checkpoint agreement. A journal cannot commit an orphan wrapper or
reverse a durably selected wrapper; missing terminal acknowledgement is not current corruption.

A journal binds one unique attempt to its saved Plan and lifecycle-semantics version. It stores:

- ONE derived fixed `Program`, with exact expected before and after fingerprints for each operation
- `Frontier = Ready(completed_count) | InFlight(completed_count)`, with ONE stored position
- historical operation failure evidence, including `FailureObservation.operation_index`
- terminal authority outcome, per-receipt cleanup progress and stable parent attempt association

#### Journal progress and uncertain writes

The ONLY stored position is `completed_count`; `length` below means `len(Program)`, not another
journal field. `Ready(n)` permits `0 <= n <= length`; `InFlight(n)` requires `0 <= n < length`.
Historical `FailureObservation.operation_index` records the actual failed operation independently.

| Frontier / evidence    | Permitted next step                | Must not infer                 |
| ---------------------- | ---------------------------------- | ------------------------------ |
| Ready(n), n < length   | Persist InFlight(n) BEFORE effect. | Permission before persistence. |
| InFlight(n)            | Operate/recover only Program[n].   | Another stored current index.  |
| Confirmed exact after  | Sync/verify, persist Ready(n + 1). | Success from readback alone.   |
| Third/unreadable state | Preserve refusal/uncertainty.      | Progress from an older prefix. |
| Ready(length)          | Validate/persist terminal outcome. | Terminal authority from count. |

Confirmation includes the owner's required native semantics: seeing expected-before after a
possibly invoked/unconfirmed writer does not prove nonexecution or permit count advancement.
Only the one in-flight operation may be exact before OR after; Ready requires the exact folded
state. Phase-name strings and historical prefix sets are not Recovery authority. The record
checksum excludes its own field.

The compiler derives the one fixed program from the exact Plan, supported semantics and frozen
attempt facts. Recovery verifies the serialized program equals that derivation and recomputes
every store/topology operand; checksums never authorize arbitrary paths, scripts or callbacks.
When several operations touch one resource, compare the folded state at the recorded frontier,
not every overwritten earlier after-state simultaneously.

`AttemptRef(attempt_id, plan_id, program_fingerprint)` is stable.
`JournalCheckpoint(attempt, record_checksum)` is validated, DURABLY synchronised/rechecked progress.
Recover Plan staleness binds that exact checksum/frontier. For INITIAL journal persistence:

| Write evidence                  | Checkpoint consequence         | Resource consequence          |
| ------------------------------- | ------------------------------ | ----------------------------- |
| NotPerformed                    | No initial checkpoint.         | Revalidate ORIGINAL bindings. |
| Visible after; sync unconfirmed | No initial checkpoint.         | Keep restart bytes protected. |
| OutcomeUnknown                  | No initial checkpoint.         | Keep all original references. |
| Validated, synced exact after   | May construct real checkpoint. | No disposal right added.      |

Parsing or readback alone never produces a checkpoint. `InitialJournalUnsettled` preserves the
ORIGINAL mutation outcome and complete frozen restart references, with the actionable
`ReobserveAttempt(attempt_id)` hint through existing `plan recover`. `FailureObservation`
distinguishes it from later operation failures retaining a genuine last-durable checkpoint.
An uncommitted result carries the original interruption, including any actual operation evidence.
Recovery guidance uses the latest confirmed checkpoint; if failure-detail persistence did not
advance it, retain the preceding genuine checkpoint. Rendering does not reopen the journal.

Initial NotPerformed still permits a raw refusal if staging bindings cannot be revalidated.
Only restoration of CallerOwned, not error return, requires all exact original bindings.
Mismatch/unavailable evidence uses the finite `InitialJournalRefusal` detail; it never widens
InitialJournalUnsettled beyond original visible/unknown outcomes or invents a checkpoint.

A child stores `resolution_of: AttemptRef`. Even a checked visible child of unresolved durability
RESERVES its parent: neither parent continuation nor a competing child is permitted until exact
normalization. Only the child's durable terminal outcome resolves its ancestors; Inspector derives
that status without rewriting parents. There is no parent `resolved_by`, resolution overlay,
backlink acknowledgement or `ResolveSourceAttempt` operation. Competing active children, cycles or
incompatible checkpoints refuse. A cleanup-only child does not reopen completed prune authority.

Normal Publication durability ordering is:

1. Synchronize the complete verified generation.
2. Install and synchronize the complete verified Publication wrapper.
3. Journal intent to replace `current`.
4. Atomically replace and synchronize `current`.
5. Observe that it selects the exact wrapper and generation.
6. Acknowledge commitment and settle the journal.

## Lifecycle operations

### Initialization

Initialization requires absent owned runtime/discovery destinations, not adoption of arbitrary
directories or foreign links. Existing unrelated OMP arrays are captured exactly. Canonical private
authority may already exist from preparation/Review; initialization still has no prior Publication.

These are two independent supplied proofs: inspector's installed-only `Absent`, then a separately
resolved target topology with guarded prospective `IntegrationObservation` and `BindingReadiness`.
Check every target owned leaf and native pre-array before planning. Persist the existing measured
observation ONCE in `InitializeBody.before.prospective_integration`, alongside the exact installed
fingerprint. Reacquisition revalidates both scopes. Compilation, handoff and RestoreAbsent bind the
ORIGINAL Initialize target/preimages; neither status nor an empty preparation baseline can invent
this prospective evidence.

Build a complete private runtime sibling on its final filesystem: independently verified/synced
Generation followed by its unique first normal attempt-bound Publication wrapper, with no `current`.
After exact locked reconstruction/authorization and journal persistence, no-replace install this
complete tree as the first authoritative runtime operation. Its after-fingerprint includes the
unique attempt/Plan/Generation/binding; it is not an ambiguous empty directory.

Under the explicitly confirmed quiescent handoff, install configured owned roots/native settings
while `current` is absent, then create and synchronize `current` last. Before-commit Recovery
restores exact external preimages and detaches only this journal-owned unselected runtime container
to confined cleanup, restoring final absence without deleting another attempt's material.
After visible/durable selection, verify and settle rather than undoing initialization. The first
predecessor is one correlated absent `PublicationRef`, not two independent nullable IDs.

### Normal Publication

From verified managed state, normal Publication:

1. Installs the verified target generation, unless it was already selected and verified for
   reuse before compilation.
2. Installs the fully verified immutable Publication wrapper.
3. Journals the selector replacement.
4. Atomically replaces and synchronizes `current`.
5. Verifies the selected descriptor, generation, Views, topology, owned OMP value, and current
   Reviews.
6. Settles the journal as committed.

Stable discovery roots and OMP configuration normally do not change. A semantic no-op creates no
attempt, Publication, or selector replacement.

If configured topology changes, the same intent performs an explicit quiescent handoff over the
union of old/new physical leaves and native scopes before selecting `current`. Display exact
before/after links and semantic arrays; `apply` requires the bound quiescence acknowledgement.
Temporary missing/mismatched group paths are allowed only during that no-scanning handoff.
A topology-only change is not a content no-op; equal Generation and equal topology are no-op only
after current target authorization. No new generic operation or seventh intent is introduced.

### Rollback

Rollback targets the current descriptor's immediate predecessor Generation AND recorded topology,
never timestamp order or mutable desired/machine configuration. Verify retained wrapper/payloads
offline and require current exact approvals with no target revocation. Null, missing, corrupt,
unsupported or revoked predecessors refuse without a fallback.

Rollback creates a new exact Plan and Publication; retained displaced content permits reversal.
Different recorded topology requires the same quiescent exact-resource handoff. It does not
reinterpret old groups using current bindings or re-soak completed approvals.

### Recovery

An unresolved authoritative attempt permits only coherent inspection, revocation and Recovery.
For Publication-family work, exact precommit recovery restores the recorded before-state from its
Plan/journal/retained bytes and current authority, not desired configuration, Sources or network.
After visible/durable target selection, Recovery synchronizes/verifies/settles that selection and
never restores its predecessor because bookkeeping failed.
Safe Recovery after a precommit revocation keeps the original attempt's measured before/target
union, including resources that existed only in the attempted topology. The new safe target
must separately match the recorded before topology; it does not redefine the old observation.

Under the same existing-final guard, Inspector proves complete checked journal membership. A
parent has no forward child list: reading it and its ancestors cannot prove that it is the leaf.
Select the requested component by declared parent ID, then load and compiler-check the exact
saved Plans it names. An unreadable journal can conceal membership; an unrelated saved Plan
cannot. Global installed admission proves global checked lineage separately; retained wrapper
verification and receipt-only Recovery do not acquire that dependency.

Canonical `AttemptLineage` classifies the request before any sync. A reserved ancestor returns
the checked actual progress owner's `ReobserveAttempt` hint, without inventing a checkpoint or
failed sync. The progress owner can differ from the terminal record that granted pending
receipts. For positive progress, synchronise and recheck only the requested owner's exact record
before constructing a checkpoint. A completed planning request instead synchronises the actual
completion owner before `NoOp`, without a checkpoint or child. Confirmed Apply treats completion
as saved-source drift before any sync. Neither path rewrites ancestor contents or resumes a parent.
Exact sync uncertainty retains `JournalSynchronizationUnsettled`; missing, unreadable, changed
or invalid evidence remains an attributed refusal. See `recovery_admission` for the shared trace.

Global installed callers use `checked_installed_observation`: whole checked membership and exact
journal-claimed Plans before Inspector, not all saved Plans. After journal effects, Applier
refreshes membership and checks against its existing immutable PlanRecords and the exact confirmed
PlanRecord. Terminal-only prune or receipt resolution can still owe its own durable terminal when
no moves or Pending receipts remain. Never rerun completed work or confuse it with completed NoOp.

Only a phase that relies on discharging installed authority needs `TerminalAuthority`. Fresh
ordinary Plan/Apply and Prepare phases that consume a settled baseline pair bare installed
observation with that proof under the same guard. Unfinished authority blocks unrelated work;
this check never runs Recovery. Revoke persistence, read-only diagnostics and receipt-only work
do not acquire the barrier just to read state. An authority-bearing terminal and a later
receipt-only completion are different owners. A bare installed observation alone authorises
neither a fresh attempt nor pruning or resource disposal.

Under the supported writer protocol each complete journal file is flushed before it is renamed
into a canonical slot. Under the same guard, one successful sync of the pinned journal directory
and exact membership/entry recheck establishes current namespace durability for the checked set,
not whether a previous invocation succeeded. Do not sync once per terminal; an empty required
set needs no sync. No in-place or imported final journal is a supported writer. Changed evidence,
sync failure or required close failure stops dependent processing with the original refusal.
Targeted Recovery keeps its per-record sync, exact outcome and separate checkpoint rules.
See [Linux fsync(2)](https://man7.org/linux/man-pages/man2/fsync.2.html) for the file/directory
distinction; the real filesystem's crash behaviour remains an acceptance requirement.

If the exact before Generation is now revoked, ordinary restoration refuses. Explicit
`exclude_revoked` builds a separately displayed/confirmed safe target removing every relevant
revoked Skill and exposure, possibly empty. New relevant revocation stales that saved target;
unrelated facts do not. With no revoked before tree, normalize to ordinary restoration. An
interrupted initialization has no before Generation to invent or reduce.

If Recovery itself is interrupted, the next confirmed Recovery continues the validated active
leaf's terminal target; it does not treat a partial restoration as a new semantic before-state.
One-way lineage records preserve exact ownership. Prune and cleanup use their non-Publication
recovery targets described below.

#### Journal catalogue cost and retention

Keep one canonical journal catalogue. Load each needed checked Plan once per acquisition and
reuse exact unchanged component compiler proofs when widening scope or reinspecting after a
write. After a write, take fresh complete membership before reuse. A changed component is
recompiled as a whole; the current scope always rechecks competing authority and claims. No
reuse crosses a guard release, substitutes for a failed read or carries durability forward.

A fresh scan still reads every final journal. An unreadable one can conceal a child or resource
claim, so even targeted Recovery must refuse. Targeted compiler validation does not load unrelated
Plans; Orphans and Prune still need their own broader Plan evidence. No age cutoff or advisory
index may turn unreadable history into evidence of absence.

Before deployment, measure cold and warm guard hold time and contention, journal slots and bytes
read, distinct Plan reads and compiler time with representative accumulated histories and a long
Recovery chain. Include ordinary installed reads and mutation admission, targeted Recovery and
post-write reinspection; distinguish them from Orphans and Prune. Set a guard-hold and busy-refusal
budget for the actual workload. Reconsider storage if complete reads exceed it or old settled
history repeatedly blocks live work; optimising regeneration cannot isolate historical damage.

If warranted, retire whole proven-closed components behind a canonical crash-safe live/history
partition, not a side index of possibly unlisted files. Prove durable terminal and receipt
completion, rule out outside claims, and prevent any later child from attaching to the retired
component. A partial archive move must never masquerade as live absence. Define how old IDs still
resolve, which saved Plans remain replayable or pin material, and how Orphans retains native
parent and stage claims before moving or deleting anything. None of that storage protocol is
needed to reuse unchanged proofs or measure this design.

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

Publication, Rollback, Recovery, and revoked removal never prune implicitly. A prune Plan names
exact verified unrooted generation IDs, paths, and byte counts. Apply atomically renames those
generations into generation-local managed trash; that rename is the authoritative transition. The
attempt journal then records resumable recursive deletion from trash as non-authoritative cleanup.
Reviews and observations are never pruned.

Retention uses positive selection/restoration/reuse prerequisites, not every mentioned ID.
Prune operands do not root their own deletion Plan or journal. Proven stale Plans stop retaining
their prerequisites; when executability cannot be disproved without unavailable desired/Source
inputs, conservatively retain. Unrelated new inventory does not enlarge a confirmed prune target.

Retention requires a `CheckedPlanCatalogue` produced by Inspector's complete same-guard scan of
the fixed saved-Plan directory. A tuple of Plans is not proof that no other Plan pins an operand.
In particular, an unexecuted Rollback Plan can pin its target without appearing in any journal.
Require stable checked names, records and directory binding, including a positively checked empty
catalogue. Read only the relevant Plan IDs for targeted Recovery and other exact lookups; those
results do not substitute for catalogue coverage. Refusal or required closure failure permits
neither an inferred empty catalogue nor destructive work.

Planner owns `required_generations(body)`, the one pure exhaustive interpretation of existing
material prerequisites. Inspector calls it for saved-Plan witnesses, then adds checked current,
predecessor and active-lineage evidence and conservatively classifies staleness. Replay
shares that meaning; Inspector does not grow another Plan interpreter. A descriptor-valued Rollback
target still names an EXISTING predecessor and must be kept. A newly derived prospective target,
prune deletion operands and receipt-only cleanup are not positive prerequisites. Continuation uses
its already-bound original terminal target, never a second interpretation of parent records.

Each no-replace same-filesystem move to `generations/.trash/<attempt>/<generation-id>` is
authoritative after both parents are synchronized. Prune has no `current` replacement or
Publication. Confirmed `FinishPrune` Recovery completes only the remaining finite moves and never
reverses already-pruned items. Before/after fingerprints bind the same root entry identity at its
installed or attempt-owned trash location; third, both, changed or unreadable states refuse.

Record `PruneApplied` durably before deleting pruned generations. A detached failed-initialization
runtime uses its corresponding durable restoration/settlement outcome instead, not another prune
decision. Both use the existing receipt-only cleanup path: a resumable non-authoritative tail, not
an exact-two-state durable operation. Missing descendants and prior disposal-mode changes are
normal progress.

Receipts pin exact no-follow trash/abandoned roots. A replaced root refuses, and a newly installed
Generation of the same ID is never touched. Only after the matching authority outcome is durable
may cleanup grant owner-write to those pinned disposable directories, including reviewed `0555`
payload directories inside a detached runtime. It never changes live/installed payload modes.
Pending cleanup reports applied-plus-pending and does not block unrelated normal lifecycle work.
Explicit cleanup Recovery binds only its exact receipts and checkpoint, not current
desired/Source/Review/native state or a new retention scan.

The matching terminal outcome and pending `CleanupReceipts` are persisted in the SAME record
replacement before private deletion. Receipts also cover UNUSED original restart staging: an
installed/consumed candidate leaves only its outer; a positively original unmoved candidate leaves
the original outer plus candidate. Wrapper, initial-runtime and native-parent stages use the same
original frozen restart-resource facts. Exact original IDs, parents and binding are mandatory;
installed, borrowed and cache bytes never become receipt operands. Terminal-child facts resolve
ancestors without rewriting their records or resetting `Protected` material to `CallerOwned`.
`CleanupProgress` has only `Pending | Completed` per receipt. Pending means completion UNPROVED,
not untouched; currently executing is merely the lexical call, never a persisted Running state:

| Receipt evidence              | Required next action               | Progress                  |
| ----------------------------- | ---------------------------------- | ------------------------- |
| Root present; partial removal | Resume SAME confined remover.      | Pending; not untouched.   |
| Root absent; sync unconfirmed | Sync/recheck ORIGINAL parent/leaf. | Pending; not Completed.   |
| Absent + parent synced        | Persist exact completion progress. | Pending until durable.    |
| Completion progress durable   | Preserve completed receipt.        | Completed; do not delete. |
| Parent/root substituted       | Refuse; preserve foreign material. | No completion inferred.   |

`FinishTrashCleanup` uses the SAME remover for read-only payloads and partial removal. An already
absent receipt root authorises only exact original-parent/leaf absence synchronisation through
`synchronize_exact_after`, with no fabricated root fd or `OwnedStage`. Completion requires both
exact absence and parent synchronisation before required completion-progress durability. Absence
alone never supplies that evidence. `CleanupPending` preserves already-applied authority and
partial effects without blocking unrelated work. Original receipts and child authority remain
unchanged; `Protected`/`Consumed` never becomes caller-owned merely to dispose of receipt material.
These are current-format design choices, not new journal versions, permissions or compatibility.

### Built-in orphan reclamation

The user-selected built-in workflow reclaims abandoned recognized private stages, including work
that never acquired a durable journal. It is explicit private disposal, not Prune, a seventh Plan
intent, a generic plugin cleanup service or automatic startup cleanup. The `orphan_reclamation`
sequence shows discovery, exact human confirmation, fresh proof and ordered deletion.

`Application.orphans(paths)` uses only an existing Bound FINAL catalog context and delegates the
whole operation to `orphans.inspect(guard, paths)`. It never implicitly bootstraps and does not
require current/Review/native/config/Source/clock/floor/retention health. The Orphans module
reuses Inspector's checked Plan catalogue and journal membership, and the shared compiler/lineage
proof. Orphans owns role discovery, claim interpretation, leases and snapshot confirmation, not
another scan for Plan completeness.
Unreadable, unsupported or indeterminate evidence refuses a confirmable snapshot. There is no
separate graph interpreter, stage lease or whole orphan observation in Recovery admission.

Orphans owns one private inert `_open_snapshot` scope, not a public leased-snapshot interface.
It owns its discovery, role-parent and root resources, and associates each original immutable
entry with its independently opened lease. Checked catalogue readers close their own handles.
Application never loads claims, joins parallel lease arrays, orders them by request, or constructs
orphan eligibility/refusals. Role parents derive only from paths and supported saved Plan topology:
generation store (or initial-runtime parent while absent), preparation/publication stores,
initial-runtime parent and native fixed ancestors.

`OwnedStage.open_for_reclaim(parent, stage_id, expected_root)` opens a fresh operational description
rather than an active holder's duplicate. Busy requires positive flock conflict; Gone requires
positive original absence, not a removal claim; substitution/read errors refuse. Reclaimable needs
held leases, exact original parent/root/address/binding and complete NoRef. An outer OR candidate
reference protects the entire outer and identifies its existing Recovery leaf. Validated visible
children reserve parents; pending receipts classify ReceiptOwned and use existing receipt Recovery.
Busy is distinct from those reference classifications. `inspect` returns an immutable resource-free
snapshot/error only after its private scope closes, or preserves that primary in
`FinalizationFailure[OrphanSnapshot | LoadoutError]` if operational scope teardown fails.

On bare lease success Orphans becomes the sole closer and collects the actual ordered close
errors. The filesystem operation finalises unsuccessful opens before returning their refusal.

The versioned `orphan-snapshot-v1` ID uses existing canonical `record_id` mechanics over binding,
complete recognized inventory, role-parent/root fingerprints, classifications, complete checked
journal membership/fingerprints and needed saved-Plan ancestry. It contains no payload content
hash, trust, timestamp, PID or live descriptor. No snapshot store, new RecordKind or orphan ledger
is introduced. Disappearance/rebinding DURING a scan refuses an unstable observation; a later
complete STABLE inventory, including empty, returns a normal snapshot.

`Application.reclaim_orphans(ReclaimOrphansRequest(stage_ids, snapshot_id, confirm_id), paths)`
keeps its authored surface and directly selected installation guard, then delegates
`orphans.reclaim(guard, paths, *, stage_ids, snapshot_id, confirm_id)`. No lower module imports the
Application request. Orphans reconstructs the complete fresh snapshot and retains ALL independent
leases through confirmation, disposal and containing-parent synchronization. BOTH authored IDs,
the ENTIRE nonempty unique selection in this binding and ALL original root/parent/address/binding
associations validate BEFORE the FIRST chmod/delete. Every selected entry must be Reclaimable.
The human confirms that exact selection and snapshot; no all/wildcard/path/force/age/expiry/PID
selector exists. Changed, missing, Busy, Referenced, ReceiptOwned or indeterminate selections
refuse without deleting any selected root and point to existing Recovery where appropriate.

ONE filesystem `_dispose_tree(parent, name, root, expected_root)` serves ordinary
`cleanup_owned_stage`, terminal-receipt cleanup and orphan reclamation. Its caller supplies the
distinct real authority: positive caller ownership, matching durable terminal receipt, or this
fresh complete NoRef snapshot. It rechecks original root/address binding before chmod/delete,
never follows descendants and never closes borrowed base/liveness descriptors. `Removed` means
root absent AND parent synchronized. `Incomplete(actual_root: Absent | EntryFingerprint |
Unavailable, failure)` preserves partial deletion, mode changes and uncertainty rather than
inventing atomic rollback or untouched failure.

`orphans.reclaim` returns `ReclaimResult | FinalizationFailure[ReclaimResult]`, NEVER a raw
`LoadoutError`. `ReclaimResult` is `Refused`, `Reclaimed` or `CleanupIncomplete`. Every internal
pre-effect operational failure becomes `Refused(reason=Indeterminate(original_error))`.
Refused common fields preserve the EXACT authored StageID tuple, including order/duplicates, both
authored IDs, `current: OrphanSnapshot | None` and one closed reason. `current=None` means no
complete observation was produced and requires Indeterminate; a later predelete read/binding
failure retains the known snapshot but grants no deletion permission.

Reasons are `ConfirmationMismatch` when the two authored IDs differ, `SnapshotChanged` when equal
authored IDs differ from the fresh ID, `InvalidSelection(Empty | Duplicate | WrongNamespace |
Missing | NotReclaimable)` or `Indeterminate(failure)`. Reasons do not repeat common IDs/snapshot.
Rendering needs no request reload or hidden public context.

Reclaimed retains the authorizing snapshot ID and exact durably removed original references.
CleanupIncomplete retains that ID, original selection in CANONICAL disposal order, completed
prefix, failed original reference, actual root observation and failure. Stop at the first failure
without implicit retry. Once ANY disposal call returns Incomplete, even for the first root, the
result is CleanupIncomplete, never Refused or raw Error. No installed/borrowed roots, unknown
names, record siblings, shared bootstrap NonceStage, cache or Git-object stages are eligible.

Both operations close all private resources before returning. Orphans attaches ordered operational
close failures to the pending snapshot/error/result with the SAME `FinalizationFailure.attach`.
Known Refused/Reclaimed/partial effects remain unchanged; a close error never fabricates
CleanupIncomplete or completed success. Application's `_catalog_phase` appends/flattens outer
guard failures without double-reporting. A raw Application reclamation error means
routing/acquisition refusal BEFORE delegation. After incomplete cleanup,
inspect again and confirm a new exact remaining selection if present; Busy needs the real holder
to close, Referenced uses Recovery, and ReceiptOwned uses receipt Recovery.

If root deletion succeeded but parent synchronization failed, report
`CleanupIncomplete(actual_root=Absent)` and exit 1. A later `orphans` observes CURRENT inventory;
stable absence means no current payload action, not that the historical deletion or durability
uncertainty was settled. An old request with that missing root refuses Changed/missing; absence is
never reported as this invocation's removal. If it reappears after crash, require full new proof
and confirmation. Unlike persisted terminal receipts, orphan discovery has no saved exact-parent
absence authority: no orphan continuation/receipt/absent-sync or resume command is added.

## OMP setting ownership

The concrete OMP adapter exposes:

```text
read() -> tuple[str, ...] | LoadoutError | FinalizationFailure[LoadoutError]
compare_and_set(
    guard: LockGuard,
    expected: tuple[str, ...],
    replacement: tuple[str, ...],
) -> OmpSettingOutcome | FinalizationFailure[OmpSettingOutcome]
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
 |-- installation -> checked filesystem guard
 |-- orphans -> checked claims, leases and disposal
 |-- reviews
 |-- updates -> sources
 |-- planning
 |-- generations
 |-- inspector
 |-- Harness topology and OMP setting
 |-- applier
 +-- process, filesystem, integrity, paths
```

Target modules are:

- `model.py`: pure frozen domain values
- `records.py`: strict JSON primitives, canonical encoding, and domain-separated hash mechanics
- `config.py`: strict desired and locations parsing, cross-validation, canonical policy projection,
  and typed identities
- `reviews.py`: exact approval and sticky revocation authority with strict atomic persistence
- `sources.py`: selected acceptance/material bindings, bound inventory readers, revision-only Git
  acquisition, consumer composition and exact Source/provenance checks
- `metadata.py`: Source-independent streaming UTF-8 prefix collection and Skill frontmatter parsing
- `integrity.py`: hash consumers and one canonical implementation of versioned node framing
- `filesystem.py`: checked traversal/copy, physical guards, writing, synchronization and disposal;
  no binding parser, startup-route policy or semantic cleanup authority
- `path_syntax.py`: shared pure POSIX lexical grammar, without placement, resolution or I/O
- `paths.py`: invocation capture and standard placement only
- `process.py`: injected scoped child execution, pipes, transport and terminal execution evidence
- `installation.py`: binding records/codecs, startup admission, Pending election, bootstrap and
  LifecycleLock; private producer supplies read-only binding/phase evidence to physical guards
- `orphans.py`: complete claim loading, canonical lineage reuse, role inventory, independent leases,
  fresh confirmation, disposal decisions and resource-free OrphanSnapshot/ReclaimResult values
- `updates.py`: first-observed state, preparation, soak enforcement, and complete Review material
- `planning.py`: pure typed Plans/replay, reporting from supplied Inputs and retained prerequisites
- `generations.py`: immutable materialization/verification; borrowed inputs, no Git acquisition
- `inspector.py`: coherent managed-state observation, fingerprints, Generation and Publication
  integrity checks, checked journal membership and canonical lineage, and recorded topology
  observation without mutation policy
- `harnesses.py`: shared pure resource lowering, fresh readiness, pure topology binding and OMP CAS
- `application.py`: authored use-case coordination and explicit acquisition selection; private
  `_catalog_phase` mechanics with named whole-phase callbacks, authoritative loading, semantic
  projection, re-observation, exact Plan reconstruction/persistence and delegation; orphan
  claim/lease/confirmation mechanics remain inside Orphans
- `applier.py`: private journaled attempt execution, Generation and Publication installation,
  selector commit, restoration, settlement, revoked-content removal, and pruning
- `errors.py`: typed operational refusals and pure immutable FinalizationFailure values
- `cli.py`: finite authored request dispatch, exact rendering and effect-aware exit policy

Current `manager.py`, `planner.py`, `staging.py`, `runtime.py`, `transactions.py`, and
`documents.py` are replaced rather than wrapped. The exact useful filesystem, integrity, and Git
object-reading code is retained behind the new responsibilities. No public test-only failure
parameter remains.

### Extension and change ownership

Open/closed applies along a specific extension axis, not to every new behavior. Trusted compiled
adapters and injected processors/execution drivers are valid seams; user-loaded plugins, reflected
codecs and serialized operation callbacks are not implied. New provenance, trust, hash/layout or
native-effect meaning still requires explicit types, validation and supported-format decisions.

| Change                    | Owner                | Extension rule                              |
| ------------------------- | -------------------- | ------------------------------------------- |
| Providers/Skills/groups   | Configuration        | Existing maps, no per-instance branches.    |
| Inventory mechanics       | Sources              | Bound reader; common orchestration.         |
| Selected read/copy        | Sources              | Selected interface, never forced discovery. |
| New Source kind           | Schema/Source/Review | Explicit provenance and age semantics.      |
| Link-based Harness        | Configuration        | ViewLinkBinding guarantees the link only.   |
| Native geometry           | Harnesses/schema     | Shared lowering; permissions stay explicit. |
| Novel native effect       | Compiler/Recovery    | Typed/versioned meaning, not callbacks.     |
| Byte processor            | Sources/processor    | Existing descriptor-free consumer.          |
| Soak value/test clock     | Config/Updates       | Pure gate; completed trust is unchanged.    |
| New trust rule/basis      | Reviews/schema       | Explicit authority-contract expansion.      |
| Report explanation        | Planner/Application  | Same finalized Inputs, no saved authority.  |
| Saved-Plan material roots | Planner/Inspector    | Positive semantics versus checked status.   |
| Record kind               | Record owner/schema  | Shared strict JSON/identity mechanics.      |
| Text/JSON presentation    | CLI                  | Semantic reports/evidence stay intact.      |
| New CLI command           | Application/CLI      | Expand finite request/report vocabulary.    |
| Layout/hash semantics     | Generation/Integrity | Version identity, not algorithm selection.  |
| Runtime storage/platform  | Filesystem/Paths     | Real lock/rename/sync guarantees must hold. |
| Installation admission    | Installation         | Binding policy above physical guards.       |
| Private orphan disposal   | Orphans              | Whole operation; no caller lease protocol.  |
| Process/fault driver      | Process/private seam | One executor; no public fault parameter.    |

The Source refinement hides mechanically different inventory reads/copies behind one interface,
but deliberately preserves Directory/Git acquisition and observation asymmetry. Selected
resolution exposes the exact expectation before acquisition, without broadening its coverage.

The Harness refinement shares projection and returns canonical readiness output. Existing link
consumers and more homes/groups need configuration, not another adapter class. Another native
effect is not automatically compatible with OMP ordered-array completion/restoration semantics.

Reporting and saved-Plan retention reuse Planner-owned meaning without moving observation or I/O
there. Existing configuration drafts/codecs, processor composition, injected clock, process driver,
proposal variants and distinct verification/access/stage lifetimes already provide the needed
locality. Finite CLI/trust/Plan/compiler/Recovery families remain closed and exhaustively checked.
This map is not a claim that unknown future contracts need no redesign.

### Complete program contract coverage

The model's typed nodes carry important fields, public inputs/results, effects, resource ownership,
identity and refusals. This index maps every accepted responsibility to a navigable review question;
it is not a second schema, type implementation or permission to code before the design gate.
The [audit evidence index](audit.md#contract-evidence) separately records implementation and
exercised proof. Navigable model coverage alone does not establish either.

Each detailed protocol has one owning trace. Consumer views retain their invocation, correlated
evidence, guard/Source/journal/command ordering, explicit result admission and consumer-specific
effect-preserving teardown. They link to the owner rather than repeating its implementation or
constructor recipe. A navigation link is not a control-flow construct: failure may join required
teardown, never later dependent work. Scope shared drill-downs to the protocol their callers share,
not to one caller's complete workflow.

- Domain/configuration2: `program_target_policy`; portable groups versus machine binding instances.
- Existing schema1/field mechanisms: `program_policy_values`,
  `program_configuration_construction`; retained as-built evidence, not the future wire contract.
- Strict JSON, canonical record IDs, current wire namespaces and target format ownership:
  `program_record_contracts`; one schema-owned RecordKind, not CLI-owned schemas.
- Source capture/discovery/Git/process safety: `source_materialization_contracts`; real measured,
  retained and selected results with no fake expected hash, hidden imports or copier cleanup leak.
- Full current/bounded-proposed inventories and relocation: `preparation_inventory_and_provenance`.
- Revision observation/clock/soak/persistence order: `observation_soak_lifecycle`.
- Exact approvals, sticky revocation and saved witnesses: `review_authorization_contracts`;
  `review_approval` owns the detailed success-only conditional batch trace. Caller views link to
  it instead of duplicating eligibility/floor/write branches or rejoining refusals before writes.
- Intent-derived Source/retained material and concrete destination production:
  `material_capture_to_generation`, `source_materialization_contracts` and
  `program_generation_lifetime`; integrity never grants approval and preparations are not inputs.
- Six correlated intent/target/requirement families: `program_planning_contracts`.
- Coherent absent/managed/interrupted state and strict retained metadata:
  `program_installed_observation`; foreign or corrupt evidence never becomes a permissive state.
- Immutable program/frontier/outcomes and one-way resolution: `program_attempt_protocol`.
- Complete checked journal membership, requested-owner classification and admission before
  synchronisation: `recovery_admission`; intent-specific continuation remains in each Recovery view.
- Positive retention prerequisites and finite prune/cleanup: `program_retention_contracts`
  and `recovery_prune`; no selector commit, self-rooted delete operands or reverse trash recovery.
- Complete private-stage inventory, liveness, reference proof and exact human-selected disposal:
  `program_orphan_reclamation` and `orphan_reclamation`; Orphans owns complete resources, canonical
  lineage reuse, both confirmations and results behind inspect/reclaim, separate from Prune and
  receipt Recovery. See [built-in contract](#built-in-orphan-reclamation) and
  [stage naming/lifetime](#private-stage-ownership).
- Native/explicit binding contracts and layout4 geometry: `program_harness_bindings`,
  `program_configured_view_layout` and focused `configured_topology_handoff`; the shared handoff
  retains exact resource unions, saved confirmation, native effects and before/after routing,
  not a second complete Publication or Recovery command sequence.
- Standard placement, ordinary admission, Installation-owned TWO elections and common catalogue
  phases: `program_bootstrap_binding`, `bootstrap_binding` and
  [binding decision](adr/0002-separate-portable-policy-and-machine-locations.md).
- Physical guards/private I/O and truthful mutation outcomes: `program_mutation_contracts`.
- Process-owned scoped Git/OMP execution and terminal evidence: `program_process_contracts`.
- Explicit application load/stage/reload/reconstruct/authorize handoff:
  `program_control_contracts`, `program_installed_read_contracts`, `program_authority_use_cases`.
- Thin CLI requests/reports/confirmation/JSON/exits: `program_cli_contracts`.
- Typed details and actionable finite Recovery hints: `program_refusal_contracts`.

Read-only installed status/verification use neither desired configuration nor Sources/network.
Status may successfully report unsafe authorization; verify/apply refuse unsafe target authority.
Schema output precedes HOME/path/lock/native construction. Configuration loading belongs to
Application, concrete record schemas and facts belong to their modules, and `records.py` remains
pure strict JSON/canonical identity mechanics. No GodManager, Services bag, codec registry,
generic user operation program or reflection serialization is introduced.

Authored requests contain IDs, item keys, paths and explicit flags only. Application obtains
selected expectations, exact Review subjects, checked damage/UTC, requested-progress Recovery
checkpoints and Plan-bound handoff acknowledgements from their respective evidence owners.
CLI parsing performs no filesystem, native-tool or clock access. Schema has a raw-byte output arm,
rendered unwrapped before invocation construction. Hash reports partition the complete selected
Library into Directory/root or Git/origin/exact-revision/bounds inventories, including unexposed
entries; an empty Library returns empty collections, not an invented singleton inventory.

Git preparation acquires outside the lock, durably records first observation under it, releases for
bulk preparation and reacquires to validate/install. Approval computes the complete configuration
proposal before atomic authority append; proposal refusal creates no approval. Explicit alternative
approvals select nothing, and a valid no-selection decision returns unchanged complete documents.
Reject remains independent of current configuration, observations and eligibility.

One captured invocation environment also owns executable lookup for every child process. Anchor
PATH components using `os.get_exec_path` and `os.path.join(captured_cwd, component)` without
`abspath`, `normpath` or `realpath`; preserve empty/relative and symlink-sensitive absolute entries
when Git/OMP changes cwd, including child `/usr/bin/env node` lookup. Tool-specific safe overrides
layer over this one base, never Source-supplied executable strings.

One injected `ProcessRunner` in `process.py` returns
`ContextManager[ScopedProcess | LoadoutError | FinalizationFailure[LoadoutError]]`. Construction
spawns nothing; CLI composition binds the driver. The runner owns children, all pipes, concurrent
stderr draining, reaping and exactly-once cleanup. Git and OMP borrow only `read_stdout`,
write-all `write_stdin` and idempotent `close_stdin` inside the live scope.
There is no initial stdin duplicate, completed-only execution path or whole-blob stdout buffer.
Diagnostic retention is bounded and explicitly marked; draining continues and payload is never
truncated.

Normal exit closes input, incrementally drains remaining output, reaps and records terminal
evidence. Only after exit may the caller query `completion()` and report success; finalization
failure is a returned refusal, not a raised `LoadoutError`. Consumer exceptions remain unchanged
while owned execution is aborted/reaped. Failure before a usable lease may still mean the tool
started: only positive nonexecution proof permits `NotInvoked`; otherwise reobserve native effects.
No live I/O, descriptors or iterators escape. The post-scope terminal query exposes facts only.

Terminal completion retains the actual exit or first transport refusal with ordered later
shutdown failures. Git and OMP project that evidence before reporting success. A process
that exited zero with failed teardown is a refusal, not clean completion. An OMP setter
that may have started still requires readback; extra shutdown failures do not erase its
classified effect and do not advance the frontier.

A Git acquisition that refuses before yielding a session completes its owned process shutdown
before returning. A distinct later shutdown failure attaches to the original refusal in order.
There is no session to query on that branch. Completion of a successfully entered session
remains a separate Source outcome.

Git fetch must close and complete successfully before exact-origin acquisition proof. Its batch
reader can then remain live through observation/build/install, using one validated OID request at
a time and exact header/body/trailer/hash framing. A blob producer finishes only after full object
validation; a precise Source-private refusal carrier can unwind its byte iterator without yielding
an error as payload or suppressing arbitrary consumer exceptions. Validation/hashes close/check
before public success. Planning retains LIVE sessions through selected guarded replay. Its named
final callback closes/checks them under the SAME admitted guard before constructing pure Inputs,
planning, NoOp or Plan persistence; the phase helper does not perform this Source gate.

Desired/Initialize Apply acquires one operation-local session set UNLOCKED before staging and binds
Source for EVERY selected target entry. `stage(descriptor, material, paths, binding)` borrows the
immutable initial ReadyFinal `StateRootBinding` and closes temporary traversal/copy/writer handles,
returning complete private bytes. Its concrete outer/child checked parent/root lifetime leases
remain live for installation or explicit permitted disposal, not Source I/O. Application-owned
sessions stay live EXTERNAL to that stage through final guarded selected replay. The named final
callback closes/checks ALL acquisitions under that SAME-bound guard before pure Inputs,
reconstruction, RevalidatedPlan, attempt/journal or ownership protection. Stage does not acquire
or finalise sessions or receive a guard/invocation/runner. Late Source failure is pre-attempt
refusal and permits only eligible unclaimed-stage cleanup; no second replay acquisition,
per-Skill fetch or guarded network.
Retained intents stay Source-free; Application closes their real retained leases after staging
on every exit, not through `GenerationStage`.

### Preparation completion and diagnostics

The exact report shapes, construction table and diagnostic channels belong to
`agent_loadout.application.preparation_report`; `prepare.observation_projection` owns the
intermediate-observation case and `inspect_preparation.read_failures` owns history projection.
These are defined once in the [Application model](../architecture/model/control.c4), not
independently redeclared by Updates, the CLI or this plan.

Updates owns installation classification and the complete installed-verification read lifetime.
Its [installation contract](../architecture/model/preparation.c4) returns resource-free facts,
original uncertainty or refusal. A known durable installation is not a permanent integrity
guarantee: required later verification may fail without undoing the observed installation.
Existing same-ID material needs independent verification before reuse is established.

Application owns the public projection after mandatory Source completion and permitted disposal.
It preserves the actual pending phase evidence, not a log of every earlier successful phase.
In particular, stopping after a durable first observation must retain that fact together with
the original stopping failures and any later semantic diagnostics. No projection retries the
observation or proceeds to build/install after the stopping failure.

Source/process scopes end before their positively unused object stages can be disposed. Required
base leases remain open through permitted disposal; moved, possibly installed, protected or
borrowed bytes are never ordinary disposal operands. `_catalog_phase` owns none of that policy.
This post-install Preparation sequence intentionally differs from Plan/Apply's pre-attempt Source
completion gate under the final guard.

Diagnostic roles follow their reporting operations, not code, errno or message. Source completion,
explicit disposal, requested history and required verification/descriptor finalisation retain their
distinct meanings under the owning report contract. The same Source error occurrence is not
reported twice, but independently occurring equal-valued errors remain distinct. Grouped output is
not a global chronological event log; pure FF attachment preserves order without deduplication.

History availability is separate from immutable preparation integrity. Inspection projects the
requested history facet before attaching its read-close failures, later preparation-lease failures
and finally catalogue failures. A complete history tuple can survive later enclosing-scope
closure failure. A per-file read or close failure instead supplies no bytes for that record:
retain its error in the history facet and its additional closes in order, not partial history.
Private facts, history tuples and live leases do not become CLI primaries.
The [canonical phase contract](#private-application-catalog-phases) governs conditional attachment;
the CLI uses the report's closed projection and truthful exit status.

OMP collects its complete JSON locally through that SAME scoped seam and finalizes every native
process before classifying semantic outcomes. A failed initial get has unavailable preimage, not
invented expected state. A possibly started setter failure requires actual readback or unknown
state, even if the observed array happens to equal before.

The OS contracts are prerequisites, not proof of actual crash survival:

- [Linux rename](https://man7.org/linux/man-pages/man2/rename.2.html): open descriptors survive
  rename; `RENAME_NOREPLACE` needs same-mount/filesystem support.
- [Linux fsync](https://man7.org/linux/man-pages/man2/fsync.2.html): file sync does not sync its
  containing directory entry; explicit parent synchronization and uncertainty handling remain.
- [Linux flock](https://man7.org/linux/man-pages/man2/flock.2.html): advisory open-file-description
  locks, duplicate-descriptor lifetime and nonblocking busy refusal; no atomic lock upgrade/break.

Actual configured native contexts, reload/precedence behavior, supported platform primitives and
power-loss acceptance remain later implementation gates. DSL validation cannot satisfy them.

The CLI remains a thin renderer. Proposed workflows are:

```text
agent-loadout status
agent-loadout validate
agent-loadout hashes
agent-loadout prepare <provider-id> --revision <full-commit-id>
agent-loadout inspect-preparation <preparation-id>
agent-loadout review <preparation-id> --approve <material-key...> --confirm <preparation-id>
agent-loadout review <preparation-id> --reject <material-key...> --confirm <preparation-id>
agent-loadout revoke <tree-identity> --reason <reason>
agent-loadout repair-observations --confirm <exact-damage-id>
agent-loadout plan
agent-loadout plan initialize
agent-loadout plan rollback
agent-loadout plan recover <journal-id> [--exclude-revoked]
agent-loadout plan remove-revoked
agent-loadout plan prune <generation-id...>
agent-loadout apply --plan <plan-id> --confirm <plan-id> [--quiescent]
agent-loadout verify
agent-loadout orphans
agent-loadout reclaim-orphans --stage <canonical-stage-id> --snapshot <id> --confirm <same-id>
agent-loadout schema <record-kind>
```

Exact spelling remains subordinate to workflow tests, but these operations and separation are fixed.
`validate` concerns desired and Source readiness; `verify` concerns current published state and
does not require mutable Sources or desired configuration to match.

`orphans` reports the complete recognized inventory and snapshot ID; repeat `--stage` for each
explicitly selected Reclaimable ID and confirm that SAME snapshot ID. Both operations are planned,
not runnable in the current Python baseline. Complete inspection (including empty) and Reclaimed
exit 0 ONLY after all required finalization succeeds. Refused/indeterminate selection,
CleanupIncomplete and ANY FinalizationFailure exit 1; malformed syntax exits 2. They have no
all/path/force/age options and perform no implicit retry or background cleanup.

## Error and refusal model

Expected operational refusals are `LoadoutError` VALUES, never raised `LoadoutError` exceptions.
The target extends code/path/message with a closed meaningful `RefusalDetails` sum and finite
`RecoveryHint`, not `Any`, a context dict or universal optional-field bag. Details cover record/
resource problems, authority/time, and topology/attempt effects with exact IDs and expected/observed
evidence. Hints include replan, `ReobserveAttempt`, exact checkpoint Recovery, bootstrap resume,
native-context repair and observation repair; they never contain executable arbitrary commands.

Codes cover malformed/unsupported records, binding/lock/unmanaged state, exact stale requirements,
unapproved/revoked trees, soak/clock, Source relocation/unsafe content, native topology/CAS drift,
corrupt retained generation, compiler/journal/frontier mismatch and I/O/persistence uncertainty.
Existing three-field/seven-code behavior is as-built evidence until the later code cutover.
Unexpected programming defects still raise rather than being suppressed as operational errors.
Unsupported native filename decoding returns `UNSUPPORTED_RUNTIME` at `"$"`, rather than attributing
the process precondition to a configuration field, unsafe tree, or changed Source content.

### Semantic refusal construction

The exact constructor overloads, finite input subsets and code/detail/hint relations belong to
`agent_loadout.errors.target_loadout_error` in the [error model](../architecture/model/errors.c4).
Its related detail/hint nodes own the closed payload shapes. This section explains the design
constraints, not a second constructor list or relation table.

Semantic owners establish actual record classification, identities, physical observations and
supported recovery routes. Pure error constructors derive correlated presentation fields from
those checked facts. They do not perform I/O, load policy, sample clocks, select recovery strategy
or grant permission. Messages remain owner-authored text, never input to semantic decisions.

The containing `LoadoutError` owns the diagnostic path; every retained nested cause keeps its own
path. Record details do not store another copy. Physical locations, raw identity and fingerprints
are different evidence and remain explicit rather than being reconstructed from diagnostic text.

Construction is deliberately constrained rather than accepting five unrelated public fields.
There is no second stored reason tree, global message factory or registry. Plain construction is
not a fallback for discarding available structured evidence. Record classification stays with its
semantic owner within the declared relation, rather than being guessed from malformed bytes alone.

Contextual refusals preserve the original cause and real effect. A positively unperformed write
says nothing about earlier durable writes or overall invocation effects. Initial journal evidence
cannot acquire a fabricated checkpoint; later context uses the actual checked attempt and complete
checkpoint. Before sync, the live checked-child refusal derives its hint from the proven
reservation instead. That projection is not a stored operation cause or a new decoder
alternative. Existing typed lifecycle results are not decorated again merely for rendering.

Hints are finite diagnostic guidance, not executable commands or mutation/cleanup authority.
Source comparison has no invented saved Plan ID; unsupported observation formats are not silently
repairable damage; a native process failure does not by itself establish repair context.
Approval subjects and required-ID tuples do not acquire an invented positional correspondence.
Real claim, lineage and recovery checks stay with the owners that can establish them.

Errors may refer to pure outcome/attempt types through TYPE_CHECKING-only annotations. Fixed
non-stored discriminators enable interpretation without importing I/O implementations or adding
parallel persisted state. Existing codec owners retain their actual variant encodings.

Invalid constructor combinations are visible programmer misuse, not coerced defaults or ordinary
refusal values. Untrusted stored projections validate the same owning relation before private
materialisation, without fabricating mechanical outcomes. Preserve existing hyphenated wire codes
and the implemented three-field interface until the actual target cutover. Enforcement requires
the [real-module proof gates](#contract-verification-gates), not successful model parsing alone.

Catalog/bootstrap factories have ONE operational entry channel, never an eager outer error arm.
Their inert construction always returns a context yielding guard, original error, or
`FinalizationFailure[LoadoutError]` when failed entry also had cleanup failures. Failure cleanup
finishes before yielding either error value; no usable guard escapes those arms. This restriction
does not remove immediate errors from Source factories, parsers or other operation interfaces.

The one planned nonpersisted `errors.FinalizationFailure[T]` keeps the exact immutable primary and
a NONEMPTY tuple of actual additional finalisation failures in attempt order. Its pure `attach`
returns the primary unchanged for no failures and appends/flattens existing wrappers once. It
performs no I/O, cleanup, effect classification, deduplication or permission decision.

The carrier includes required installed-verification failure AFTER a positive installation
classification, as well as owned descriptor closure. It must preserve known InstalledPreparation
facts privately until Application builds Created; a failed read entry cannot erase a durable
installation. Source completion, explicit disposal and history remain separate semantic report
facets, not arbitrarily relabelled descriptor failures. Every owned closure is attempted once;
unexpected exceptions/cancellation remain original.

Application return types stay their concrete report/error or corresponding conditional flat FF,
not an always-wrapped Outcome. Intermediate Prepare/Plan failures preserve only their documented
durable observation/bootstrap effects. The concrete owner projects private immutable
installation/history/helper facts before public handoff; neither InstalledPreparation, a history
tuple nor any live lease joins the CLI union. Plan/Apply Source completion still precedes
planning/attempt creation under the final guard. Schema and ordinary unbound reads gain no
artificial scope.

Failed private allocation, retained-material acquisition or staging may preserve the original
refusal as `FinalizationFailure[LoadoutError]` when teardown also fails. Never wrap a live
`OwnedStage`, `RetainedMaterial`, `GenerationStage` or internal loaded configuration as a public
primary. These failures stop routing and subsequent work. Orphans maps a failed lease acquisition
to its exact `Refused(Indeterminate(original_error))` before attaching the same ordered secondary
failures; its reclamation result never leaks a raw error or failure-wrapped live capability.

CLI renders FinalizationFailure as ONE typed top-level error with `kind=finalization_failure`,
`primary: {result: ...}` OR `primary: {error: ...}` and `failures` using existing error projections.
Its closed primary variants reuse existing report/record projections plus StateRootBinding for
the intermediate bootstrap effect, not Any/reflection. Text prints primary facts then identified
finalization errors. Every FinalizationFailure exits 1 regardless of its primary; schema remains
unwrapped bytes without invocation or scope, and ordinary unbound reads invent no completion.

Unsafe-tree refusals escape included filesystem entry names as ASCII, so non-UTF-8 names and control
characters cannot disrupt UTF-8 diagnostics.

Argparse usage errors return 2; expected refusal, interruption, durability/observation uncertainty,
applied-but-unsettled or cleanup failure returns 1; complete success and semantic no-op return 0.
Text and a versioned `output_version=1` JSON envelope render the SAME typed report/outcome/error,
including truthful effects. Schema emits its schema bytes directly. Tests assert state and codes,
not incidental prose or a source-text mirror.

There is no force bypass for trust, identity, unsupported formats, foreign path ownership, partial
unmanaged state, or Recovery drift.

## Implementation and manual changeover

The rewrite is current-format-only. It has no old-layout reader, automated migrator, imported
approval privilege, migration journal or migration-specific Recovery. The single operator will
perform one supervised changeover after the replacement works. That procedure is not a second
product subsystem or a temporary reimplementation of the same journaled migrator.

### Implement and prove the replacement privately

Develop against isolated homes and new-layout fixtures. The deployed v0.4.0 tool and real home
remain untouched while the replacement is built. Keep tree-hash v2 and useful checked filesystem/
Git-object mechanics, not obsolete module ownership or old-layout execution.

Before real-home use:

- prove normal preparation, explicit Review, initialization, Publication, Rollback and Recovery
- verify fresh and retargeted discovery through the stable-root -> `current` -> Publication wrapper
  -> Generation View chain on installed OMP, Claude, Codex and Gemini at their reload boundaries
- inspect complete relative assets, names, Provider precedence and duplicates
- verify OMP changes preserve unrelated configuration and interrupted set/reset remains truthful
  when `current` is absent
- prove selector visibility and explicit parent synchronization on the actual filesystem
- inject failure before and after every normal durable operation and Recovery operation
- interrupt initial journal persistence after rename but before result delivery, preserving exact
  restart material and descriptor closure under the shared lifetime contract
- restore failed initialization with nonempty `0555` payload directories and complete the existing
  receipt-only cleanup without touching live or newly installed same-ID material
- prove both bootstrap elections across same-HOME/different-XDG and two-HOME/shared-XDG contenders,
  complete Pending publication, checked parent creation and delayed Pending rechecks before lock
- after a bare successful election, fail the pre-lock Pending reread and its close: Created
  preserves the original durable write, actual read error and ordered closes, while Reused
  preserves the error and closes without claiming creation; neither creates a lock or authority
- after a durable Pending-to-Bound write, fail the exact reread and close: retain the original
  Bound write, actual read error and ordered closes, with no promotion, usable guard or
  fabricated write uncertainty. A failed or uncertain replacement cannot supersede Pending
  evidence, and a pre-existing Bound is not an own write
- on both fresh and resumed Bound-stage setup, inject no move, a parent sync failure after
  rename, and a final verification failure after confirmed durability. Keep their distinct
  outcomes, with `StagePromoted` only in the last case; resumed promotion needs no own anchor
  write. No refusal yields a guard or runs the callback
- fail required entry closure after durable promotion, then check the cause and later close
  order. After bare `ReadyFinal`, callback and exit use existing contracts, not `BootstrapRefusal`
- prove inert UNENTERED catalog/bootstrap contexts create/read/allocate nothing; enter each selected
  scope once and propagate finalised entry errors unchanged, retaining exact bootstrap evidence
- prove the [private phase contract](#private-application-catalog-phases), including named callback
  early returns, ordered teardown, semantic projection and unchanged exceptions/cancellation
- prove unlocked Source-first generation staging, real retained copying, explicit root sealing,
  child-only consumption and four-argument binding checks without premature lifetime closure
- prove exact journal normalization before checkpoint construction, visible-child reservation and
  matching terminal receipt creation/absence synchronization without guessed durable checkpoints
- prove built-in orphan inspection/confirmation/reclamation, live-directory leases, full claim
  scans, partial removal and stable-empty versus historical sync-failure uncertainty

AL-CHECK-004 owns installed-Harness wrapper-chain acceptance; AL-CHECK-005 owns interrupted OMP
configuration, selector visibility and explicit synchronization in an isolated home. These checks
do not prove survival of an actual kernel or power loss. A failed native topology gate requires an
explicit design decision, not silently mixed native/shared discovery or a weaker guarantee.

### Prepare the manual changeover

Only after those gates pass, capture and verify the exact old configuration, installed Skill
bodies, relevant state, discovery links, Source locations and semantic OMP arrays needed to restore
the old installation. Keep backups outside active discovery and new-tool-owned runtime/state.
Source commits alone do not establish that external inventory or provide a recovery copy.

Author the replacement's desired and locations documents explicitly. Use ordinary preparation and
Review to establish every new approval; old labels, backups and installed hashes grant no imported
authority. Git observation and soak start honestly under normal policy, without backdated evidence
or a changeover exemption. Rehearse the workflow in isolation, but do not transplant rehearsal
bindings, journals or authority as a conversion path. The real installation establishes its own
normal authority after conflicting old state is set aside; plan for any configured soak delay.

### Perform one quiescent switch

Stop the old publisher and quiesce affected Harnesses. After verifying the recovery source and
exact targets, manually detach only the old managed integration and set aside old tool-owned
runtime/state/configuration that would conflict with a fresh installation. Do not run old and new
publishers concurrently or use either executable against the other's state.

The new tool then uses its normal bootstrap, preparation-backed approvals, explicit Initialize
Plan and confirmation. It establishes a fresh installation binding and persistent lock identity;
it need not capture or promote the old lock inode. Existing or partial foreign state still
refuses, never implicitly adopts old records or creates empty replacement authority.

Verify actual discovery, complete assets, native settings and normal new-format operations before
retiring old paths. If new initialization is interrupted, resolve it through normal new-format
Recovery before any supervised switch back. Restoring the old executable requires its matching
verified old state; do not reinterpret new state as old-layout data.

Retain the verified backups until the operator explicitly approves their deletion. No commands in
this plan execute the changeover now; exact paths, contents and confirmations are established at
the actual point of change.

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

## Contract verification gates

Model-first design does not mean model-only proof. LikeC4 validation checks DSL structure,
references and layouts; metadata signatures are documentation, not Python declarations. It does
not prove type compatibility, producer/consumer data flow, error correlations, effect preservation
or resource ordering. Current Python checks exercise only implemented modules.

Exact fields and admissibility rules belong to their named owning C4 type; operation contracts own
ordering and producer/consumer obligations. This plan retains cross-module rationale, invariants
and proof requirements. Views project routing and link to those owners; the audit records decisions
and evidence, not another live schema. Change facts at their owner rather than copying declarations.

Before implementing a slice, trace every required result field to its explicit input or producing
owner, and enumerate success, refusal, uncertainty and later-finalisation paths. No callback,
hidden configuration read or invented value may fill a missing contract input. The owning model
and prose must agree, but agreement is still a reviewed design claim rather than execution proof.

An implemented slice is ready only after its REAL module interface establishes these guarantees:

- **Construction:** typed semantic inputs constrain valid refusal/result combinations; negative
  construction cases must fail at the intended static or runtime seam. Untrusted wire values need
  actual validation, not merely annotations. Public code/details/recovery projections must agree.
- **Effects:** behaviour at pre-effect, durable-effect and uncertain-effect failures preserves the
  exact known outcome and references. A later failure must neither invent absence/no-effect nor
  erase creation, observation or possible persistence.
- **Finalisation:** return, refusal, exception and cancellation paths attempt required owned
  teardown once, preserve original exceptions and classify every additional failure once. Scope
  closure precedes public handoff; live capabilities and private phase evidence do not escape.
- **Policy and identity:** relevant policy changes, historical evidence, reuse and exact-ID
  requirements are exercised through public behaviour. Do not replace this with tests of copied
  fields, forwarding, incidental wording/defaults, source text or mock echoes.

Use the owning Python types and functions when they exist, with static checks across actual
callers and focused behaviour/native checks at their real seams. Do not add mirrored signatures,
signature-only stubs, a second specification language or fake builders to make the model appear
machine-checked. Contract metadata follows implemented facts at cutover; it is not a second type
system.

The [audit evidence index](audit.md#contract-evidence) records the exercised module/test/probe and
its limits. Until real implementation and these checks exist, target error and outcome contracts
remain Modelled only, even when current Python tests and every diagram validate. The current
model-first scope explicitly defers that runtime proof; no checker is claimed to close the gap.

## Required behavioral proof

The replacement must prove at least:
Current evidence is linked from the [audit](audit.md#contract-evidence). These remain end-to-end
acceptance obligations; a native primitive probe does not prove an unimplemented module.

- formatting-only desired edits are no-ops while every semantic mutation appears in the Plan
- plan the same exact body at different timestamps: keep one record and its first timestamp;
  the later report uses that record without another write
- an interrupted visible Plan save can be confirmed by an exact later same-body save; a
  corrupt, different, substituted or unsynchronised occupant never permits confirmation
- a required close failure after confirmed Plan durability preserves the actual stored record
  in the finalisation error report, not a fresh timestamp or successful confirmation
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
- exact subject/preparation retries reuse approval facts without timestamp duplicates or re-soak
- first-observed soak boundaries, retries, clock rollback, and policy changes
- Git preparation retains the checked initial wait exactly once through canonical whole seconds;
  wait-only changes during capture/install do not overwrite it, while NEW approvals use current
  policy and retained reading/saved Plans/completed approvals do not gain a current-wait gate
- Reviews alone classifies reused/missing exact subjects after proposal validation; reuse bypasses
  current Source kind/root, damaged observations and a clock callable that must not be invoked
- reuse after an unconfirmed Review authority replace synchronises the exact existing entry
  without a new fact or clock sample; failed sync never yields Approved or AlreadyRevoked
- observation repair binds its CAS to its own checked damaged entry; a stale confirmation,
  read/close refusal or unsupported version neither samples UTC nor writes a repair
- missing Directory approval uses current kind/root and timestamp only; missing Git uses strict
  observations, current origin/ORDERED bounds/wait and one UTC sample; alternatives need no
  selected-Library entry, and revoked/mixed/ineligible batches append no partial fact set
- first approval after Directory relocation requires the new root authored through Prepare and
  Review; root-only output is `AlreadyApplied` with provenance visible. Exact approval reuse can
  still propose an unapplied root; a new approval after reverting the root refuses
- configuration/proposal refusal precedes approval/observation/clock/dependent writes; final
  authority/batch preparation precedes Git floor writes, and floor uncertainty prevents append
- preparation before-copy borrows supplied retained bytes with old Sources unavailable, and closes
  the real lease on success, refusal and exception without hidden path resolution
- retained opening occurs only after successful initial helper finalisation and projection:
  failed initial close never opens it; the existing unguarded operation rechecks exact generation,
  names, full runtime/store/root binding, identities, descriptor and content; concurrent pruning
  refuses closed without reservation, fallback or weaker final baseline/Plan revalidation
- generation material is derived from intent with no persisted route map: Source for every staged
  Desired/Initialize name, retained-only reduced survivors, no prepared input or Source fallback,
  and separately verified non-Initialize whole-generation reuse
- real retained copy returns the original exact subject and checks permitted membership/binding;
  ONE full postassembly Generation candidate walk independently verifies every copied tree/layout,
  with no extra unconditional per-tree walk; Source destination verification stays distinct
- Application-owned retained leases close on every staging exit and never enter Applier execution
- `open_directory_root` hands ownership to each newly opened descriptor BEFORE a fallible old-fd
  close; inject an error after a real OS close through that public boundary and prove original error
  preservation, no old-fd retry and no lost new descriptor
- native/retained/Git callers use the SAME parent/raw/mode/chunks/consumer `write_stream`; it owns
  exclusive child-file creation, write-all before update, explicit seal, finish and output closure,
  with no Source-created/borrowed `PrivateFileDestination` or cross-interface file `seal()`
- planned native producer exhaustion includes complete EOF AND canonical source-stability checks
  before file seal/finish; the existing raw iterator/context-exit order is not sufficient unchanged
- Git producer exhaustion validates exact body/trailer/OID, not process EOF; file results return
  only after ALL owned output descriptors close, and output-close failure prevents acceptance
- root/directory sealing stays explicit after validated, sealed and closed children; native modes,
  empty directories, child-before-parent sync and required producer-scope closure remain mandatory
- producer/read/update/seal failures skip finish; arbitrary exceptions/cancellation stay original,
  expected errors are attributed at semantic owners, and partial private effects remain truthful
- stage uses the immutable initial Bound view as its fourth argument; final install checks the SAME
  binding, and an observed move consumes only the candidate child
- durable Generation installation followed by failed installed-read entry, integrity verification
  or required closure retains actual durable outcome, original failure and exact references;
  Applier advances no successful frontier and installs no wrapper without verified integrity
- an occupied compiled Generation slot, including the same ID at another inode, retains actual
  `NotPerformed` evidence and consumes neither stage operand; no adoption or frontier advance
- installer success requires all owned closures; late close after a durable move retains that
  move, and late close after occupied-slot refusal appends to the original rename failure
- verifier refusal plus multiple closes remains lossless through wrapper/installed/retention reads;
  no pure input, successful snapshot, wrapper, prune Plan or deletion follows a failure-only FF
- Generation pre-invocation refusal with unreadable resource retains real InFlight checkpoint,
  original error and fieldless no-invocation evidence without copying expected-before as actual;
  invalid admission performs no further guarded reads/writes
- strict operation-failure round-trip accepts durable change with later verification refusal and
  the supported no-invocation alternative, rejects wrong-operation/extra-field uses, and preserves
  distinction between historical outcome and current observation in text/JSON
- whole-generation reuse requires fully closed verification under the final guard before pure
  reconstruction/attempt; failure stops without inventing an InstallGeneration operation
- a staged destination becomes occupied during unlocked staging: refuse before attempt
  reservation, keep the candidate caller-owned and never switch the attempt to whole reuse
- safe Recovery after revocation preserves an attempted-only discovery root in the old fold
  for both staged and verified-reuse targets, without putting it in the new safe topology
- an uncommitted operation failure remains in the report even if journal-detail persistence
  fails; a confirmed later checkpoint changes recovery guidance, not the historical failure
- retention inventory forwards the same explicit paths as the supplied observation and guard;
  Prune/FinishPrune refuse verifier failure before inputs/deletion, while receipt-only cleanup
  performs no retention or inventory read
- same-ID preparation reuse disposes only its positively unmoved duplicate; late session/disposal
  failures preserve exact `Created` or uncertain-install effects and truthful unsuccessful reports
- malformed rejection-history contents do not block intact immutable preparation access or approval;
  history inspection reports damage separately, while unsafe fixed wrapper geometry still refuses
- retry the exact rejection event after an append whose directory sync failed: verify, sync
  and recheck only the matching entry before reporting it as recorded; never append again
- a changed occupant or failed retry sync never yields Rejected; a new timestamp identifies
  a different event, and a close failure after durability preserves the actual recorded event
- crash before `current` restores the before-state; crash after durable `current` settles success
- crash and Recovery before and after every other durable operation
- initial journal rename/result-delivery uncertainty preserves original outcome/frozen restart
  references without checkpoint; exceptions do not unlock caller disposal
- same-address link retarget and inverse Rollback use one measured preimage and one replacement;
  same-side selector conflicts or cross-address physical aliases still refuse
- mixed selected Git OIDs use distinct exact sessions; same pair shares one across Providers;
  a per-key swap with the same pair set fails final replay without a guarded acquisition
- checked membership includes a visible child before durability; a partial tuple, wrong claimed
  parent fingerprint or unreadable potential final journal never admits parent progress
- targeted Recovery checks only the component's saved Plans; global absence uses whole membership
- visible terminal contents with an unsuccessful directory sync do not prove settled authority;
  status and verify are read-only, and dependent work stops on barrier/recheck/close failure
- one checked directory barrier suffices under file-before-rename; no barrier for an empty set,
  no inferred checkpoint/receipt completion, and no sync of a different parent
- a receipt-only child never replaces the installed terminal owner; unfinished authoritative
  children block unrelated work and do not trigger automatic Recovery
- same-guard widening and post-write refresh reuse unchanged component proofs without stale
  membership, invalidating changed ancestry and rechecking cross-component claims
- an unexecuted Rollback Plan pins its target through the full Plan catalogue, not journal
  lookup; incomplete, changed or close-failed membership never admits retention or orphan disposal
- a checked regular-file read/check plus close failure preserves both in order through a later
  parent/guard close; close-only failure supplies no bytes, entry fingerprint, absence or authority
- after validating a record, rebinding its parent or replacing the leaf with equal bytes never
  lets CAS or exact-entry sync use the replacement as the accepted record
- a checked directory open that fails after acquiring a descriptor returns no lease, closes every
  owned descriptor once and preserves the original refusal plus any later close failures
- checked-child guidance needs no sync, fabricated checkpoint or persisted error relation;
  completed planning syncs the actual terminal owner before NoOp, confirmed Apply instead refuses
- a pending-receipt grantor cannot shadow a visible cleanup child or resurrect completed receipts;
  receipt-only admission adds no installed, current, native or retention checks
- terminal outcome and original-stage receipts share one replacement; observed consumed candidates
  leave only their original outer, positively unmoved candidates remain with theirs, and absent
  receipt roots synchronise only their original pinned parent, not installed/rebound replacements
- stage/candidate/trash/abandoned-runtime addresses remain single-use while old facts or receipts
  can name them; restart after partial cleanup or unconfirmed root removal preserves legitimate
  original-root eligibility, and same-ID reinstallation/later prune cannot recreate an old operand
- Frontier stores only `Ready(n) | InFlight(n)` with exact bounds and derives the in-flight index
  from `n`. Historical `FailureObservation.operation_index`, write-ahead/count advancement,
  folded-resource comparison and native third-state/unavailable/possibly-invoked rules are unchanged
- every incomplete receipt remains Pending after partial chmod/deletion, root absence, parent-sync
  failure or unconfirmed progress persistence; Completed requires exact absence, parent sync and
  required durable progress, with the SAME receipt-bound remover and no unrelated-work blockage
- fixed Pending and final-state NOREPLACE independently exclude same-HOME/different-XDG and
  two-HOME/shared-XDG split/adopted authority; winner nonce and pre-lock/under-flock rechecks defeat
  delayed Pending contenders without recreating Bound damage
- a pre-lock Pending write whose before identity cannot be checked preserves unknown evidence,
  never substitutes an earlier absence, and admits no allocation
- a successfully transferred orphan lease closes once; a later close failure retains the
  actual snapshot/reclamation/disposal outcome with ordered teardown errors
- unentered catalog/bootstrap factories are inert; all operational checks/effects/refusals occur on
  entry as values, with failed-entry cleanup complete and original entry error/effects preserved
- successful scope exits attempt all physical/parent closures once; completion and pure attachment
  preserve pending result/error/effects, flatten errors in actual order and make CLI exit 1
- named whole-phase callbacks finalise all nested borrowers on early value returns; only the
  helper enters/exits selected catalog/bootstrap contexts and reads guard completion; unexpected
  exceptions/cancellation unwind and remain original
- private Inputs/configuration/baseline helper failures never escape publicly: effect-free snapshot
  failure projects first close error plus remaining failures, while only explicit completed
  bootstrap preserves StateRootBinding and durable first observation preserves
  RevisionObservationState; ordinary snapshots containing a binding invent no bootstrap effect
- Prepare maps resource-free installed/uncertain/error facts once after mandatory Source/disposal;
  Source-only additional failure produces NotCreated, while the SAME already surfaced Source
  occurrence is not duplicated and independent equal-valued failures remain distinct
- Git acquisition that refuses before yielding a session accounts for every already-started
  scope; distinct later shutdown failure follows the original error without a completion query
- a transport refusal followed by pipe close failure retains both through Git shutdown and
  OMP read or effect classification; a zero exit with failed teardown never admits success
- failed first-observation finalisation with each of the four Source/disposal combinations retains
  SAME durable O and original stopping D prefix, appends later closes L in order, projects
  NotCreated(O,S,C) ONLY for additional semantic diagnostics, and never builds/installs/retries;
  invalid bare/wrong-effect/no-semantic-diagnostic observation arms refuse at the public boundary
- positive new durable install followed by failed installed-read entry/verification retains
  Created; failed same-ID verification never invents reuse, but later close failure preserves reuse
- history failure remains Inspected.rejections, close-only failure preserves complete history, and
  history/preparation/catalogue close vectors attach once without leaking tuple/facts/live leases
- initial NotPerformed plus mismatch OR binding-read I/O refusal retains original cause, exact
  frozen references and actual revalidation evidence; no dependent effect/checkpoint/Recovery/
  caller deletion occurs while Protected, and every descriptor closes once
- semantic constructor negative proof rejects wrong code/detail/kind/hint/attempt/checkpoint,
  duplicate AttemptFailure decoration, fabricated outcome tags and unsupported observation repair;
  current wire strings remain unchanged and strict decoding cannot bypass the same relation
- Plan/Desired/Initialize final callbacks close/check external Sources under the SAME guard before
  pure Inputs, planning, NoOp, persistence, reconstruction, RevalidatedPlan, attempt or protection;
  helper extraction neither skips these gates nor applies them to Preparation's different order
- OwnedStage.close attempts root AND parent fd closes once, returns every error in actual order,
  and semantic owners attach the complete vector once without fd retry or duplicate diagnostics;
  CheckedDirectory's single-fd close keeps its distinct None-or-error return
- an intermediate observation/bootstrap close failure preserves its existing durable effect only
  inside FinalizationFailure and stops later work; arbitrary exceptions/cancellation remain original
- bound closed-role StageID grammar/parent derivation, separate unbound object namespace, directory
  flock with operational fds, duplicate-alias close-only lifetime and creator/reclaimer allocation
  races; unsupported locks, substitution or unreadable binding refuse before writes/deletion
- orphan scans validate ALL required claims and protect outer/candidate references and receipts;
  Busy requires positive conflict, malformed/indeterminate evidence yields no confirmable snapshot
- Orphans owns the complete claim/parent/root/lease scope behind inspect/reclaim, reuses canonical
  AttemptLineage derivation and closes ALL resources without a public lease join/order protocol
- reclamation pre-observation failures preserve all authored inputs as RefusedIndeterminate;
  known snapshots survive predelete failures, and no raw Error escapes delegated reclaim
- Orphans scope-close and outer guard-close failures flatten around exact Refused/Reclaimed/partial
  primary values without falsely claiming untouched cleanup or completed success
- fresh snapshot/confirmation IDs and every unique exact selection validate before the first delete;
  no current/Review/Source/native health gate, implicit bootstrap or excluded-namespace cleanup
- shared disposal stops at first failure with exact completed prefix and actual partial root state;
  Gone-during-scan refuses, later stable empty inventory succeeds, root-absent/parent-sync failure
  remains an unsuccessful historical uncertainty with no orphan resume/absence-sync command
- desired and Source independence of Rollback and Recovery
- revoked predecessor refusal and confirmed safe Recovery
- OMP unrelated-setting preservation, interrupted set/reset handling, and semantic array restoration
- selector replacement and parent-directory synchronization on the actual filesystem
- retention roots and exact confirmed pruning
- installed OMP, Claude, Codex, and Gemini discovery at documented reload boundaries

## Inputs required before real changeover

The replacement can be implemented without deployed-state conversion. Real-home use still requires:

1. Verified backups and the exact old integration/state targets for a supervised quiescent switch.
2. Authored desired/locations configuration, including explicit Git `minimum_soak_seconds`.
3. Ordinary retained-material-backed approvals with honest Git observation and soak where required.
4. Successful installed-Harness discovery, interrupted native-setting and actual-filesystem gates.

These are manual deployment inputs, not a baseline-import interface or an automated migration
protocol. Until they are available, development stays isolated and the deployed tool remains intact.
