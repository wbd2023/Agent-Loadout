# Agent Loadout Design

## Goal

Agent Loadout maintains one reviewed personal Library of agent Skills and one cross-Harness Loadout
through a small, zero-dependency Python 3.14 CLI.

```text
Sources -> prepare / review -> reviews.json
                                  |
desired.json + locations.json ---+-> plan -> apply -> immutable generations/<id>/
                                                         |
                                                         +-> current -> HarnessBindings
```

`CONTEXT.md` owns domain vocabulary, `architecture/` owns the module/store/flow LikeC4 model, and
`docs/python-function-naming.md` owns Python code conventions.

## Threat model and guarantees

**Guaranteed:**

- Untrusted Skill trees are read and copied through pinned `O_NOFOLLOW` descriptors (no symlink
  escapes, special mode bits, or in-read mutation) and verified with canonical tree-hash v2 and
  `SKILL.md` frontmatter name agreement.
- Concurrent invocations are serialized by `locks.py`: sorted `flock` on both
  `state_root/catalog.lock` and `data_root/.lock`, verifying `(data_root, state_root)` in
  `installation.json`.
- Every state JSON file is written atomically (`temp -> fsync -> os.replace -> fsync parent`).
- Every Generation is immutable and content-addressed (`generations/<gen-id>/`); `current` swaps
  atomically with one `os.replace`.
- No Skill is published or restored without an exact matching approval in `reviews.json` and
  absence from sticky `revocations`.
- Third-party Git commits require a configurable `minimum_soak` measured from local
  `first_observed_at` (with a monotonic `clock_floor`), never Git committer timestamps.

**Explicitly out of scope:**

- Defending against the same user or root deliberately tampering with private state.
- Kernel mount-table / `FS_IOC_GETFLAGS` ioctl casefold proofs or multi-close-vector wrappers.
- Managing external harness configuration files via subprocesses (e.g. OMP CLI). Harnesses either
  consume pure `HarnessBinding` symlinks or point once at a stable `current/views/...` path.

## On-disk layout

```text
$XDG_CONFIG_HOME/agent-loadout/      # human-owned configuration
  desired.json                       # portable schema-2 policy
  locations.json                     # machine-local Directory roots & HarnessBindings

$XDG_STATE_HOME/agent-loadout/       # private tool state (0700 dir, 0600 files)
  catalog.lock                       # persistent advisory flock inode (never unlinked)
  installation.json                  # recorded (data_root, state_root) association
  reviews.json                       # append-only exact approvals & sticky revocations
  observations.json                  # Milestone 2: Git first_observed_at & clock_floor
  publications.json                  # append-only Publication history for Rollback
  journals/<attempt-id>.json         # per-attempt journals (in_progress -> committed | restored)
  plans/<plan-id>.json               # saved Plans for async/agent confirmation
  preparations/<prep-id>/            # retained candidate snapshots & diffs for Review

$XDG_CACHE_HOME/agent-loadout/
  sources/<repo-hash>.git            # Milestone 2: bare Git mirror caches (never discovered)

$XDG_DATA_HOME/agent-loadout/        # installed immutable data (~/.local/share/agent-loadout)
  .lock                              # data-side flock inode (paired with catalog.lock)
  .staging/                          # temporary Generation build area (cleaned on commit/prune)
  generations/<gen-id>/
    generation.json                  # canonical Library + Loadout descriptor
    library/<skill>/...              # read-only copied Skill trees
    views/
      shared/<skill> -> ../../library/<skill>
      additions/<group>/<skill> -> ../../../library/<skill>
      effective/<group>/<skill> -> ../../../library/<skill>
  current -> generations/<gen-id>    # single atomic Publication & Rollback commit point
```

## Configuration schemas (schema 2)

### `desired.json` (portable policy)

```json
{
  "schema_version": 2,
  "sources": {
    "william": { "kind": "directory" },
    "matt-pocock": {
      "kind": "git",
      "repository": "https://github.com/example/skills.git",
      "skill_roots": ["skills"],
      "minimum_soak_seconds": 604800
    }
  },
  "library": {
    "deslopify-code": {
      "provider": "william",
      "path": "deslopify-code",
      "tree_sha256": "<64-hex>",
      "state": "available"
    }
  },
  "loadout": {
    "shared": ["deslopify-code"],
    "additions": {
      "claude": [],
      "omp": []
    }
  }
}
```

### `locations.json` (machine-local bindings)

```json
{
  "schema_version": 2,
  "directory_roots": {
    "william": "/home/william/.agents/skill-sources/william/skills"
  },
  "harness_bindings": {
    "shared": {
      "path": "/home/william/.agents/skills",
      "view": { "kind": "shared" }
    },
    "claude": {
      "path": "/home/william/.claude/skills",
      "view": { "kind": "effective", "addition_set": "claude" }
    }
  }
}
```

Every Harness binding is a pure `HarnessBinding(path, view)` targeting
`<data_root>/current/views/{shared | additions/<group> | effective/<group>}`.
OMP simply configures `skills.customDirectories` once to point at
`~/.local/share/agent-loadout/current/views/additions/omp`.

