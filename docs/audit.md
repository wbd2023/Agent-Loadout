# Agent Loadout Audit

This ledger records findings from the collaborative whole-repository audit. A finding remains open
until its desired resolution is agreed, implemented, and verified. Recording a finding does not by
itself approve the proposed fix.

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

## Open domain decisions

These questions must be resolved against the intended workflow before related findings are fixed.
Recording a question does not select an answer.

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
- **Decision:** Agent Loadout must guide preparation of third-party Skill updates from an explicitly
  requested immutable revision. It must show the complete content and mode changes, identify
  affected Skills, renames, and collisions, and bind the resulting human Review to exact content.
  Review never publishes; planning and Publication remain separate explicit operations.
- **Consequence:** Agent Loadout owns a safe preparation workflow but does not automatically choose,
  approve, schedule, or publish upstream changes.

### AL-D008: Update soak policy

- **Status:** accepted
- **Decision:** Third-party revisions must satisfy a configurable minimum wait measured from
  when the exact revision is first observed by Agent Loadout. Git-authored timestamps do not
  satisfy the wait, and soaking never replaces human Review.
- **Consequence:** First-observed state must persist across retries. A revision may be inspected
  immediately but cannot complete Review preparation until its configured wait has elapsed.

### AL-D009: Loadout scope

- **Status:** accepted
- **Decision:** One Loadout describes the complete cross-Harness selection policy, including shared
  and Harness-specific exposure of Skills from the Library.
- **Consequence:** Publication plans and applies the Library and the one Loadout together;
  individual Harness selections are parts of that Loadout, not independent Loadouts.

### AL-D010: Archived trust and revocation

- **Status:** accepted
- **Decision:** Archival and trust are independent. An archived Skill remains approved; rejected or
  revoked content is outside the trusted Library. Current Review authority is not rolled back with a
  Publication, and sticky revocations bind exact tree-hash versions and hashes.
- **Consequence:** Publication and Rollback must validate their target Library against current
  Reviews. Revoking exposed content requires an explicit confirmed removal Plan. Normal Recovery is
  exact, but a revoked predecessor requires a separately shown, confirmed, and journaled safe
  Recovery target that excludes revoked Skills and their exposure.
- **Validation note:** This direction is accepted provisionally and must be reassessed against the
  concrete target architecture and implementation complexity before resolution.

### AL-D011: Importing current Review labels

- **Status:** accepted
- **Decision:** One explicit migration confirmation approves the exact v0.4.0 Skill hashes as the
  starting Review baseline. Imported records identify baseline commit `b8cc66b`, original source
  commit `08f9bd0`, tree-hash version, exact hash, and baseline-import method; they do not
  claim that a historical file-by-file Review occurred.
- **Consequence:** The import is a one-time migration path. Every future changed hash and every new
  third-party Skill must use the normal assisted Review workflow.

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
- **Consequence:** Apply reconstructs and exactly matches the saved Plan under the lifecycle lock.
  Each execution receives a unique attempt and journal; the journal alone stores the derived
  operation program and write-ahead progress. A Publication identifies the successful attempt, and
  retrying a safely restored Plan creates a new attempt.

### AL-D016: Immutable Generation contract

- **Status:** accepted
- **Decision:** A Generation contains one canonical descriptor, real Library payloads keyed by clean
  Skill name, and generation-local relative Views. Its ID derives from descriptor semantics and
  versioned Skill tree hashes. It contains no approval IDs or execution history.
- **Consequence:** Integrity verification is complete and offline; current authorization is checked
  separately. Publication descriptors preserve the exact approval IDs that authorized their target.
  Generations are staged and verified privately, installed by no-replace rename, never modified in
  place, and pruned only through an atomic move to managed trash followed by resumable cleanup.

### AL-D017: Publication commit point

- **Status:** accepted
- **Decision:** Each successful attempt creates one immutable Publication wrapper containing its
  descriptor and a link to the selected Generation Views. One atomic `current` selector chooses that
  wrapper and is both the live runtime selector and the Publication-history head; there is no
  separate head pointer.
- **Consequence:** Durable `current` replacement is the sole commit point. A crash before it is
  uncommitted and restores the exact before-state; a crash after it is committed and Recovery only
  verifies and settles bookkeeping. Normal Publication does not mutate stable discovery roots or the
  owned OMP setting.

### AL-D018: Architecture-first rewrite

- **Status:** accepted
- **Decision:** The rewrite branch contains no Python implementation until the permanent domain,
  configuration, ownership, persistence, runtime, and failure/recovery models are complete and
  reviewed in LikeC4 and prose.
- **Consequence:** The discarded foundation remains recoverable from Git history but is not retained
  as scaffolding. The `current` worktree remains the runnable v0.4 reference. Implementation begins
  as a clean cutover from the accepted architecture rather than incrementally preserving old module
  or schema shapes.

### AL-D019: Portable policy and machine-local Directory roots

- **Status:** accepted
- **Decision:** `desired.json` contains portable Provider, Source-kind, Library, and Loadout policy.
  A separate machine-local `locations.json` maps every configured Directory Provider to one
  normalized absolute root. Git origins remain in desired policy.
- **Consequence:** Code never derives Source paths from personal Provider names. Directory Reviews
  and Generation provenance retain the exact resolved root; moving roots requires provenance
  approval. XDG placement, generated runtime geometry, shared and Claude discovery roots, the OMP
  setting, and `catalog.lock` remain standard or versioned integration contracts rather than generic
  user-configurable paths.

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
- **Decision:** Desired schema version 1 supports exactly one Source per Provider and keys `sources`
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

### AL-020: Rewrite lock path abandons the migration lock inode

- **Status:** resolved
- **Area:** concurrency and migration safety
- **Former location:** deleted partial foundation `src/agent_loadout/paths.py`, `LoadoutPaths.lock`
- **Observation:** The discarded foundation named `lifecycle.lock`, while the accepted migration
  contract requires old and new publishers to coordinate through the existing persistent
  `~/.local/state/agent-loadout/catalog.lock` inode.
- **Risk:** If old and replacement CLIs use different lock paths, both can publish concurrently
  during or after migration.
- **Resolution:** The partial Python implementation was deleted. The target model and rewrite plan
  preserve `catalog.lock` as a fixed lifecycle invariant for the one-shot migration and permanent
  replacement. Future implementation must use the existing path and inode.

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
