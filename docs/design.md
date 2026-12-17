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
  escapes, special mode bits, or in-read mutation) and verified with canonical tree-hash v3
  (write bits stripped in the hash itself so source trees and read-only installed trees share one
  identity) and `SKILL.md` frontmatter name agreement.
- Concurrent invocations are serialised by `locks.py`: sorted `flock` on both
  `state_root/catalog.lock` and `data_root/.lock`, verifying bidirectional `(data_root, state_root)`
  pairing in both `state_root/installation.json` and `data_root/installation.json` (checked by
  read-only commands as well).
- Every state JSON file is written atomically (`temp -> fsync -> os.replace -> fsync parent`).
- Each Generation is immutable, read-only (write bits removed, read and execute bits preserved),
  verified against the approved v3 identity and content-addressed (`generations/<gen-id>/`).
  `current` swaps atomically with one `os.replace` to a per-Publication symlink
  (`publications/<pub-id> -> ../generations/<gen-id>`).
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
  installation.json                  # recorded (data_root, state_root) pairing (state side)
  reviews.json                       # append-only exact approvals & sticky revocations
  observations.json                  # Milestone 2: Git first_observed_at & clock_floor
  publications.json                  # append-only Publication history (and detached_after)
  journals/<attempt-id>.json         # journals (in_progress -> committed | restored | abandoned)
  plans/<plan-id>.json               # saved Plans for async/agent confirmation
  preparations/<prep-id>/            # retained candidate snapshots & diffs for Review

$XDG_CACHE_HOME/agent-loadout/
  sources/<repo-hash>.git            # Milestone 2: bare Git mirror caches (never discovered)