## Package structure

```text
src/agent_loadout/
  cli.py           # interactive & saved-ID CLI entrypoint
  core/            # pure domain models, schema-2 codecs, tree-hash v2, XDG paths
  storage/         # pinned O_NOFOLLOW traversal, atomic writes/swaps, two-lock flock
  sources/         # untrusted Directory & hardened bare-mirror Git readers
  review/          # soak observations, approvals/revocations, diffs, preparations
  lifecycle/       # layout-4 generations, harness links, plans, atomic publish, recovery
```

## Coding and validation conventions

- **One codec style everywhere:** All config and state JSON files use `core/fields.py` (`Field`,
  `Record`, `RecordSpec`, `Address`), shared `check_*` helpers in `core/records.py`, explicit
  `encode_*` encoders, and `LoadoutError` return values with grouped private message constants.
- **No mutating noun functions:** Follow `docs/python-function-naming.md` (`parse_*`, `encode_*`,
  `load_*`, `write_*`, `copy_*`, `apply_*`).
- **Clean layering:** `core/` never imports `storage/`, `sources/`, `review/`, or `lifecycle/`;
  `sources/reader.py` delegates OS traversal to `storage/filesystem.py` and Git streaming to
  `sources/git.py`.

## CLI workflow

Dual-mode over one engine—fast interactive commands for a human at a terminal, plus exact saved-ID
commands for async or agent-assisted handoffs:

- `status`: Active generation, harness link health, pending soak timers, or any `in_progress`
  journal.
- `check [provider]`: Query upstream Git `HEAD` over hardened HTTPS and compare against pinned
  revisions without fetching or mutating state.
- `prepare <provider> [--revision <sha>] [--path ...]`: Snapshot candidate Skill(s), compute diffs
  against the installed Generation, and save `<prep-id>`.
- `review <provider> [--revision <sha>]`: Interactive prepare, print diff, prompt to approve (by
  clean name or relative path), with optional `--write-desired`.
- `review <prep-id> --approve <name|path> ... --confirm <prep-id> [--write-desired]`:
  Non-interactive approval of a saved Preparation; `--propose` prints updated `desired.json`
  read-only.
- `revoke <tree-sha256> --reason "..."`: Append sticky revocation to `reviews.json` (blocks future
  publish and rollback).
- `plan` / `plan rollback [pub-id]`: Compute and save a content-addressed `<plan-id>` without
  mutating runtime state.
- `apply`: Interactive publish—compute Plan, print exact diff, prompt `y/N`, execute under the
  two-lock guard.
- `apply --plan <id> --confirm <id>`: Non-interactive execution of an exact saved Plan (refuses
  drift).
- `rollback [pub-id]`: Interactive rollback to a retained Publication (defaults to immediate
  predecessor).
- `recover [--confirm <attempt-id>]`: Idempotent resolution of an `in_progress` journal (restores
  before `current` swap or finishes after swap; refuses restoring revoked content).
- `verify`: Offline audit of `current` generation hashes, `SKILL.md` names, view links, harness
  links, and current `reviews.json`.
- `prune [--confirm]`: Explicitly delete unreferenced old generations, old preparations, and
  leftover `.staging/` directories.

## Lifecycle and crash recovery

1. **Content-only publish / rollback:** Build (or reuse verified) `generations/<id>` -> write
   `journals/<attempt-id>.json` (`in_progress`) -> atomically `os.replace` `current` -> append to
   `publications.json` -> mark journal `committed`.
2. **Topology change / first init:** Same flow, updating added/moved/removed `HarnessBinding`
   symlinks alongside the `current` swap.
3. **Crash recovery (`recover`):** If any `in_progress` journal exists, ordinary mutating commands
   refuse. `recover` inspects `current`:
   - If `current` has **not** switched to the target generation: restore previous links, remove
     staging, mark journal `restored`.
   - If `current` **has** switched: finish remaining target links and `publications.json` entry,
     mark journal `committed`.
   - Re-running `recover` after a second interruption is idempotent.

## Delivery history

1. **Phase 0:** Pure-`HarnessBinding` schema-2 core, lean LikeC4 model, and simplified design
   ([ADR 0003](adr/0003-simplify-lifecycle-storage-and-harness-bindings.md)).
2. **Milestone 1:** Complete Directory lifecycle (`paths`, `locks`, `filesystem`, `reviews`, `diff`,
   `preparations`, `generations`, `harnesses`, `plans`, `publish`, `recovery`, `cli`) with unit and
   `SIGKILL` crash-recovery tests.
3. **Milestone 2:** Bare-cache Git object streaming (`sources/git.py`) and local soak ledger
   (`review/observations.py`) integrated across `sources/reader.py`, `review/preparations.py`,
   `lifecycle/generations.py`, and `cli.py`.
4. **v0.5.0 cutover:** Verified end-to-end, backed up and retired v0.4 (tagged `v0.4.0`), and
   organized into the 4-subpackage layout on `main`.
