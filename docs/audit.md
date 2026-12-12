# Agent Loadout Decision Ledger

This ledger tracks active domain and product-policy decisions for Agent Loadout v0.5+. Detailed
micro-protocol decisions (`AL-D020`–`AL-D037`) from the earlier modelling pass were retired by
[ADR 0003](adr/0003-simplify-lifecycle-storage-and-harness-bindings.md).

Authoritative design artefacts:

- [`CONTEXT.md`](../CONTEXT.md): domain vocabulary
- [`architecture/`](../architecture/): lean module/store/flow LikeC4 model
- [`docs/design.md`](design.md): storage layout, schemas, CLI, and package structure
- [`docs/adr/`](adr/README.md): architecture decision records

## Active domain decisions

### AL-D001: Explicit transition confirmation

- **Status:** accepted
- **Decision:** Applying a Plan confirms the exact transition from observed state to target state
  (interactively via `apply`/`rollback` or by saved ID via `apply --plan <id> --confirm <id>`).
  Drift between planning and execution refuses.

### AL-D002: Fresh initialisation

- **Status:** accepted
- **Decision:** Cutover from v0.4 (`v0.4.0` tag) is a backed-up manual fresh start using normal
  Preparation, Review, and Publication. Legacy state is reference only, never imported trust.

### AL-D003: Unexposed and archived Skill retention

- **Status:** accepted
- **Decision:** Available Skills may remain unexposed in the Loadout. Archived Skills require an
  `archive_reason`, cannot be exposed in the Loadout, and retain their approval in `reviews.json`.

### AL-D004: Harness-agnostic symlink ownership

- **Status:** updated by [ADR 0003](adr/0003-simplify-lifecycle-storage-and-harness-bindings.md)
- **Decision:** Agent Loadout manages only explicit `HarnessBinding(path, view)` symlinks in
  `locations.json` and never shells out to edit external harness configuration files. OMP points
  `skills.customDirectories` once at the stable `current/views/additions/<group>` path.

### AL-D005: Explicit Review before Publication

- **Status:** accepted (updated by
  [ADR 0003](adr/0003-simplify-lifecycle-storage-and-harness-bindings.md))
- **Decision:** Every Skill approval—including self-authored Directory Skills—requires explicit
  Review of exact content and resolved provenance (no `owned_review` bypass). Review supports an
  opt-in `--write-desired` update to `desired.json`, and never publishes directly.

### AL-D006: Canonical JSON representation

- **Status:** accepted
- **Decision:** Identity and state records use deterministic compact UTF-8 JSON (sorted keys,
  no insignificant whitespace, no non-finite numbers or unpaired surrogates). `desired.json` is
  written in human reading order and canonicalised before hashing.

### AL-D007: One selected Provider per clean Skill name

- **Status:** accepted
- **Decision:** The Library holds at most one selected Provider per clean Skill name. Same-name
  candidates from other Providers remain outside the Library until explicitly chosen.

### AL-D008: Git update soak policy

- **Status:** accepted
- **Decision:** Third-party Git commits require a configurable `minimum_soak` measured from local
  `first_observed_at` in `observations.json` (with a monotonic `clock_floor`). Git committer
  timestamps are never trusted, and soaking never replaces human Review. Directory Sources have no
  soak.

### AL-D009: Portable Loadout with named addition sets

- **Status:** accepted
- **Decision:** `desired.json` owns one portable Loadout: `shared` plus named `additions` sets
  (disjoint from `shared`, allowed to overlap each other). `locations.json` binds machine-local
  symlink paths to `Shared`, `Additions(group)`, or `Effective(group)` Views.

### AL-D010: Sticky revocations

- **Status:** accepted (simplified by
  [ADR 0003](adr/0003-simplify-lifecycle-storage-and-harness-bindings.md))
- **Decision:** Revoking a versioned tree hash permanently blocks future Publication and Rollback
  of those bytes regardless of Provider or Source. `reviews.json` is never rolled back. If a
  crashed attempt's predecessor is revoked before Recovery, `recover` refuses cleanly rather than
  synthesising a reduced generation mid-recovery; `recover --abandon-revoked --confirm <attempt-id>`
  provides an explicitly confirmed escape hatch that detaches managed links and `current` so a clean
  `desired.json` can be published.

### AL-D011: Persisted `snake_case` naming

- **Status:** accepted
- **Decision:** All schema-2 JSON keys use `snake_case`; domain IDs (Providers, Skills, addition
  sets, binding names) use clean ASCII kebab-case.

### AL-D012: Direct immutable Generations and atomic `current` swap

- **Status:** accepted (simplified by
  [ADR 0003](adr/0003-simplify-lifecycle-storage-and-harness-bindings.md))
- **Decision:** Every Generation (`generations/<gen-id>/`) is read-only, verified against tree-hash
  v3, and complete (`library/` plus derived `views/{shared,additions,effective}/`). `current`
  points to a per-Publication symlink
  `publications/<pub-id> -> ../generations/<gen-id>` and swaps atomically via `os.replace`, keeping
  binding-only changes unambiguous across crashes. Publication history lives in append-only
  `publications.json`, and crash recovery uses simple per-attempt `journals/<attempt-id>.json`
  (`in_progress -> committed | restored | abandoned`) with idempotent `recover`.

### AL-D013: Unified `fields.py` + `LoadoutError` validation

- **Status:** accepted ([ADR 0003](adr/0003-simplify-lifecycle-storage-and-harness-bindings.md))
- **Decision:** All config and state JSON records share `fields.py` (`Field`, `RecordSpec`,
  `Address`), shared `records.py` validators, explicit `encode_*` functions, and `LoadoutError`
  return values.

### AL-D014: Two-lock exclusion (`locks.py`)

- **Status:** accepted ([ADR 0003](adr/0003-simplify-lifecycle-storage-and-harness-bindings.md))
- **Decision:** Mutating commands hold sorted `flock` locks on both `state_root/catalog.lock` and
  `data_root/.lock` (`$XDG_DATA_HOME/agent-loadout/.lock`), verifying bidirectional
  `(data_root, state_root)` pairing in both `state_root/installation.json` and
  `data_root/installation.json`.
