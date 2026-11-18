# Agent Loadout Audit

This ledger records findings from the collaborative whole-repository audit. A finding remains open
until its desired resolution is agreed, implemented, and verified. Recording a finding does not by
itself approve the proposed fix.

The 2026-11-01 model-first target expands these decisions to important types, interfaces and failure
contracts before further runtime code. Desired/locations2, named addition sets and configured native
bindings supersede the earlier fixed-Harness target; implemented schema1 remains as-built evidence.
Accepted design is not runtime resolution: historical checks below keep their original scope, and
configured contexts/layout4 require new implementation and actual-client/filesystem proof.

## Identifiers

`AL` means Agent Loadout. Identifier forms distinguish the kind of record:

- `AL-NNN`: an implementation or design finding
- `AL-DNNN`: an open or accepted domain and product-policy decision
- `AL-CHECK-NNN`: a recorded verification or baseline check

## Audit standard

Review each coherent slice against:

- correctness and failure safety
- interface depth, seam placement, and locality
- simplicity and maintainability
- performance supported by measurement
- configured project style
- tests that defend observable contracts

## Statuses

- `open`: supported by evidence; desired resolution not yet implemented
- `accepted`: desired resolution agreed but not yet implemented
- `resolved`: implementation and focused verification complete
- `rejected`: deliberately retained, with rationale recorded

## Contract evidence

These labels answer separate questions, not steps in another runtime state machine:

- **Modelled:** the owning contract specifies behaviour; this is not implementation evidence.
- **Implemented:** the rewrite contains the relevant runtime operation.
- **Exercised:** the linked check records observed behaviour at its stated scope and environment.

