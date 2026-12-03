# Separate portable policy from machine-local bindings

- **Status:** partially superseded by
  [ADR 0003](0003-simplify-lifecycle-storage-and-harness-bindings.md)
- **Date:** 2026-09-18
- **Target scope updated:** 2026-11-01, schema 2 and configurable Harness bindings

> **Note (`next` branch):** The portable `desired.json` vs. machine-local `locations.json` split
> remains accepted. The native Claude/OMP binding variants, two-phase bootstrap election, and
> `orphans.py` reclamation sections below are superseded by
> [ADR 0003](0003-simplify-lifecycle-storage-and-harness-bindings.md) (pure `HarnessBinding`
> symlinks, `locks.py` two-lock exclusion, and ordinary `prune`).

## Context

Agent Loadout must identify who provides each Skill, where exact contents come from, which reviewed
contents belong in the Library, and which Harnesses receive them. Git origins are portable policy,
but absolute Directory Source roots vary by machine.

The v0.4 implementation hardcodes William's authored root and maps every owned Provider to it. The
first rewrite draft removed that name from code but placed absolute Directory roots inside
`desired.json`, making the complete desired policy machine-specific.

The first accepted rewrite schema limited machine input to Directory roots and fixed native
integration. A concrete requirement now includes configurable destinations, several native profiles
and per-consumer extras. This changes the target, not the meaning of the implemented schema-1 code.
The portable/machine split remains; tool state/runtime/cache/lock placement stays standard-derived.

## Decision

Use two human-owned documents with no overlay or precedence stack:

```text
$XDG_CONFIG_HOME/agent-loadout/desired.json
$XDG_CONFIG_HOME/agent-loadout/locations.json
```

Target `desired.json` schema 2 owns Source kinds/origins/soak, Library selections and one portable
Loadout with shared plus named addition sets. Group identity is independent of machine binding IDs,
and locally unbound groups remain valid complete portable policy.

Target `locations.json` schema 2 owns both acquisition roots and concrete consumer bindings:

```json
{
  "schema_version": 2,
  "directory_roots": {},
  "harness_bindings": {}
}
```

The Directory key set still exactly equals configured Directory Providers. Bindings are a closed
sum: `ViewLinkBinding(path, ViewSelection)`, `ClaudeHomeBinding(home, addition_set)` and
`OmpProfileBinding(home, agent_directory, addition_set)`. `ViewSelection` is the closed
Shared/Additions/Effective sum over portable groups. No arbitrary adapter lookup, command,
path template or precedence stack exists.

Generic view links promise exact filesystem projection only. Native Claude forces the effective
View at its recorded launch HOME. Native OMP requires BOTH that HOME's shared root and its
profile-scoped additions setting; `PI_CODING_AGENT_DIR` does not move native shared discovery.
The operator must launch clients in the recorded context. Retiring an OMP binding detaches its
owned setting to `[]`; precommit Recovery restores exact pre-transition semantics, not a historical
pre-tool baseline. Other native configuration stays outside ownership.

Tool placement still derives from primary HOME/XDG. Runtime geometry and the permanent
`catalog.lock` are versioned invariants, not authored destination paths. Configurable bindings use
generation layout 4 with stable shared/additions/effective selectors; machine paths/settings remain
in topology and Publication, never Generation identity. Root/profile changes require an exact
quiescent handoff; one atomic selector does not make several root changes atomic.

Schema-1 `DirectoryLocations` and fixed Loadout fields remain labeled as implemented evidence.
The later authorized runtime cutover replaces all callers/codecs together with no normal-runtime
compatibility aliases or an intermediate fixed-topology deployment.

### Canonical installation binding

A Publication-only binding is too late to serialize first authority creation. Atomic state-directory
bootstrap alone protects only one XDG state path, not two competing state roots for the same HOME.
One fixed `HOME/.agents/agent-loadout.binding.json` owns that installation association,
not Review truth. This is a distinct necessary fact, not a second ledger or readiness replica.