$XDG_DATA_HOME/agent-loadout/        # installed immutable data (~/.local/share/agent-loadout)
  .lock                              # data-side flock inode (paired with catalog.lock)
  installation.json                  # recorded (data_root, state_root) pairing (data side)
  .staging/                          # temporary Generation build area (cleaned on commit/prune)
  generations/<gen-id>/              # read-only Generation
    generation.json                  # canonical Library (tree-hash v3) & Loadout (0444)
    library/<skill>/...              # read-only copies; preserve original read and execute bits
    views/                           # read-only view directories (0555)
      shared/<skill> -> ../../library/<skill>
      additions/<group>/<skill> -> ../../../library/<skill>
      effective/<group>/<skill> -> ../../../library/<skill>
  publications/<pub-id> -> ../generations/<gen-id>
  current -> publications/<pub-id>   # single atomic Publication & Rollback commit point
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
  "loadout": {
    "shared": ["deslopify-code"],
    "additions": {
      "claude": [],
      "omp": []
    }
  },
  "library": {
    "deslopify-code": {
      "provider": "william",
      "path": "deslopify-code",
      "state": "available",
      "tree_sha256": "<64-hex>"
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

The four application directories must be disjoint. Human edits and `--write-desired` use the same
schema 2 as before. The latter writes indented JSON; identity uses compact canonical bytes, so
formatting cannot change a Plan. The CLI's version 1 JSON still uses `tree_sha256`.

Every Harness binding is a pure `HarnessBinding(path, view)` targeting
`<data_root>/current/views/{shared | additions/<group> | effective/<group>}`.
OMP simply configures `skills.customDirectories` once to point at
`~/.local/share/agent-loadout/current/views/additions/omp`.

## Package structure

```text
src/agent_loadout/
  cli/             # interactive & saved-ID CLI commands (`commands.py`, `output.py`)
  core/            # pure domain models, schema-2 codecs, tree-hash v3, XDG paths
  storage/         # pinned O_NOFOLLOW traversal, current symlink reader, two-lock flock
  sources/         # untrusted Directory & hardened bare-mirror Git readers
  review/          # soak observations, approvals/revocations, diffs, preparations
  lifecycle/       # layout-4 generations, harnesses, publications, plans, publish, recovery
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
- `check [provider] [--fetch]`: Compare desired Git Skills with the advertised `HEAD`. The default
  never fetches objects. Use `--fetch` for a temporary inspection on a cache miss.
- `prepare <provider> [--revision <sha>] [--path ...]`: Snapshot candidate Skill(s), compute diffs
  against the installed Generation, and save `<prep-id>`.
- `review <provider> [--revision <sha>]`: Compare with the installed Generation and prompt before
  approving. A change of Directory root, Provider, path, repository or full Git revision counts as
  relocation, even with identical content. Pending edits to `desired.json` are not the baseline.
- `review <prep-id>`: Verify and show the retained candidate diffs without granting approval.
- `review <prep-id> --approve <name|path> ... --confirm <prep-id> [--write-desired]`
  `[--expose <shared|group>]`: Non-interactive approval of a saved Preparation; `--propose` prints
  updated `desired.json` read-only.
  Both forms of Review allow `--expose` with `--write-desired` or `--propose`. If a group is
  called `shared`, bare `shared` is ambiguous: use `loadout.shared` for all Harnesses or
  `additions/shared` for that group. Archived Skills cannot be exposed.
- `revoke <tree-sha256> --reason "..."`: Append sticky revocation to `reviews.json` (blocks future
  publish and rollback).
- `plan` / `plan rollback [pub-id]`: Compute and save a content-addressed `<plan-id>` without
  mutating runtime state.
- `apply`: Interactive publish—compute Plan, print exact diff, prompt `y/N`, execute under the
  two-lock guard.
- `apply --plan <id> --confirm <id>`: Non-interactive execution of an exact saved Plan (refuses
  drift in the selected Library, Loadout, machine roots and bindings). A verified no-op creates
  no new Publication. Saved Rollback remains offline and refuses a pruned Generation.
- `rollback [pub-id]`: Interactive rollback to a retained Publication (defaults to immediate
  predecessor).
- `recover [--confirm <attempt-id>] [--abandon-revoked]`: Idempotent resolution of an `in_progress`
  journal (restores before `current` swap or finishes after swap; refuses restoring revoked content,
  with an explicitly confirmed `--abandon-revoked --confirm <attempt-id>` escape hatch that detaches
  managed links and `current` so a clean `desired.json` can be published).
- `verify`: Offline audit of `current` Publication and read-only Generation hashes, `SKILL.md`
  names, view links, harness links, and current `reviews.json`.
- `prune [--confirm]`: Explicitly delete unreferenced old Generations, Publication symlinks,
  Preparations, and leftover `.staging/` directories (re-verifying live retention under lock).
- `attach <group> [project-dir] [--target .agents/skills] [--no-git-exclude]`: Attach a published
  Addition set view (`current/views/additions/<group>`) to a project via an untracked symlink and
  add it to `.git/info/exclude` when inside a Git repository. Refuses unmanaged occupants, foreign
  symlinks, and switching groups without detaching first.
- `detach [project-dir] [--target .agents/skills] [--no-git-exclude]`: Remove a project-local
  Addition set symlink (and clean its `.git/info/exclude` entry in primary Git checkouts, leaving
  shared bare-repo `info/exclude` intact across linked worktrees).

Unlike global `HarnessBinding` entries in `locations.json`, project-local attachments created by
`attach` are untracked by `verify` and `apply` so moving, deleting, or adding worktrees never breaks
global verification, while still following `current` across `apply` and `rollback`.

## Checking upstream Skills

`check` looks up each selected Git Provider's HEAD over HTTPS. It compares that exact commit
against `desired.json`, not whatever is currently installed. With no cached copy, it reports
`not_inspected`, never `removed`. `check --fetch` can download the missing commit into a temporary
bare repository. Neither form writes to the persistent mirror, starts soak, creates a Preparation,
grants approval or edits the Library. Only `prepare` starts the observation clock.

A different commit may contain identical Skills. Each selected entry is checked under the
Provider's `skill_roots`, including unexposed and archived selections:

- Same path and declared name: `unchanged` or `changed` by canonical tree hash, including assets.
- Same name at a unique different path: `moved`. A changed hash is reported independently.
- Old name gone, new name at the same path: `renamed` describes a name change at that path,
  not proof that the new occupant is a trusted successor.
- Both name and path changed: after confirming the upstream announcement, set `renamed_to` to
  the new name on the old Git entry. The candidate must exist and be unique and unclaimed.
  This is a comparison hint, not an alias. `former_names` records history after adoption.
- Conflicting candidates: `ambiguous`. With no match, `removed` means absent from these roots,
  not deleted from the repository. Invalid or unsafe Skill data fails the check.

Both `renamed_to` and `retain_reason` are optional Git-only fields. For example, a deliberate pin
might include `"retain_reason": "Keep the current glossary convention"`. An older revision by
itself proves no intent. Notes stay on an unchanged selection and clear when Review replaces it.
When editing pins manually, remove obsolete notes too. These fields affect neither approval nor
published identity. Older strict readers reject the new keys; upgrade before using them.

In `--json`, `providers[].update_available` keeps its version 1 meaning: the set of desired pins
differs from the singleton HEAD, including when the only difference is a deliberate hold.
`skills[]` gives the status, selected path, revision and hash, `retain_reason`, `renamed_to`,
the matched `upstream` candidate, `content_changed` (null without a match) and any `alternatives`.
`unselected` lists unmatched upstream candidates, not necessarily new arrivals. It is null if
HEAD was not inspected. Check the exact changes before approving any replacement.

## Lifecycle and crash recovery

1. **Content-only publish / rollback:** Build (or reuse verified) read-only `generations/<id>` ->
   create `publications/<pub-id> -> ../generations/<id>` -> write `journals/<attempt-id>.json`
   (`in_progress`) -> atomically `os.replace` `current -> publications/<pub-id>` -> append to
   `publications.json` -> mark journal `committed`.
2. **Topology / binding-only change / first init:** Same flow, updating added/moved/removed
   `HarnessBinding` symlinks alongside the `current -> publications/<pub-id>` swap. Because every
   Publication has a distinct `publication_id` even when `generation_id` is unchanged, pre-swap and
   post-swap crash states remain unambiguous.
3. **Crash recovery (`recover`):** If any `in_progress` journal exists, ordinary mutating commands
   refuse. `recover` inspects `current`:
   - If `current` has **not** switched to the target Publication: restore previous links, remove
     unused target Publication symlink and staging, mark journal `restored`. If the predecessor
     contains a revoked Skill, `recover` refuses; `--abandon-revoked --confirm <attempt-id>`
     detaches all managed links and `current`, records `detached_after`, and marks the journal
     `abandoned`.
   - If `current` **has** switched to the target Publication: finish remaining target links and
     append the `publications.json` entry if missing, mark journal `committed`.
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
4. **v0.5.0–v0.5.2:** Verified end-to-end, backed up and retired v0.4 (tagged `v0.4.0`), organised
   into the 5-subpackage layout on `main`, and hardened trust, concurrency, read-only Generations,
   and per-Publication crash recovery.