A native primitive or planned-arrangement probe does NOT implement or prove its containing module.
The target acceptance list remains in the [rewrite plan](rewrite-plan.md#required-behavioral-proof).
This index owns evidence status; contract and view indexes link here rather than copying it.

| Contract                              | Runtime       | Exercised evidence                    |
| ------------------------------------- | ------------- | ------------------------------------- |
| [Descriptor ownership][fd-contract]   | Implemented   | [FD tests][fd-tests]; [006][check6]   |
| [Checked Source][source-contract]     | Implemented   | [Source tests][source-tests]          |
| [Git origins][origin-contract]        | Implemented   | [Tests][origin-tests]; [010][check10] |
| [Writer order][writer-order]          | Modelled only | Native only: [006][check6]            |
| [Stage disposition][stage-order]      | Modelled only | No semantic runtime evidence.         |
| [Journal progress][journal-order]     | Modelled only | Native only: [007][check7]            |
| [Receipt cleanup][receipt-order]      | Modelled only | Native only: [008][check8]            |
| [Harness bindings][harness-order]     | Modelled only | Native contexts: [009][check9]        |
| [Preparation wait][prepared-wait]     | Modelled only | No runtime builder evidence.          |
| [Approval ownership][approval-owner]  | Modelled only | No runtime approval evidence.         |
| [Refusal construction][refusal-owner] | Modelled only | No target constructor runtime.        |
| [Preparation outcomes][outcome-owner] | Modelled only | No target lifecycle runtime.          |
| [Contract proof gates][proof-gates]   | Modelled only | Model checks are not runtime proof.   |
| [Install handoff][install-effect]     | Modelled only | No lifecycle runtime evidence.        |

The FD tests cover handover failure, cancellation with secondary close failures, required-close
refusal and descriptor invariance at recursion boundaries. Source tests cover in-read mutation,
read-failure precedence over incomplete UTF-8, and repeated failure without exhausting descriptors.
Native checks state their recipes, negative controls and limits; they do not promote stage,
journal, receipt or configured-binding contracts to Implemented. Historical [004][check4] and
[005][check5] retain their original scope; neither they nor [009][check9] prove every context.

[fd-contract]: ../architecture/model/inspection.c4
[source-contract]: ../architecture/model/inspection.c4
[writer-order]: rewrite-plan.md#private-destination-writing
[stage-order]: rewrite-plan.md#private-stage-ownership
[journal-order]: rewrite-plan.md#journal-progress-and-uncertain-writes
[receipt-order]: rewrite-plan.md#retention
[harness-order]: rewrite-plan.md#harness-bindings
[fd-tests]: ../tests/test_filesystem.py
[source-tests]: ../tests/test_directory_source.py
[origin-contract]: ../architecture/model/configuration.c4
[origin-tests]: ../tests/test_desired.py
[prepared-wait]: rewrite-plan.md#prepared-updates
[approval-owner]: rewrite-plan.md#approval-ownership-and-ordering
[refusal-owner]: ../architecture/model/errors.c4
[outcome-owner]: ../architecture/model/control.c4
[proof-gates]: rewrite-plan.md#contract-verification-gates
[install-effect]: ../architecture/model/lifecycle.c4
[check4]: #al-check-004-final-publication-wrapper-discovery
[check5]: #al-check-005-selector-commit-and-interrupted-omp-initialization
[check6]: #al-check-006-producer-validation-and-descriptor-finalisation
[check7]: #al-check-007-record-visibility-synchronisation-and-lost-acknowledgements
[check8]: #al-check-008-confined-partial-deletion-and-receipt-resumption
[check9]: #al-check-009-installed-configured-context-discovery-and-settings
[check10]: #al-check-010-bracketed-git-origin-identity

## Domain decisions

Each entry records an unresolved question or an accepted decision and its consequences. Its own
status determines which applies; recording a question does not select an answer.

### AL-D001: Publication confirmation

- **Status:** accepted
- **Decision:** Confirmation approves the exact transition from the observed current Loadout to the
  desired Loadout, including every mutation reported by the plan. If current state changes after
  planning, apply must refuse and require a new plan.
- **Consequence:** The confirmed identity must bind both the target and the planned preimage or
  equivalent complete delta.

### AL-D006: Published document representation

- **Status:** accepted
- **Decision:** Catalog and evidence files represent semantic JSON. Formatting is not behavior.
  Human-edited desired files remain untouched; generated live files use one deterministic
  representation.
- **Consequence:** Planning, publication identity, publication, and verification must agree on the
  semantic content. Formatting-only differences must not cause a Publication.

### AL-D002: Fresh initialization

- **Status:** accepted
- **Decision:** Agent Loadout must safely publish the first Loadout when no previous Publication
  exists.
- **Consequence:** Initialization must distinguish a clean absence from partial or unmanaged state,
  publish a complete first Loadout, and record that no predecessor is available for Rollback.
  Existing update, Rollback, and Recovery guarantees continue to apply once initialization
  completes.

### AL-D003: Unexposed Skill retention

- **Status:** accepted
- **Decision:** A reviewed Skill may be `available` without being exposed to any Harness. An
  `archived` Skill is intentionally retired and retained for provenance or recovery. Exposure is
  derived from Loadout membership rather than duplicated as an `active` lifecycle state.
- **Consequence:** The domain model and catalog must distinguish availability from archival without
  storing redundant exposure state.

### AL-D007: Same-name Provider collision storage

- **Status:** accepted
- **Decision:** Sources may contain reviewed alternatives with the same clean Skill name, but each
  Publication materializes only the explicitly selected Provider's files for that name.
- **Consequence:** Alternative provenance remains recorded and the assisted update workflow can
  inspect or select another Source later. Durable archival of alternatives, if ever required, is a
  separate Source-retention concern rather than extra state in the current Publication.

### AL-D004: OMP configuration ownership

- **Status:** accepted
- **Decision:** Agent Loadout owns only the `skills.customDirectories` setting that connects OMP to
  the published Loadout. It does not own the complete OMP configuration file.
- **Consequence:** Planning, drift detection, Rollback, and Recovery must preserve unrelated OMP
  settings and operate only on the owned setting.

### AL-D005: Assisted update preparation

- **Status:** accepted
- **Decision:** All ordinary Skill approvals, including self-authored Directory content, use exact
  retained preparation and explicit Review confirmation. Git requests name a full immutable
  revision. Show complete affected content/mode/provenance, rename and collision material.
  Directory kind proves neither ownership nor trust; there is no `owned_review` shortcut.
  Review never publishes, edits human policy or creates a Plan.
- **Consequence:** Agent Loadout owns a safe preparation workflow but does not automatically choose,
  approve, schedule, or publish upstream changes.

### AL-D008: Update soak policy

- **Status:** accepted
- **Decision:** Third-party revisions must satisfy a configurable minimum wait measured from
  when the exact revision is first observed by Agent Loadout. Git-authored timestamps do not
  satisfy the wait, and soaking never replaces human Review.
- **Consequence:** First-observed state persists across retries. Content and complete pending
  preparation may be inspected/retained immediately, but new Git approval waits for current policy.
  Directory Review has no Git soak; completed exact approvals never re-soak.

### AL-D009: Loadout scope

- **Status:** accepted
- **Decision:** One portable Loadout contains shared Skills and named addition sets. Machine-local
  binding instances select Shared/Additions/Effective Views; group IDs are not profile IDs.
- **Consequence:** Publication plans and applies the Library and the one Loadout together;
  individual Harness selections are parts of that Loadout, not independent Loadouts.

### AL-D010: Archived trust and revocation

- **Status:** accepted
- **Decision:** Archival and trust are independent. An archived Skill remains approved. Sticky
  versioned-tree revocation immediately blocks new publication/restoration, while existing live
  bytes may remain until explicit removal. Current authority is never rolled back with runtime.
- **Consequence:** Publication and Rollback must validate their target Library against current
  Reviews. Revoking exposed content requires an explicit confirmed removal Plan. Normal Recovery is
  exact, but a revoked predecessor requires a separately shown, confirmed, and journaled safe
  Recovery target that excludes revoked Skills and their exposure.
- **Validation note:** This direction is accepted provisionally and must be reassessed against the
  concrete target architecture and implementation complexity before resolution.

### AL-D011: Fresh Review instead of baseline import

- **Status:** accepted; supersedes the former one-shot baseline-import decision
- **Decision:** No automated legacy conversion or imported approvals for this single-user tool.
  A backed-up, quiescent manual changeover uses normal preparation, Review and initialization.
  Old configuration and installed content are references, not new trust authority.
- **Consequence:** Every approval cites retained preparation material. Git observation and soak are
  honest under normal policy; no historical dates, import receipts or changeover exemptions exist.

### AL-D012: Persisted member naming

- **Status:** accepted
- **Decision:** Every member name in new Agent Loadout JSON documents uses `snake_case`. Domain
  identifiers such as Provider and Skill names remain kebab-case.
- **Consequence:** JSON documents, schemas, Python fields, validation paths, and
  documentation use the same spelling. Existing v0.4.0 camelCase documents are migrated
  rather than preserved.

### AL-D013: Review authority

- **Status:** accepted
- **Decision:** Review authority contains immutable exact approval facts and sticky exact-tree
  revocations only. Rejections remain in preparation history. Plans bind only the approvals required
  by their target Library and recheck relevant revocations rather than binding a whole-file
  authority identity.
- **Consequence:** Manual desired selections without matching approval cannot publish, unrelated
  Review activity does not stale Plans, and no event replay, stored sequence, or last-write-wins
  machinery is required.
- **Rejection retry:** Reuse only the same history event, including its timestamp, after exact
  entry verification, synchronisation and recheck. This neither appends a new event nor reads
  unrelated history.

### AL-D014: First-observed update state

- **Status:** accepted
- **Decision:** Agent Loadout records the first successful observation of each exact normalized Git
  origin and commit, preserves it across retries and cache replacement, starts a new soak for a real
  origin change, and enforces current per-Source soak policy before Review approval. A persisted
  nondecreasing clock floor makes backward local-clock movement fail closed.
- **Consequence:** Observation state affects preparation and approval of new third-party content,
  not already approved generations or saved Plans. Missing state after bootstrap restarts
  affected soak periods rather than fabricating age. The design remains provisional until clock,
  retry, and policy boundary tests demonstrate that its implementation stays proportionate.

### AL-D015: Exact saved Plan contract

- **Status:** accepted
- **Decision:** A saved Plan is one deterministic semantic transition containing typed intent, exact
  before-state references and external fingerprints, one intent-specific target, only relevant
  desired/Source/approval requirements, and bound format and lifecycle-semantics versions. Displayed
  changes and low-level operations are derived rather than persisted as parallel authorities.
- **Repeat save:** Application owns one guarded save rule for all intents. Create only at
  checked absence; an exact existing body is verified, synchronised and returned with its
  original timestamp. A conflicting occupant is never replaced. This preserves immutable
  records and deterministic Plan IDs without treating reuse as another write.
- **Consequence:** Apply reconstructs and exactly matches the saved Plan under the lifecycle lock.
  Each execution receives a unique attempt and journal; the journal alone stores the derived
  operation program and write-ahead progress. A Publication identifies the successful attempt, and
  retrying a safely restored Plan creates a new attempt.
  Initial journal visible/unknown persistence preserves its original outcome and frozen restart
  references without inventing a `JournalCheckpoint`. Recover planning and Apply both validate
  exact journal/Plan/ancestors/active leaf and synchronize its complete fixed-address fingerprint
  before constructing the current checkpoint. A checked visible child reserves its parent even
  while child durability is unsettled; `ReobserveAttempt` uses existing `plan recover`.
  AL-D029 specifies complete membership and the distinct progress/completion admissions.

### AL-D016: Immutable Generation contract

- **Status:** accepted
- **Decision:** A Generation contains one canonical descriptor, real Library payloads keyed by clean
  Skill name, and generation-local relative Views. Its ID derives from descriptor semantics and
  versioned Skill tree hashes. It contains no approval IDs or execution history.
- **Consequence:** Integrity verification is complete and offline; current authorization is checked
  separately. Publication descriptors preserve the exact approval IDs that authorized their target.
  Generations are staged and verified privately, installed by no-replace rename, never modified in
  place, and pruned only through an atomic move to managed trash followed by resumable cleanup.
  Generation material is derived from saved intent, never persisted as per-name routes:
  Source for ALL newly staged Desired/Initialize entries, exact retained survivors for reduced
  revoked-removal/safe Recovery, whole retained predecessor for Rollback without staging.
  `PreparedTreeRef` remains Updates/Review-only; `RetainedTreeRef` and prepared generation inputs
  are removed. The real borrowed `RetainedMaterial.copy_tree` uses the shared native walker,
  returns its original descriptor-owned subject and completed processing result, and is closed
  by Application after enclosing build/stage on every exit. `write_stream` owns each child file:
  validated exhaustion, explicit seal, consumer finish, output closure, THEN result. Sources never
  borrows its mutable file writer. Directory/root sealing remains explicit. ONE Generation-owned
  full candidate walk after all writer scopes and descriptor/View assembly verifies ALL copied
  trees and layout; no extra unconditional per-tree Generation walk is added. Source independent
  destination verification remains distinct. Retained leases close after stage, not in execution.
  Stage has a fourth immutable `StateRootBinding` argument for bound naming; only the direct
  candidate is installed/consumed, and same-ID reuse consumes neither child nor outer.

### AL-D017: Publication commit point

- **Status:** accepted
- **Decision:** A successful Publication-family selection creates one immutable wrapper and exact
  Generation link. Atomic `current` is the sole live selection and Publication-history head.
  Restore/settlement/prune outcomes do not manufacture Publications.
- **Consequence:** Distinguish visible selector change, durable commit and journal settlement.
  Visible-after/sync failure never authorizes blind reversal. Unchanged topology is selector-only;
  configured root/profile changes are exact-confirmed quiescent handoffs, not multi-root atomicity.
  Prune moves have their own per-item authority and forward Recovery; cleanup is non-authoritative.
  Committed wrapper integrity does not require historical Plans or journals; active execution and
  Recovery retain strict Plan/compiler/journal/wrapper agreement. Current authorization checks exact
  recorded approval IDs separately. Normal operations use the installation's held lock directly;
  there is no migration-namespace admission or archival handoff protocol.
  Matching terminal outcomes and cleanup receipts share one record replacement before deletion.
  Existing receipts extend to original unused restart staging: moved candidates leave outer only,
  positively original unmoved candidates leave outer plus candidate. Exact original IDs/parents and
  binding, not installed/borrowed/cache bytes, authorise existing receipt Recovery. Already-absent
  receipt roots synchronise exact absence at their original pinned parent without a stage/root fd.

### AL-D018: Architecture-first rewrite

- **Status:** accepted
- **Decision:** Complete the permanent domain, configuration, ownership, persistence, runtime and
  failure/recovery contracts at important type/interface depth in LikeC4 and prose BEFORE further
  runtime implementation. The existing schema1/Directory-inspection subset is honest as-built
  evidence, not a claim that lifecycle or schema2 is implemented.
- **Consequence:** One canonical model, explicit current/planned status, every accepted use case
  covered and independently reviewed. The discarded foundation remains history, not scaffolding;
  `current` remains runnable v0.4. Later code cuts over cleanly without preserving obsolete shapes.

### AL-D019: Portable policy and machine-local Directory roots

- **Status:** accepted
- **Decision:** Desired schema2 owns portable Sources/Library plus shared/named addition sets.
  Locations schema2 owns exact Directory Provider roots and concrete view-link, Claude-home and
  compound OMP-profile bindings. Named groups stay portable independently of local instance IDs.
- **Consequence:** No personal Provider-derived Source paths, arbitrary adapter scripts or generic
  installation-path language. Native OMP shared-plus-extras and settings-only CAS remain mandatory.
  TWO independent elections are required: the HOME-derived Pending anchor chooses one state root
  before candidate authority, and nonce-stage -> final-state NOREPLACE chooses one claim-owned root/
  lock per storage namespace. The native two-HOME/shared-XDG counterexample defeats in-place empty
  bootstrap even without an attacker. The finite Installation pre-lock claim uses shared private
  record mechanics, checked parent creation/sync and winner nonce; Pending is reread before lock
  creation and under flock to reject delayed contenders. Bound pins the staged lock before final
  installation; missing/corrupt Bound data is damage, never fresh authority.
  Tool state/runtime/cache/lock stay standard/versioned. Root/source provenance changes need exact
  Review; topology-only changes need Plan/Publication but not new content approval.
  [ADR0002](adr/0002-separate-portable-policy-and-machine-locations.md) owns the election rationale.
  The probes establish specific native behavior, not lifecycle implementation or power-loss proof.
  Required scenarios are in the [proof list](rewrite-plan.md#required-behavioral-proof);
  no new runtime resolution is claimed here.

### AL-D020: Built-in orphan reclamation

- **Status:** accepted; explicitly selected by the user, not implemented
- **Decision:** Provide `orphans` and exact-confirmed `reclaim-orphans` for recognized uninstalled
  private stages. Canonical bound StageIDs have only generation/preparation/publication/
  initial-runtime/native-parent roles; role-derived parents are never operator cleanup paths.
  Directory flock proves positive liveness exclusion with operational root fds and close-only
  aliases, not NoRef or catalog authority. The allocator rechecks binding before writes and
  refuses a lost mkdir-to-flock race rather than recreating/adopting an unlocked directory.
- **Consequence:** Under an existing Bound FINAL catalog context, Orphans owns complete checked
  journal/saved-Plan/ancestor/compiler claims and independent root leases behind inspect/reclaim.
  It shares canonical read-only AttemptLineage derivation with Inspector, not another interpreter.
  Application delegates whole operations without claim loading, lease joins or request ordering.
  A private scope associates immutable entries with leases and keeps ALL resources through
  confirmation, complete selection/binding preflight, disposal and parent sync. Both request IDs
  must match the SAME fresh snapshot before FIRST chmod/delete; every selected ID is Reclaimable.
  Referenced outer OR candidate protects the outer; Referenced and ReceiptOwned use existing
  Recovery, and Busy requires positive conflict. Indeterminate scans have no confirmable ID.
  No current/Review/native/config/Source/clock/retention health gate or implicit bootstrap is added.
  The one `_dispose_tree` primitive serves ordinary caller, durable receipt and orphan owners;
  results preserve Refused/no-deletion, exact Reclaimed references or CleanupIncomplete's completed
  prefix and actual partial/absent root. Internal pre-effect errors become RefusedIndeterminate
  with exact authored tuple/both IDs/current snapshot or None; delegated reclaim has no raw Error.
  ANY incomplete disposal, even the first root, is CleanupIncomplete. Stop without implicit retry.
  Private scope-close errors attach the SAME FinalizationFailure around the unchanged known
  primary; outer guard completion appends/flattens later errors, never inventing no effects or
  completed success.
- **Exclusions:** Installed/borrowed/unknown roots, record siblings, shared bootstrap NonceStage and
  Git-object/cache stages; no force/all/path/age/expiry/PID selector, daemon/startup sweep,
  seventh Planner intent, orphan ledger or new resume command.
- **Uncertainty:** Gone DURING a scan refuses instability. A later complete stable inventory,
  including empty, is normal current observation. Root-removed/parent-sync-failed remains an
  unsuccessful historical uncertainty; later absence does not claim synchronized removal.
  Old missing/substituted selection refuses; reappearance requires full new proof/confirmation.
  Orphans have no persisted exact-parent absent-sync authority; terminal receipts already do.
- **Owners:** [Built-in contract](rewrite-plan.md#built-in-orphan-reclamation), required behavioral
  proof in the same plan, and `program_orphan_reclamation` / `orphan_reclamation` model views.

### AL-D021: Inert acquisition and effect-preserving finalization values

- **Status:** accepted; model/prose contract only, not implemented or behaviorally verified
- **Decision:** LifecycleLock.acquire and bootstrap_state always construct inert contexts.
  All operational checks/effects/refusals happen on entry as guard, LoadoutError or an already
  finalized FinalizationFailure[LoadoutError]; no eager outer operational error arm remains.
  Failure cleanup finishes before yielding the refusal. Source factories/parsers retain their
  existing immediate-error contracts.
- **Consequence:** Application borrows the SAME guard; only its acquisition context closes it.
  Pending report/error/effects survive exit, then LockGuard.completion exposes ordered teardown
  errors. AL-D023 assigns Application's repeated mechanics to one private helper, not a new
  acquisition owner. Pure FinalizationFailure.attach preserves the original primary and flattens
  failures in actual attempt order. It adds no record, permission or domain-report fields;
  operational LoadoutError is never raised. Every owned close is attempted once, without Linux
  fd-close retry. Arbitrary body exceptions/cancellation propagate unchanged after teardown.
  OwnedStage.close returns an ordered tuple of all root/parent fd-close errors, empty on success;
  both owned descriptors are attempted once even if the first close fails. Single-fd
  CheckedDirectory.close remains None-or-LoadoutError. Semantic owners attach stage vectors once to
  the known primary, never to preparation cleanup_failures as duplicate descriptor diagnostics.
  No new stage node, completion method or FinalizationFailure[None] is introduced.
- **Effects:** Intermediate failure stops later work. Existing durable RevisionObservationState or
  StateRootBinding may appear only as a finalization-error primary, not ordinary terminal success.
  Entry errors preserve established bootstrap effects. Late failure never erases known writes,
  Source completion gates, native effect uncertainty or preparation-specific failure fields.
  CLI emits one typed finalization_failure error with original result/error and ordered failures;
  every such value exits 1. Schema and ordinary unbound reads invent no resource scope.
- **Owners:** [Error policy](rewrite-plan.md#error-and-refusal-model),
  [canonical phase contract](rewrite-plan.md#private-application-catalog-phases) and existing
  control/refusal/mutation/orphan views. Isolated runtime, failure-injection and effect-preservation
  proof remain required; no new check result is recorded here.
- **Refinement:** AL-D026 extends additional FF failures to required installed verification after
  positive installation and settles Preparation diagnostic roles; this does not change inert
  acquisition, conditional attachment, physical close ownership or exception preservation.

### AL-D022: Focused placement, execution, installation and orphan ownership

- **Status:** accepted; planned clean cutover, runtime schema-1 baseline unchanged
- **Decision:** paths.py retains InvocationEnvironment/ResolvedPaths/resolve_paths; process.py owns
  the four scoped execution contracts; installation.py owns the nine binding/bootstrap contracts
  plus LifecycleLock. Filesystem retains physical LockGuard/checked I/O and receives private
  read-only admission evidence, never interpreting binding records or StartupRoute.
- **Consequence:** orphans.py owns exactly inspect, reclaim, OrphanSnapshot and ReclaimResult as
  its public modeled surface. Complete catalog/lineage/lease/confirmation/disposal complexity stays
  behind those operations; Inspector's orphan context and Applier's orphan operation are removed
  without aliases. Canonical journal read/validation/AttemptLineage and filesystem disposal
  mechanics remain shared with their existing meanings. No manager, ledger, context bag, plugin
  or compatibility path is introduced.
- **Owners:** [Application structure](rewrite-plan.md#application-structure),
  [orphan contract](rewrite-plan.md#built-in-orphan-reclamation),
  [ADR0002](adr/0002-separate-portable-policy-and-machine-locations.md) and existing module,
  bootstrap/process/orphan views. Model navigation is not implementation or filesystem proof.

### AL-D023: Private Application catalog-phase mechanics

- **Status:** accepted; architecture/prose only, schema-1 runtime baseline unchanged
- **Decision:** Application explicitly selects each existing inert catalog/bootstrap context.
  One private `_catalog_phase` runs a named whole-phase callback, exits the context and attaches
  guard completion failures. Installation remains the acquisition owner; Sources and semantic
  owners retain completion, projection, disposition and deletion.
- **Rationale:** Centralise repeated mechanics without adding a resource framework, effect
  registry, route, result cell or always-wrapped outcome. Public return types, ordinary
  FinalizationFailure algebra and the CLI's closed primary union stay unchanged. Concrete-owner
  projection retains known effects, including Prepare install evidence until required Source
  completion and complete public report assembly.
- **Trade-off:** Open retained input through the existing fully rechecking unguarded operation
  only after successful initial scope finalisation and projection. Concurrent pruning may change
  refusal precedence; missing/drifting/pruned bytes fail closed. There is no retention reservation,
  fallback or weaker final baseline/Plan freshness check. Earlier guarded opening did not protect
  later unlocked copying.
- **Owners:** [Canonical contract](rewrite-plan.md#private-application-catalog-phases),
  [ADR0002](adr/0002-separate-portable-policy-and-machine-locations.md) and the existing control/
  lifecycle views. The [required proof](rewrite-plan.md#required-behavioral-proof) covers early
  callback returns, exceptions/cancellation, first observation/bootstrap, private Inputs projection,
  Prepare late Source completion, unchanged Source gates and no retained opening after failed
  initial closure. No implementation or new verification result is claimed.
- **Refinement:** AL-D026 replaces the install callback's caller-side lease extraction with
  Updates-owned resource-free InstalledPreparation and full producer-side verification closure.
  The helper remains mechanical; Application alone constructs the complete public report.

### AL-D024: Ownership-before-close and minimal planned progress state

- **Status:** accepted; descriptor fix and public regression implemented, writer/lifecycle planned
- **Decision:** Checked descriptor handover transfers ownership to the newly opened descriptor
  BEFORE attempting a fallible old close, with no old-fd retry or lost new descriptor.
- **Runtime evidence:** `open_directory_root` now stores the new pin before closing the old one.
  `test_root_handover_preserves_close_failure_and_closes_new_pin` injects failure after a real OS
  close, checks original error identity and confirms all opened descriptors close. The focused test
  failed before the fix and passed after it; full integration verification remains separate.
- **Planned state:** Frontier is `Ready(n) | InFlight(n)`, storing only the completed count and
  deriving the in-flight operation as `Program[n]`. Historical `FailureObservation.operation_index`
  remains independent failure evidence. Per-receipt CleanupProgress is `Pending | Completed`;
  Pending means completion UNPROVED, including partial chmod/deletion, absent roots and unconfirmed
  parent/progress-record durability. There is no persisted Running state or no-effect implication.
- **Planned writer:** The SAME `filesystem.write_stream(parent, raw, mode, chunks, consumer)` owns
  exclusive child-file creation, write-all before update, explicit file seal, finish and ALL output
  closure before returning a result. Sources never creates/borrows `PrivateFileDestination` or
  calls file `seal()` across the interface. Required producer-scope closure remains at its semantic
  owner; directory/root seal and terminal SourceSession success remain separate gates.
- **Validation boundary:** Native successful producer exhaustion includes EOF AND canonical
  source-stability validation before seal/finish. Current `_read_chunks` plus later checked-context
  exit cannot supply that order unchanged. Git exhausts only after full length/trailer/OID proof,
  not process stdout EOF. A required output-close failure prevents an accepted result.
- **Unchanged:** One canonical walker/hash/writer/remover/protocol; exact write-ahead and native
  confirmation rules; folded frontiers; third-state/unavailable uncertainty; terminal-plus-receipts
  in ONE durable replacement; receipt-bound child-authority Recovery; all partial-effect claims and
  unrelated-work availability. Expected failures stay values at semantic owners; arbitrary
  exceptions/cancellation stay original. No permission, control state, alias or generic framework.
- **Owners:** [Writer contract](rewrite-plan.md#private-destination-writing), journal/receipt
  invariants and [required proof](rewrite-plan.md#required-behavioral-proof) in the rewrite plan;
  existing Source, stage, attempt and cleanup views. Current-format wire choices precede
  implementation; no record-format/lifecycle-version change or writer/lifecycle verification claim.

### AL-D025: Explicit prepared policy and Reviews-owned approval

- **Status:** accepted; Git origin parser fix implemented, preparation/approval changes modelled.
- **Origin identity:** Bracketed authorities must pass supported IPv6 validation or refuse, never
  become DNS names. Existing DNS/IPv6 canonicalisation and valid document IDs remain unchanged.
  [AL-CHECK-010](#al-check-010-bracketed-git-origin-identity) owns exercised runtime evidence.
- **Preparation input:** Initial guarded checked Git policy supplies
  `GitPreparation.minimum_soak`. Builder retains it once as
  `GitObservation.prepared_minimum_soak`, canonically encoded by one strict whole-second
  `prepared_minimum_soak_seconds` field. No policy lookup, capture/observation identity change,
  clock sample or Directory dummy field. Historical wait remains identity-bearing preparation
  evidence; wait-only later policy drift neither refreshes it nor stales capture/install.
  Retained verification checks shape/range without current configuration or eligibility.
- **Approval owner:** Application resolves exact retained item keys, checked-loads current policy
  and validates the complete configuration proposal before `reviews.approve`. It forwards existing
  desired/machine values and the UNSAMPLED clock callable, never private loading records or a
  caller-produced missing-subject classification.
- **Conditional gates:** Reviews reads authority, independently checks confirmation/membership
  and revocation for every subject, then derives reuse/missing facts. Exact reuse confirms
  durability of the same checked authority entry; no Source comparison, observations, eligibility,
  clock sample or replacement. Missing Directory uses pure current kind/root eligibility and
  explanatory UTC only. Missing Git loads strict observations, samples UTC once and invokes pure
  Updates eligibility against CURRENT policy. Updates owns
  that Review-specific comparison; no current selected-entry resolver, reconstructed CaptureSpec,
  hidden Source I/O, session, pending sum or new capability is introduced.
- **Ordering:** Public confirmation/material/keys precede configuration/proposal, then Reviews
  authority and eligibility. This deliberately replaces authority preflight before proposal in
  the old planned views. Proposal refusal invokes no approval, observation, clock or write.
  After eligibility, write-time authority/batch preparation precedes Git-only floor durability
  and ONE all-or-none approval append. Existing IDs/times and sticky revocation remain exact;
  same-name alternatives never select a policy winner. Floor may survive later authority failure.
- **Unchanged:** Public reports, authority formats/IDs, saved requirements, Reject, current/saved
  authorisation and finalisation ownership. NEW facts use current wait, never historical prepared
  wait; completed approvals and saved Plans never re-soak. No runtime Git/Review scaffolding,
  schema/lifecycle version, compatibility alias or generic framework.
- **Owners:** [Prepared evidence](rewrite-plan.md#prepared-updates),
  [approval ordering](rewrite-plan.md#approval-ownership-and-ordering), existing Updates/Reviews
  model contracts and linked preparation/update views. `review_approval` is the focused owner
  trace: every append is inside explicit eligibility/batch/floor success branches; refusals
  cannot rejoin a write. Caller views link to it. An intermediate common-tail projection was
  corrected after independent Spec review found that its refusal labels were not terminal
  constructs. Runtime eligibility/batch/restart proof remains required; model validation is not
  implementation evidence.

### AL-D026: Semantic refusal construction and effect-preserving Preparation outcomes

- **Status:** accepted; user explicitly selected model-first, no runtime cutover or commit
- **Construction:** Retain one sealed five-field error projection, not five independent public
  constructor arguments. Pure semantic-family methods derive correlated codes/details/hints while
  semantic owners supply real checked facts, classification and messages. Keep narrow finite
  PlainCode/record/binding relations, original contextual causes and genuine checkpoints; no
  registry, second reason tree, global message policy, reverse implementation imports or raw
  decoder bypass. Existing mechanical variants expose fixed non-stored data discriminators.
- **Material gap:** A positive new durable installation followed by failed installed-read entry
  had no declared handoff preserving its known effect. Updates now returns immutable
  InstalledPreparation facts and owns ALL verification-read lifetime. Required later verification
  failure and actual closes use FF around those facts. Same-ID reuse still needs independent full
  verification; AlreadyExists is not success. This revises descriptor-only FF wording for this
  specific post-classification finalisation operation, not every semantic failure.
- **Report owner:** Application.prepare has one exhaustive construction table after mandatory
  Source completion and permitted disposal. NotCreated accepts Source failure OR disposal failure;
  neither means retain the SAME error/FF. session_failure is Source-only; cleanup_failures is
  disposal-only; history is Inspected.rejections; required verification/closes use conditional FF.
  Preserve event identity without equality deduplication or a global event log.
  Independent Spec review found durable first-observation FF plus later S/C lacked a projection.
  Narrowly widen NotCreated.primary to original error OR SAME RevisionObservationState. State arm
  is valid ONLY inside its originating nonempty FF and only with S/C; otherwise retain direct
  FF[state]. Keep original stopping tuple, append later closes, never drop the state/promote D[0].
  Initial bootstrap fails before stages/Source, so adds no speculative binding arm. No new report
  variant, ambient effect log, record format, runtime code or generic result mapping is introduced.
- **Read boundaries:** Failed preparation acquisition is fully finalised Error/FF[Error] without
  live capability. Inspection projects history tuple/error into Inspected BEFORE attaching history,
  preparation and catalogue close failures. Private installed facts/history tuples stay out of CLI.
- **Additional contradiction:** Initial NotPerformed error return was incorrectly coupled to
  restored CallerOwned, despite the disposition-driven view allowing protected refusal. Separate
  return classification from deletion permission: failed original-binding checks keep Protected.
  InitialJournalRefusal retains original NotPerformed, frozen restart references and first actual
  mismatch/unavailable-read evidence; it invents no uncertainty, journal, checkpoint or Recovery.
  All exact bindings alone restore CallerOwned. Fresh orphan assessment remains unchanged.
- **Verification limit:** C4 metadata is not machine-checked Python declarations. Real future
  modules need strict input/result narrowing and negative constructor/effect/finalisation proofs.
  No mirror stubs, new checker, fake implementation or old passing runtime suite substitutes for
  that evidence. These contracts remain Modelled only until implemented and exercised.
- **Owners:** [Semantic constructors][refusal-owner], [Preparation projection][outcome-owner],
  [phase contract](rewrite-plan.md#private-application-catalog-phases) and
  [proof gates][proof-gates]; existing control/preparation/update/lifecycle views.

### AL-D027: Complete installation evidence and canonical contract declarations

- **Status:** accepted; model-only cutover, runtime and deployed state unchanged
- **Installation evidence:** Generation installation must preserve a known durable move when
  required final verification later refuses. Only independently verified installed/reused
  integrity permits wrapper installation. The Generations owner classifies the complete handoff;
  Applier retains actual outcome, references and failure through its existing interruption
  machinery. No false uncertainty, verified success, checkpoint or disposal permission.
- **Redundant state:** RecordProblem no longer stores an address identical to its containing
  error's path. No inspected consumer needed detached details; nested causes already retain their
  own complete errors. Remove the field and equality obligation, not merely its constructor
  argument. Physical resource locations/fingerprints are distinct evidence and remain intact.
- **Canonical declarations:** Owning C4 types define exact shapes/admissibility; operations define
  ordering and handoff obligations. Remove copied public report declarations from the private
  Updates installer. Views retain actual branches and owner links; the rewrite plan retains
  cross-module rationale and behavioural proof, not another constructor matrix. Audit entries
  record decisions, not a second schema. No generator, alias, registry or framework is introduced.
- **Nearby handoff gaps:** Preserve original mechanical NotPerformed evidence rather than
  narrowing it to a bare error. Verifiers expose failure-only finalisation arms so callers retain
  every additional close failure and stop before dependent work. Filesystem alone owns mutation
  parent synchronisation; Generations no longer repeats it.
- **Completed success:** Construct Generation installation/reuse success only after ALL
  installer-owned closure. Late completion failure preserves the actual durable/no-rename fact
  through existing failed alternatives. This removes an intermediate success state instead of
  adding a fingerprint to Reused solely to repair a premature handoff.
  AL-D029 supersedes the late Generation installer reuse branch.
- **Pre-invocation evidence:** A Generation precondition refusal can leave resource state
  unreadable without invoking the effect facade. The existing operation-failure outcome union
  gains one fieldless Applier-owned OperationNotInvoked alternative, restricted to compiled
  InstallGeneration. Atomic NotPerformed still requires a real observed fingerprint. The planned
  accepted wire alternatives expand; format headers, RecordKind and public result families do not.
  Historical evidence grants no preimage, progress, Recovery or disposal authority.
- **Caller gaps:** Topology handoff cannot treat staging as durable installed Generation evidence.
  Whole-generation reuse verification belongs under the final guard before Inputs/attempt, not
  after creating a journal that has no Generation-install operation for that branch.
- **Explicit placement:** Retention inventory now receives the same captured paths as its supplied
  observation and guard, forwarding them to canonical Generation verification. Binding/observed
  locators are not a substitute for the missing input; no hidden resolver/private-verifier export.
  Receipt-only cleanup retains its independent, retention-free route.
- **Flow verification:** Independent review found failure captions without terminal control flow.
  Consumer views now nest dependent work inside actual admitted/bare-success branches; failures
  join only required teardown and truthful projection. Empty retained selections expose no fake
  lease, and Initialize selector absence does not invoke nonexistent-wrapper verification.
- **Preserved:** Semantic errors remain values; original exceptions/cancellation survive required
  teardown. Source/disposal/history/finalisation roles, pending observation evidence, real journal
  checkpoints, shared staging disposition and independent integrity/freshness checks remain.
- **Owners:** GenerationInstallResult/install and their executing Applier consumer in the
  [lifecycle model](../architecture/model/lifecycle.c4); the
  [error owner](../architecture/model/errors.c4) and
  [Application report owner](../architecture/model/control.c4); existing lifecycle/control views
  and [proof gates][proof-gates]. Runtime effect and codec proof remain pending.

### AL-D028: Derived collaborations, precise payload identities and focused protocol projections

- **Status:** accepted; representation cutover only, runtime and persisted formats unchanged
- **Evidence:** Detailed collaborations were excluded from coarse projections while separate
  module summaries omitted real dependencies. Refusal family groupings stood in for several
  actual sum alternatives. Shared drill-downs expanded complete caller workflows and repeated
  owner algorithms; verifier changes repeatedly exposed separately maintained consumer gates.
- **Coarse ownership:** Derive collaborations from their meaningful detailed relationships with
  native owner folding. Remove only redundant summary copies; retain genuinely module-only
  architecture/storage/discovery facts. Structural membership is not collaboration, and logical
  or type-only references do not automatically describe runtime imports. No generator/checker.
- **Payload precision:** Give the already-designed significant refusal alternatives their own
  model types and attach their actual references there. Constructor/code/detail/hint correlation
  retains its existing single owner. Visual families remain view grouping, not synthetic variants.
  This introduces no runtime class, wire field, alternate failure channel or compatibility alias.
- **Protocol locality:** Keep each complete protocol at one owner trace. Consumers preserve their
  caller-local evidence/order/result gates and known-effect teardown, with links to that owner.
  Topology handoff is a common protocol; it does not re-run PublishDesired planning or a complete
  later Recovery command for every caller. Ordinary admission is distinct from explicit bootstrap.
  Recovery owners explicitly reject a requested ancestor in favour of its checked active-child
  hint before any journal synchronisation. Reuse pure canonical lineage, repeat admission under
  every fresh guard and retain receipt-only independence; never silently retarget or sync a parent.
  Completed-lineage planning NoOp is outside active-leaf admission but still requires exact
  terminal-owner record synchronisation/recheck; visible terminal/Completed data is not durability.
  Confirmed saved Plans retain terminal/progress-drift refusal rather than a NoOp exception.
- **Trade-offs:** Derived collaborations and precise types may expose more graph relationships;
  purposeful view selection/grouping controls presentation rather than hiding model facts.
  Focused links require navigation, so caller ordering and success/refusal admission stay visible.
  Keep every accepted scenario and distinct effect/lifetime/Recovery restriction at its owner;
  do not substitute less detail, a new runtime framework or a second specification language.
- **Owners:** Existing model/view sources and the
  [coverage index](rewrite-plan.md#complete-program-contract-coverage). Model validation proves
  representation consistency, not Python contracts, resource behaviour or OS durability.

### AL-D029: Evidence and ownership at Recovery, installation and Source seams

- **Status:** accepted model refinement; no implementation or format-header change.
- **Recovery:** A backwards-only child link makes single-record lookup insufficient to prove an
  active leaf. Inspector owns checked journal membership. Validate the requested component's
  exact Plan/compiler associations; do not load unrelated saved Plans just for targeted work.
  Orphans reuses that membership and keeps its own complete Plan catalogue and lease scope.
  This costs a guarded scan of final journal slots, not another persisted index or a broader
  lock-entry health gate.
- **Refusal:** Refine AL-D026's constructor relation for AL-D028's pre-sync child guidance.
  The checked reservation alone can construct the live error; it does not add a persisted
  error alternative or accept a caller-supplied hint/checkpoint. Canonical classification keeps
  progress, receipt grant and completion owners separate; see `recovery_admission`.
- **Generation:** Supersede AL-D027's late installer reuse. Only the precompiled verified branch
  may reuse; an occupied compiled absent slot is an observed rename refusal. Keep the exact
  effect, complete verifier and closure gates, and independent Preparation reuse.
- **Relocation:** Keep AL-D025's eligibility and authority owner. A first new Directory approval
  follows the authored root; a root-only proposal is already applied. Exact approval reuse can
  still offer an unapplied root without inventing a candidate-root workflow.
- **Topology and Source:** Join role-labelled topology sides once per checked physical address,
  without flattening distinct side policies. Project exact selected expectations in Sources
  before Application acquires sessions. Neither seam adds a new stored authority or lets callers
  bypass fresh guarded checks, scoped Source completion or the current-last commit rule.
  The managed Plan before value binds the original recorded topology and exact union to its
  verified Publication reference. This fills missing planned compiler input without a second
  ledger, new format header or historical wrapper dependency for scoped Recovery.
- **Proof:** The [required scenarios][proof-gates] describe the runtime acceptance still needed.
  LikeC4 checks the model's structure and layouts, not crash durability or behaviour.

### AL-D030: Visible settlement, durable admission and catalogue cost

- **Status:** accepted model refinement; no runtime or storage-layout cutover.
- **Evidence:** A terminal rename followed by failed parent sync can read back identically to a
  successful write. Complete checked lineage cannot distinguish them.
- **Decision:** Keep read-only reporting visibly scoped. A dependent phase proves exact terminal
  authority under its own guard with the checked journal-parent barrier and recheck. This uses
  the file-before-rename writer invariant, not a second authority or a historical checkpoint.
  Keep exact Recovery, cleanup-only and retained-verification routes independent.
- **Catalogue:** Reuse unchanged compiler proofs only within a guard, after fresh membership if
  anything wrote journals, and recheck current scope-wide claims. Accept the ongoing full-read
  and damage costs for now. Measure realistic histories before deployment. If the cost or fault
  isolation is unacceptable, reconsider whole-component retirement, not an index or age cutoff.
  See [catalogue cost](rewrite-plan.md#journal-catalogue-cost-and-retention).

### AL-D031: Complete Plan coverage and checked file-read finalisation

- **Status:** accepted model refinement; runtime and persisted formats unchanged.
- **Coverage:** The live checked saved-Plan catalogue proves membership as well as record validity.
  Retention and Orphans reuse its reader, not each other's policies. Targeted Plan reads stay
  narrow, and terminal-only and receipt-only Recovery do not acquire a retention scan.
- **Closure:** `read_regular` preserves an actual later file close failure around the original
  refusal. No failure exposes usable bytes or an absence token. Consumers keep existing report
  and effect ownership, then attach their own later failures in actual order.
  `BootstrapRefusal` keeps one latest durable milestone (Pending creation, Bound replacement
  or exact stage promotion) with the actual later cause. Fresh and resumed promotion use one
  verification contract; only a successful durable effect advances the milestone. The live
  payload is not a persisted field, effect log or top-level public result.

## Findings

### AL-001: Recovery does not validate persisted transaction identity

- **Status:** open
- **Area:** correctness and integrity
- **Location:** `src/agent_loadout/manager.py`, `LoadoutManager.recover`
- **Observation:** Recovery compares the requested transaction name with
  `PublicationTransaction.name`, which is derived from the path already selected using that request.
  It does not compare the request with `TransactionManifest.transaction`.
- **Evidence:** Changing the persisted manifest transaction name did not prevent recovery in an
  isolated experiment.
- **Risk:** A renamed or internally inconsistent transaction record is accepted despite the stated
  transaction identity check. Snapshot and backup validation still constrain what can be restored.
- **Proposed resolution:** Compare `transaction.manifest.transaction` with the requested name
  immediately after loading the transaction.

### AL-002: Plan can omit document-byte mutations performed by apply

- **Status:** open
- **Area:** correctness and operator interface
- **Location:** `src/agent_loadout/planner.py`, `build_plan`
- **Observation:** Planning compares parsed JSON values, while publication and verification use the
  original document bytes.
- **Evidence:** A formatting-only difference between live and desired catalog files produced no
  document change in the plan, but apply replaced the live bytes.
- **Risk:** The confirmation plan can omit a mutation that apply performs.
- **Proposed resolution:** Publish and verify deterministic JSON generated from the parsed desired
  documents. Plans must report semantic document changes and ignore formatting-only differences.

### AL-003: Public apply interface exposes a test-only failure hook

- **Status:** open
- **Area:** interface design and maintainability
- **Location:** `src/agent_loadout/manager.py`, `LoadoutManager.apply`
- **Observation:** The public `apply` method accepts `fail_phase`, exposing internal publication
  phases solely for tests. Tests are its only callers.
- **Risk:** The main interface includes implementation detail and permits production callers to
  request deliberate publication failure.
- **Proposed resolution:** Remove `fail_phase` from the public interface and inject test failures at
  the existing atomic-publication seam.

### AL-004: Rollback duplicates the output-layout version

- **Status:** open
- **Area:** maintainability and version migration safety
- **Location:** `src/agent_loadout/manager.py`, `LoadoutManager._rollback`
- **Observation:** Rollback checks the literal layout version `2` instead of using
  `model.LAYOUT_VERSION`.
- **Risk:** A future layout-version change can update publication identity and runtime verification
  while leaving rollback on the previous version.
- **Proposed resolution:** Use the authoritative `LAYOUT_VERSION` constant.

### AL-005: String enums violate the configured Python modernization rules

- **Status:** open
- **Area:** configured style
- **Locations:** `src/agent_loadout/model.py`, `src/agent_loadout/staging.py`, and
  `src/agent_loadout/transactions.py`
- **Observation:** Six `str, Enum` declarations trigger Ruff `UP042` under the project's Python 3.12
  configuration: `SkillState`, `ProviderKind`, `ReviewStatus`, `PublicationSurface`,
  `TransactionState`, and `RestoreOperation`.
- **Evidence:** `uvx ruff check .` reports six violations.
- **Proposed resolution:** Use `enum.StrEnum` for all six declarations.

### AL-006: Fresh initialization is unsupported

- **Status:** open
- **Area:** correctness and workflow completeness
- **Locations:** `src/agent_loadout/planner.py`, `build_plan`;
  `src/agent_loadout/manager.py`, `LoadoutManager._apply_locked`; and
  `src/agent_loadout/runtime.py`, `LoadoutRuntime.snapshot`
- **Observation:** Planning unconditionally reads live catalog and evidence documents plus existing
  runtime roots. Apply unconditionally snapshots the current Claude root, bundle, shared, adapter,
  catalog, and OMP configuration state before creating a transaction.
- **Risk:** A clean machine cannot create its first Loadout through the supported CLI. Manual
  construction of generated state would bypass the tool's ownership and safety model.
- **Proposed resolution:** Model clean absence as an explicit initialization preimage. Refuse
  partial or unmanaged state, stage and verify the complete first Loadout, and create a
  completed transaction with no Rollback predecessor.

### AL-007: Recovery treats the complete OMP configuration as owned state

- **Status:** open
- **Area:** correctness and external configuration ownership
- **Locations:** `src/agent_loadout/runtime.py`, `LiveSnapshot` and `OmpConfig`;
  `src/agent_loadout/transactions.py`, `backup_live_state` and `restore_preimage`
- **Observation:** Transactions hash and back up the complete OMP configuration file, and
  restoration atomically replaces that file, although Agent Loadout owns only
  `skills.customDirectories`.
- **Risk:** Unrelated OMP configuration changes can block lifecycle operations, and complete-file
  restoration can overwrite configuration outside Agent Loadout's ownership.
- **Proposed resolution:** Snapshot, compare, back up, and restore only the owned
  `skills.customDirectories` setting while preserving every unrelated OMP setting.

### AL-008: Assisted third-party update preparation is unsupported

- **Status:** open
- **Area:** workflow completeness and review safety
- **Locations:** `src/agent_loadout/cli.py`, `src/agent_loadout/sources.py`, and
  `docs/update-security.md`
- **Observation:** The CLI requires already-prepared pinned Git objects, catalog hashes, and Review
  evidence. It cannot safely fetch an explicitly requested revision, show a complete file-and-mode
  diff, identify every affected Skill, or record a content-bound human Review.
- **Risk:** The most security-sensitive preparation steps remain manual and have no complete,
  reproducible supported workflow.
- **Proposed resolution:** Add assisted preparation that produces exact review material and records
  explicit Review separately from planning and Publication. Do not add automatic revision selection,
  approval, scheduling, or publication.

### AL-009: First-observed update soaking is unsupported

- **Status:** open
- **Area:** supply-chain safety and workflow completeness
- **Locations:** `src/agent_loadout/cli.py`, `src/agent_loadout/paths.py`, and
  `docs/update-security.md`
- **Observation:** The CLI stores no trusted first-observed time and enforces no wait before a newly
  fetched third-party revision can be reviewed or published. The security documentation describes a
  soak step but states that the CLI does not enforce it.
- **Risk:** A newly published compromised revision can proceed immediately, while documentation may
  imply that minimum-age protection belongs to the expected workflow.
- **Proposed resolution:** Persist first-observed times for exact third-party revisions and prevent
  Review completion until the configured interval has elapsed. Do not trust Git-authored timestamps
  or treat soaking as a substitute for Review.

### AL-010: Bundle terminology is ambiguous

- **Status:** accepted
- **Area:** architecture language and maintainability
- **Locations:** `README.md`, `docs/architecture.md`, `docs/agents-layout.md`, and
  `src/agent_loadout`
- **Observation:** `bundle` refers variously to the complete generated root, one Provider's
  collection, an individual copied Skill, and a publication target.
- **Risk:** One term for several scopes obscures ownership and the Source-to-Publication data flow.
- **Decision:** Retire `Bundle` as a domain or umbrella architecture term. Use `Library` for the
  trusted reviewed collection and concrete implementation terms such as store, Provider directory,
  and published Skill for distinct physical objects. Determine physical path and symbol names during
  ideal-architecture design.

### AL-011: Catalog conflates Library and Loadout

- **Status:** open
- **Area:** domain model and interface design
- **Locations:** `src/agent_loadout/model.py`, `Catalog` and `Activation`; catalog schema,
  CLI output, `README.md`, and architecture documentation
- **Observation:** `Catalog` combines reviewed Skill inventory with Harness selections, while
  `catalog` also names a desired document and generated discovery roots.
- **Risk:** Library membership, Loadout selection, persisted representation, and runtime discovery
  appear to be one concept, obscuring their different invariants and lifecycles.
- **Proposed resolution:** Model Library and Loadout explicitly, and use document or discovery-root
  terminology only for their concrete representations.

### AL-012: Provider conflates supplier identity with Source configuration

- **Status:** accepted
- **Area:** domain model and locality
- **Locations:** `src/agent_loadout/model.py`, `OwnedProvider` and `GitProvider`; and
  `src/agent_loadout/sources.py`, `SkillSources`
- **Observation:** `Provider` is the supplying party in the glossary, but `GitProvider` owns
  repository, revision, and checkout fields, while every owned Provider maps to one
  hard-coded Source root.
- **Risk:** Attribution, retrieval mechanism, revision selection, and cache placement cannot vary
  independently or be reasoned about using their domain meanings.
- **Decision:** Target desired schema 2 keeps exactly one Source per Provider and keys `sources`
  directly by Provider ID, with no separate Provider object, Source ID, or duplicated Provider
  field. Library selections name Provider; Reviews and generations retain complete resolved
  provenance. Multiple scoped Sources remain a documented future schema migration if a concrete
  need appears.

### AL-013: Review status combines unrelated concerns

- **Status:** open
- **Area:** domain model and trust semantics
- **Locations:** `src/agent_loadout/model.py`, `ReviewStatus` and `SkillReview`; and
  the evidence schema
- **Observation:** `owned-reviewed`, `upstream-exact`, and `archived-incompatible` mix human Review,
  provenance equality, ownership, compatibility, and retirement into one enum.
- **Risk:** Matching an upstream hash can be mistaken for human approval, while archival or
  incompatibility can be mistaken for a trust decision.
- **Proposed resolution:** Represent Review as the content-bound human decision and keep Source
  equality, compatibility, and archival as separate facts.

### AL-014: Candidate has conflicting meanings

- **Status:** open
- **Area:** domain language and update workflow
- **Locations:** `README.md`, `docs/update-security.md`, `src/agent_loadout/model.py`,
  `CandidateEvidence`, and the evidence schema
- **Observation:** `candidate` means an unreviewed fetched revision in security prose but a manually
  recorded same-name Provider/hash alternative in persisted evidence.
- **Risk:** The term implies a preparation lifecycle the code does not implement and does not reveal
  whether alternative contents were reviewed.
- **Proposed resolution:** Use proposed revision or unreviewed contents during preparation and name
  persisted same-name records as alternatives or collisions.

### AL-015: Activation and Adapter obscure Loadout selection

- **Status:** open
- **Area:** domain language and interface design
- **Locations:** catalog schema; `src/agent_loadout/model.py`, `Activation`; and
  `src/agent_loadout/runtime.py`, `adapter_members`
- **Observation:** `Activation` duplicates exposure through `SkillState.ACTIVE`, while `Adapter`
  describes both Harness-specific selection keys and generated link directories.
- **Risk:** Selection, discoverability, lifecycle state, and filesystem integration appear to be one
  mechanism.
- **Proposed resolution:** Use Loadout for selection, derive exposure from membership,
  name Harnesses directly in configuration, and reserve concrete discovery-root language for
  generated files.

### AL-016: Publication confirmation identifies only the target

- **Status:** open
- **Area:** correctness and operator approval
- **Locations:** `src/agent_loadout/model.py`, `publication_id`; `src/agent_loadout/planner.py`,
  `PublicationPlan`; and `src/agent_loadout/manager.py`, `LoadoutManager.apply`
- **Observation:** The confirmed identifier hashes desired documents and format versions but
  excludes the observed starting state and complete Plan. Apply does not consume the Plan
  previously shown to the user.
- **Risk:** Live state can change after planning and cause a different transition while the same
  target identifier remains accepted, contradicting AL-D001.
- **Proposed resolution:** Bind confirmation to the observed starting fingerprint and complete
  proposed change, then require apply to reproduce and revalidate that Plan before mutation.

### AL-017: Evidence is a catch-all persistence concept

- **Status:** open
- **Area:** domain model and maintainability
- **Locations:** `src/agent_loadout/model.py`, `Evidence`; evidence schema; desired and
  live evidence documents
- **Observation:** `Evidence` contains Provider definitions, Source configuration, Review records,
  former names, archive reasons, and collision alternatives.
- **Risk:** Unrelated facts share one vague aggregate and lifecycle, making it unclear what proves
  provenance, human trust, compatibility, retirement, or collision handling.
- **Proposed resolution:** Model and name each fact by its actual responsibility. Retain evidence as
  ordinary explanatory language rather than a capitalized catch-all domain concept.

### AL-018: Snapshot, preimage, and surface obscure recovery mechanics

- **Status:** open
- **Area:** architecture language and failure safety
- **Locations:** `src/agent_loadout/runtime.py`, `LiveSnapshot`; `src/agent_loadout/staging.py`,
  `PublicationSurface`; and `src/agent_loadout/transactions.py`, recovery functions
- **Observation:** `LiveSnapshot` stores fingerprints rather than restorable files, `preimage`
  sometimes means fingerprints and sometimes backups, and `surface` means one replaceable
  filesystem target.
- **Risk:** Names obscure which records detect drift, which bytes enable restoration, and which
  independently replaced targets create partial states.
- **Proposed resolution:** Use fingerprint for observed hashes and settings, backup for retained
  restoration bytes, before-state for explanatory prose, and publication target for each replaceable
  path.

### AL-019: Publishing Library files first can retarget old Harness views

- **Status:** open
- **Area:** correctness and failure safety
- **Locations:** `src/agent_loadout/staging.py`, `_build_links` and `PUBLICATION_ORDER`;
  `src/agent_loadout/transactions.py`, publication-prefix validation
- **Observation:** Staged Harness links target the mutable live Library path, and Publication
  replaces that path before replacing the existing Harness views. Existing links therefore
  resolve through the newly published files while retaining their old membership and Provider paths.
- **Risk:** A permitted partial Publication can expose new bytes before its view and documents are
  published, or leave old links dangling when a Skill is removed or changes Provider. Per-target
  atomic replacement does not make the accepted prefix semantically safe.
- **Proposed resolution:** Store published Skill files under immutable generation-specific paths and
  build each Harness view against one explicit generation, so publishing a new generation cannot
  retarget an old view.

### AL-020: Publisher lock identity during changeover

- **Status:** resolved; automated-cutover requirement superseded by manual changeover
- **Area:** concurrency and installation identity
- **Former location:** deleted partial foundation `src/agent_loadout/paths.py`, `LoadoutPaths.lock`
- **Observation:** The discarded foundation used `lifecycle.lock`, conflicting with the former
  automated plan's requirement to coordinate old and replacement publishers through the existing
  `~/.local/state/agent-loadout/catalog.lock` inode.
- **Risk:** Concurrent old and replacement publishers could mutate overlapping integration through
  different locks. That coexistence is not supported.
- **Resolution:** The partial implementation was deleted. The new installation retains a fixed
  persistent `catalog.lock` identity, but need not adopt the old inode. Manual changeover stops the
  old publisher and sets aside conflicting old state before ordinary fresh bootstrap.

## Baseline checks

### AL-CHECK-001: Repository formatting

- **Result:** passed
- **Evidence:** `uvx ruff format --check .` reported all 27 files already formatted.

### AL-CHECK-002: Atomic generation-selector discovery

- **Result:** partially passed
- **Evidence:** In an isolated home, Gemini CLI 0.57.0 discovered a Skill through
  `.agents/skills -> current/views/shared`, then discovered the replacement Skill after `current`
  was atomically retargeted. Codex CLI 0.114.0 did the same through one running app-server using
  forced `skills/list` reloads.
- **Limit:** Claude Code 2.1.263 and OMP 18.2.0 were not directly exercised against the two-level
  retargeted chain. Claude's existing single-root symlink behavior is separately documented, and
  OMP's discovery documentation describes ordinary directory scanning and realpath deduplication,
  but the proposed topology remains an empirical gate for those Harnesses.
- **Superseded by:** AL-CHECK-004 exercises the final wrapper topology on all four installed
  Harnesses.

### AL-CHECK-003: Setting-only OMP configuration

- **Result:** passed with a representation caveat
- **Evidence:** In an isolated OMP 18.2.0 configuration, `omp config set
  skills.customDirectories` changed only that setting, and `omp config reset
  skills.customDirectories` preserved an unrelated `theme.dark` value.
- **Caveat:** Reset produced an explicit empty array rather than removing the YAML key.
  The setting's semantic value is restored, but exact key absence is not available through
  the tested CLI.

### AL-CHECK-004: Final Publication-wrapper discovery

- **Result:** passed at documented reload boundaries
- **Evidence:** In one isolated home, the complete stable-root -> `current` -> immutable Publication
  wrapper -> immutable generation View chain discovered the selected Skill in Gemini CLI 0.57.0,
  Codex CLI 0.114.0, OMP 18.2.0, and Claude Code 2.1.263. After atomic `current` retargeting, Gemini
  and a force-reloaded Codex app-server discovered the replacement. Fresh OMP RPC sessions exposed
  the matching `skill:<name>` command before and after retargeting. Fresh Claude invocations loaded
  one user Skill and recognized the matching command before failing on an intentionally invalid API
  key.
- **Boundary:** OMP and Claude refresh was verified through fresh processes, not live-session
  retargeting. That matches the documented reload or restart guarantee.

### AL-CHECK-005: Selector commit and interrupted OMP initialization

- **Result:** passed with a power-loss limitation
- **Evidence:** OMP accepted its owned custom directory while `current` was absent, started normally
  with no discovered custom Skill, and reset the setting to `[]` without changing unrelated
  `theme.dark`. A durable Publication wrapper installed before selector replacement remained
  uncommitted; after atomic selector replacement and parent-directory synchronization, `current`
  selected the new wrapper while the old generation View remained intact. Five hundred concurrent
  selector replacements exposed only complete old or new link targets and no missing target.
- **Limit:** User-space execution validates rename visibility and explicit directory
  synchronization, not survival of an actual kernel or power loss. Implementation still requires
  failure injection around every durable operation and platform-specific filesystem acceptance.

### AL-CHECK-006: Producer validation and descriptor finalisation

- **Environment:** 2026-11-10; CPython 3.14.8, Linux 6.18.54.1 WSL2, ext4 `/dev/sdd`.
  Scratch and project both used device 2096. Temporary native sources and raw traces were reviewed;
  they are not maintained project commands or a new production implementation.
- **Runtime negative control:** Public `inspect_tree` read a real 1050-byte file through EOF;
  mutation at raw EOF allowed consumer finish but the checked scope raised `ChangedTreeError`.
  No child result reached `parent.add`, and no public result escaped. EOF is not stability proof.
- **Planned-arrangement witness:** One original `fstat` baseline and canonical `_check_unchanged`
  validated before successful producer exhaustion and again at normal source-scope exit.
  Post-EOF mutation prevented seal/finish; mutation after finish still prevented parent acceptance.
  File output closure preceded its result; source closure preceded enclosing acceptance.
- **Runtime defect found and fixed:** Four real closes followed by injected EIO replaced an
  arbitrary consumer exception or `CancelledError` in the original traversal. The public
  cancellation regression failed before the fix and passed afterwards. Filesystem-owned teardown
  now preserves the primary identity/cause and appends secondary native failures as standard
  exception notes. A required close failure without a primary still prevents successful return.
  No public error union, Stage implementation or FinalizationFailure machinery was introduced.
- **Post-fix smoke:** Public traversal preserved the original RuntimeError, cancellation carrier
  and standalone close OSError in separate real-file cases. All four observed owned descriptors
  closed, the borrowed root stayed live, and a subsequent traversal returned the exact payload.
  An unrelated already-handled outer exception did not suppress a required close failure.
- **Close mechanism:** Native experiments also reused released descriptor numbers with private
  guards; all guards survived and each owned resource was attempted once. Separate actual
  `Task.cancel` survived three secondary closes in the planned-arrangement experiment, not an
  asynchronous production traversal. Faults were injected AFTER successful real close, not
  naturally occurring kernel EIO.
- **Recursion correction:** Independent review found that an intermediate cleanup context could
  exhaust recursion after acquiring a descriptor but before protecting it. A public subprocess
  regression observed an extra live fd at recursion limit 40. Cleanup now stays in each owning
  frame, with no extra cleanup-context/helper entry after acquisition. The regression compares
  descriptor sets and borrowed-root identity across entry/traversal recursion boundaries; it
  permits either successful traversal or RecursionError rather than pinning a rejection depth.
- **Maintained runtime evidence:** From `rewrite`, run `.venv/bin/python -m unittest discover -s
  tests -p test_filesystem.py`. Relevant tests include
  `test_root_handover_preserves_close_failure_and_closes_new_pin`,
  `test_consumer_cancellation_survives_descriptor_close_failures`,
  `test_close_failure_refuses_an_otherwise_complete_tree` and
  `test_traversal_releases_descriptors_at_recursion_boundaries`.
- **Limit:** `write_stream`, `copy_tree`, Stage, complete-tree copy and structured finalisation
  remain planned. These observations prove neither Git framing, trust, disposal permission nor
  power-loss survival. The original probe contained two runtime counterexamples among 13 cases;
  its pre-fix evidence was retained rather than overwritten by the post-fix smoke.

### AL-CHECK-007: Record visibility, synchronisation and lost acknowledgements

- **Environment:** Same 2026-11-10 CPython/WSL2/ext4/device as AL-CHECK-006, using private,
  explicitly experimental record bytes. They were NOT schema-valid journals, Plans or guards.
- **Recipe:** Exclusively create/write/fsync a private regular sibling, replace its exact target,
  fsync the operational containing directory, then recheck complete token/digest and original
  named/held/parent identity. Controlled child processes really exited before rename, after rename
  and after parent fsync but before acknowledgement.
- **Observed:** Before-rename interruption left the old record. After-rename interruption exposed
  the new bytes without acknowledged durability. A deliberately ineligible `O_PATH` parent alias
  produced native EBADF after actual rename; visible-after was not no-effect. A later exact
  regular-file/parent sync and identity recheck worked without changing record bytes.
- **Refusals:** Same bytes in a substituted inode, changed bytes in the same inode, EACCES,
  symlink/ELOOP and replacement after fsync all refused. Neither equal bytes nor a successful fsync
  without the final binding recheck establishes the original record.
- **Other native facts:** `renameat2(RENAME_NOREPLACE)` refused an existing target without
  overwriting it. Directory flock excluded an independent opener and remained held by duplicated
  aliases until the last descriptor closed; no explicit `LOCK_UN` was used.
- **Limit:** Real process exits and returned fsyncs are not kernel/power-loss tests. EBADF is not a
  storage-device flush failure. Journal/compiler/Plan/lineage validation and actual checkpoint
  construction remain unimplemented; no native observation alone grants their authority.

### AL-CHECK-008: Confined partial deletion and receipt resumption

- **Environment:** Same 2026-11-10 native environment. The deletion, record and capability probes
  together recorded 21 cases; this entry describes only their cleanup/identity evidence.
- **Recipe:** Use private read-only payloads, pin original parent/leaf/root, traverse no-follow
  through fd-relative operations, grant owner-write only to disposable fixture directories and
  interrupt after a real unlink. Resume only against the original binding. These fixture
  witnesses were not real CleanupReceipts or durable terminal authority.
- **Observed:** Partial removal resumed; root removal followed by failed parent sync remained
  incomplete. Retrying exact absence at the ORIGINAL parent, syncing and rechecking worked without
  a root fd. Substituted roots/parents and absence at a substituted parent refused; foreign
  sentinels retained their complete original bytes during refusal.
- **Identity counterexample:** Ext4 immediately reused directory inode 1459538 under unchanged
  parent 1459537 on device 2096 at the same `payload` leaf. Device/inode/type, `0555` mode, owner
  and size all matched the original directory. Only mtime/ctime differed, while legitimate partial
  cleanup also changed mode/mtime/ctime. Device/inode alone is not restart-stable incarnation
  evidence. The absence-only retry correctly refused the present replacement without deleting it.
- **Bounded assessment:** The experiment deliberately recreated a removed private leaf. No
  supported allocation or Recovery trace was found that does this at an actionable old receipt
  address. The [directory comparison](rewrite-plan.md#directory-identity-and-restart-scope)
  now distinguishes live pins, restart/address non-reuse, current safety checks and permitted
  cleanup changes. Ordinary restart remains supported; a prior absence is not a permanent
  tombstone. Same-user/root private recreation is outside the existing threat model.
- **Alternatives not selected:** Local `statx` birth-time and eight-byte `name_to_handle_at`
  observations establish availability only. Neither was exercised across ABA/reboot; neither is
  needed to repair a demonstrated supported trace. No new identity family or native dependency.
- **Remaining gate:** Prove actual receipt production/consumption after process restart, partial
  chmod/unlink, unconfirmed root removal, consumed/reused candidates and same-ID later pruning.
  Reopen identity design if a supported trace recreates an actionable original address or the
  threat model expands. Primitive results are not general receipt, compiler/authority or
  power-loss proof.

### AL-CHECK-009: Installed configured-context discovery and settings

- **Environment:** 2026-11-10, same CPython/WSL2/ext4 environment as AL-CHECK-006. Installed
  versions were OMP 18.17.0, Claude Code 2.1.263, Codex CLI 0.114.0 and Gemini CLI 0.57.0.
  Child HOME/XDG/native profile variables and cwd were isolated, credentials cleared and native
  network namespaces disconnected. No provider prompt, model completion, real-home setting or
  tool installation/update was requested.
- **Geometry:** Two immutable fixture generations, Publication wrappers and atomic `current`
  retargets exposed Shared/additions/Effective views. Fixture descriptors were explicitly NOT
  accepted runtime records/IDs. Complete before/after file hashes confirmed that neither
  generation changed. An old pinned View still read old payload; the selector read new payload.
- **OMP:** Fresh RPC `get_available_commands` observed alpha/beta in two native profiles before
  and after retarget. No selected model failed initialisation; selecting built-in metadata
  `openai/gpt-5.2` without credentials allowed discovery, with no model request. Separate native
  `omp read` calls returned old/new relative-asset bytes.
- **Claude:** Fresh non-bare print/SDK initialisation in two HOMEs returned the expected old/new
  user Skill names and descriptions without a user message or completion. The `--bare` negative
  control explicitly skipped directory discovery and returned no probe Skills; it was NOT proof.
- **Codex:** Existing app servers for Shared and Effective roots observed the new Skills only
  after `skills/list` with `forceReload=true`. A non-forced request retained old metadata and
  canonical old-generation paths. Automatic/live refresh was not inferred.
- **Gemini:** Fresh native `skills list` in Shared and Effective contexts returned the expected
  old/new Skill names and metadata. Interactive `/skills reload` was not exercised.
- **Settings and precedence:** OMP preserved ordered arrays, separate profile settings and the
  unrelated `theme.dark` sentinel through set/reset. In 18.17.0 reset removed the key and semantic
  readback was `[]`; AL-CHECK-003's explicit-array representation belongs to 18.2.0, not every
  version. OMP custom-directory order/native duplicate and Gemini user-alias precedence were
  observed. Codex returned both same-name entries from an extra user root; list order did not
  establish a winning body.
- **Process/effect limits:** One OMP child needed cleanup SIGTERM after stdin closure and returned
  0. This is NOT clean-EOF or terminal lifecycle proof. Native clients created fixture-only caches,
  databases, logs, session metadata and Claude config/backups despite no-session settings; OMP
  unpacked its installed embedded native library there. Fixture HOMEs and all tracked descendants
  were removed; final group/adopted-child/cwd scans found no survivors.
- **Remaining gates:** Real-home interactive/authenticated acceptance, other configured contexts
  and precedence, live refresh, interrupted native writes/concurrent config writers, runtime
  binding/compiler/authority/lifecycle implementation and crash/power-loss survival. These checks
  validate the recorded native contexts, not universal layout-4 support or valid Publications.

### AL-CHECK-010: Bracketed Git origin identity

- **Runtime defect:** The schema-1 public parser accepted
  `https://[v1.example]/skills.git` as `https://v1.example/skills.git`. Encoding emitted the DNS
  origin and both authored documents received the same `desired_id`. A colon-based host test
  confused an unsupported bracketed IP literal with a DNS name.
- **Correction:** Bracketed authorities select IPv6 validation before DNS handling. Unsupported
  literals return the existing INVALID_RECORD value at `sources.<provider>.repository`; no new
  literal syntax, compatibility alias, network lookup or exception channel was introduced.
- **Regression:** `DesiredRecordTests.test_non_ipv6_literal_cannot_become_a_dns_origin` exercises
  `parse_desired`; it failed before the fix and passed afterwards.
- **Public compatibility smoke:** Parser/encoder/identity calls preserved normalised DNS,
  expanded/compressed IPv6 equality, default port removal and a nondefault IPv6 port. Unsupported
  literals refused both with and without explicit port 443. Canonical repository bytes were
  compared with known expected values, and equivalent accepted origins retained equal IDs.
- **Reproduce:** From the `rewrite` worktree root, run `.venv/bin/python -m unittest discover -s
  tests -p test_desired.py -k non_ipv6_literal`.
- **Scope:** Strict policy parsing/encoding/identity only. No Git acquisition, remote server or
  planned schema-2/approval lifecycle behaviour is claimed.