Keep TWO independent no-replace elections. The fixed HOME-derived Pending claim selects one state
root before candidate authority creation. Nonce-stage -> final state `NOREPLACE` separately elects
one claim-owned root/permanent lock per storage namespace. The latter is not redundant: a native
two-HOME/one-XDG probe showed that creating empty authority in place could let HOME B adopt HOME A's
lock inode without an attacker. One HOME anchor cannot arbitrate another HOME's shared XDG target.

The installation-owned private `_claim_pending_binding(paths, proposed)` is the finite pre-lock seam
for explicit bootstrap only. Checked storage-parent creation makes missing tool parents `0700`,
preserves existing modes and synchronizes/rechecks child-before-parent ancestry. The shared private
filesystem `_write_record` and `_synchronize_entry` mechanics publish a complete synchronized
canonical private sibling at the fixed Pending leaf with expected absence and `NOREPLACE`.
Ordinary record facades still require a real guard; no optional/fake guard is introduced. A loser
strictly checks the winner's runtime/state placement, uses the WINNER's nonce and synchronizes/
rechecks its exact anchor/ancestry before allocating candidate state.

Pending acquisition opens only that nonce scaffold and rereads the canonical anchor BEFORE lock
creation, then again under acquired flock. A delayed Pending contender after Bound/final promotion
cannot create a second lock or authority. Containment is limited to a positively self-created
exact empty scaffold; shared/unproven leftovers refuse. Bind the staged permanent lock identity
durably BEFORE final state-directory installation, retaining the same guard/inode.

Bound means identity-bound, not ready: restart can finish only the exact existing sealed EMPTY
nonce-stage. Missing/mismatched Bound state is damage and cannot bootstrap again. Strict complete
empty records belong to initial sealing/stage promotion; ordinary final acquisition checks
Bound/root/held-inode identity only. Each use case owns required record health, so observation
damage cannot make its own repair route unreachable or reset Reviews.

Ownership stays explicit: `paths.py` captures invocation and resolves standard placement;
`installation.py` owns binding records, routing, both elections, bootstrap and LifecycleLock.
`process.py` owns native child execution. Filesystem retains the physical LockGuard and private
`_hold_catalog_lock`, not a binding parser or StartupRoute interpreter. Installation supplies
read-only binding/phase evidence through its private guard producer; the SAME held inode survives
Pending, durable Bound-stage and final admission without a second manager or context owner.

Catalog/bootstrap factory construction remains inert; operational effects/refusals are entry VALUES
and failed-entry cleanup finishes before yielding an error. Application explicitly selects the
context, then its private `_catalog_phase` alone performs enter, named whole-phase callback, exit
and guard completion attachment. Installation still owns acquisition and physical closure.
The [canonical phase contract](../rewrite-plan.md#private-application-catalog-phases) defines the
mechanics and concrete-owner projections, including Preparation's install evidence before required
Source completion and complete report assembly. It changes no public return type or CLI union.
Sources retain semantic completion; existing owners retain disposition/deletion. No resource
framework, effect registry, new route or result algebra is introduced. Bootstrap entry refusals
keep the latest durable milestone of this invocation and the original cause, including a durable
promotion followed by failed final verification. Unexpected exceptions/cancellation remain
unchanged. Operational LoadoutError is never raised. Every FinalizationFailure exits 1.

Retained material opens through the existing unguarded operation only AFTER successful initial
scope finalisation and concrete-owner projection, using the exact verified generation and names
with full runtime/store/root binding, identity, descriptor and content rechecks. Missing/drifting/
pruned bytes fail closed. This can change refusal precedence during concurrent pruning; neither
old guarded opening nor the new ordering reserves later unlocked copy inputs. No reservation,
fallback or stronger retention guarantee is implied, and final baseline/Plan freshness is unchanged.
The helper centralises repeated mechanics without acquiring Source or disposal authority.
This remains planned design, not implementation or new behavioural proof.

The later single-user changeover remains manual: stop the old publisher, preserve verified backups
and detach conflicting old integration before ordinary fresh bootstrap. There is no migration
guard, old-inode promotion, imported approval privilege or legacy normal-startup branch. Detailed
ordering and uncertainty belong to the [rewrite plan](../rewrite-plan.md#location-ownership) and
`program_bootstrap_binding` / `bootstrap_binding` model views. Native probes establish the
specific lock/election behavior, not implementation completeness or power-loss durability.

### Bound private-stage naming and reclamation

The resolved immutable `StateRootBinding` supplies the canonical namespace for closed-role
`StageID.new(binding, role)`. It is the fourth read-only
`stage(descriptor, material, paths, binding)` argument: paths has placement only and Generation
identity stays portable. The binding is not a guard, session owner or permission; final install
rechecks the SAME Bound identity. A stage name alone never permits deletion.

The accepted built-in orphan workflow delegates whole `inspect` and `reclaim` operations to
`orphans.py` within Application's explicitly selected existing-final `_catalog_phase` callback.
Orphans owns complete checked Plan/journal/ancestor loading, reuses canonical read-only
AttemptLineage derivation and
keeps independent root leases associated with original immutable entries through confirmation,
all-selection binding preflight, disposal and parent sync. No public leased snapshot, Application
lease join/order protocol or Applier orphan policy remains. Both IDs and every exact selected
StageID validate before any chmod/delete.

The same private disposal primitive still serves caller-owned, durable-receipt and fresh NoRef
authorities without conflating them. Reclamation pre-effect failures are Refused values retaining
all authored inputs and any complete snapshot; after ANY incomplete disposal, preserve actual
CleanupIncomplete effects. Orphans closes all private resources before returning, wrapping known
snapshot/error/result in the SAME FinalizationFailure value when teardown fails. The Application
phase helper combines later guard errors without losing effects or claiming completed success.

Shared bootstrap NonceStage, Git-object/cache stages, installed/borrowed roots, record siblings and
unknown names are excluded. No orphan ledger, automatic cleanup, plugin cleanup or resume command
is introduced. See `program_orphan_reclamation`, `orphan_reclamation` and the
[owning plan section](../rewrite-plan.md#built-in-orphan-reclamation) for outcomes, partial-removal
truth and why later stable absence cannot settle historical sync uncertainty.

Directory approvals and Generation provenance retain the exact resolved `{root, path, tree}`
subject. Moving a root requires inspection and a new provenance approval, but unchanged bytes
produce an empty content diff and require no pretend second content review. Rollback and Recovery
of retained Generations do not require the current Source root.

## Consequences

Positive:

- desired Library and Loadout policy can move between machines
- personal directory names never enter application code
- Directory roots are explicit and unambiguous
- explicit binding variants preserve native guarantees without a plugin framework
- Source acquisition receives resolved inputs instead of discovering user-specific paths
- portable selection does not depend on local profile names or destination paths

Negative:

- operators maintain a second small configuration document on machines with Directory Sources
- copying desired policy does not copy current trust; new roots require exact approval
- a future real second Source for one Provider requires a schema migration in both documents
- configured profiles/views and quiescent handoffs expand the explicit acceptance surface
- the installation-binding anchor adds a durable bootstrap protocol that must be crash-tested
- two independent elections and stage-liveness/NoRef proof need separate race and failure tests;
  native behavioral probes are not production or power-loss acceptance

## Alternatives

### Keep absolute roots in desired.json

Simpler parsing, but forces otherwise portable policy to diverge per machine and entangles policy
identity with checkout placement.

### Configure every installation path or arbitrary adapter

Still rejected. Concrete consumer bindings satisfy a real requirement; arbitrary runtime/state/lock
placement, user-supplied scripts and generic mutation recipes duplicate authority and expand the
proof surface without a supported workflow.

### Keep only fixed Harness destinations

Smaller initial design, but it no longer satisfies the explicit requirement for configured
destinations and distinct native-profile extras. Named portable groups and concrete machine
bindings preserve a small finite executor without tying portable policy to machine identity.

### Derive authored roots from Provider names

Rejected because it recreates the v0.4 hardcoding defect and makes filesystem layout silently decide
Source identity.
