# Changelog

All notable changes to Agent Loadout are documented in this file.

## [0.7.0] - 2026-12-27

- Added `agent-loadout attach` and `detach` for managing project-local Addition set symlinks.
- `check` now compares individual Git Skills with cached HEAD, including moves, renames, removals
  and explicit retention reasons. Use `check --fetch` for an uncached revision without starting
  soak or saving the download.
- Compare exact installed Skill origins during Review. Inspect retained diffs with
  `review <prep-id>` before confirming. Refuse missing or changed material and invalid proposals.
- Keep `desired.json` schema 2 and `tree_sha256` while writing readable, indented policy.
  Use `--expose additions/shared` for a group named `shared` or `--expose loadout.shared` globally.
- Show the exact exposure and binding changes before Apply. Refuse stale selections and missing
  owned links, avoid publishing no-ops, and keep Rollback offline even after pruning.
- Fix revoked Recovery across binding retargets, empty first Publications, overlapping XDG roots,
  Git clock rollback checks, and upstream checks run from another repository.
- Improved `README.md` layout, hardened CI permissions and concurrency, added Dependabot config
  with 7-day cooldowns, and updated `pnpm` (`12.30.1`), `markdownlint-cli2` (`0.25.0`), and
  `katex` (`0.19.1`).

## [0.6.1] - 2026-12-11

### Added

- `review --expose <shared|group>` (paired with `--write-desired` or `--propose`) to expose
  approved Skills in `loadout.shared` or a named addition set without manual JSON edits.
- `loadout_changed` flag and `~ loadout exposure updated` summary line on `plan` and `apply` when
  Loadout exposure changes independently of Library content.

### Changed

- Organised the CLI into `cli/` (`commands.py` + `output.py`) matching every other subpackage,
  with typed `TypedDict` payloads and zero `cast(...)` calls in CLI formatting.
- Allowed `--json` after any subcommand as well as before it, clarified `status` publication
  wording, printed `Review with:` hints after `prepare`, and warned when `--write-desired` writes
  unexposed Skills without `--expose`.
- Standardised Python docstrings across `src/` and `tests/` to start below `"""`, greedily wrapped
  to 100 columns, and updated three stale `v2` docstrings to `v3`.
- Updated `likec4` (`1.61.1`) and `markdownlint-cli2` (`0.24.2`) devDependencies.

## [0.6.0] - 2026-12-05

### Changed

- **Tree-hash v3 (canonical read-only modes):** Stripped write bits (`mode & ~0o222`) directly in
  `core/integrity.py` so Source trees and read-only installed Generations
  share one single verified identity end-to-end (removing the split `installed_tree` dual-hash
  plumbing and `ignore_write_bits` diff flag). Changes in read or execute bits still affect
  identity.
- **Modularity & cohesion cleanup:**
  - Split `lifecycle/publications.py` out of `lifecycle/plans.py`.
  - Organised the CLI into `cli/` (`commands.py` + `output.py`) matching every other layer
    subpackage.
  - Consolidated `current -> publications/<pub-id> -> ../generations/<gen-id>` symlink parsing into
    one shared `read_current_target` helper in `storage/filesystem.py`.

### Fixed

- **Crash-idempotent `--abandon-revoked`:** `recover --abandon-revoked --confirm <attempt-id>` now
  records `detached_after` before unlinking `current` and accepts an already-unlinked `current` on
  retry.
- **Explicit `./<path>` selector disambiguation:** Prevented double-resolution ambiguity in
  interactive `review` when one Skill's name collides with another Skill's path, and allowed
  explicit `./<path>` selectors to address any Skill unambiguously.
- **Full-window prune verification & read-only installation pairing:** `apply_prune` now re-verifies
  the full `keep_recent` retention window under lock, and read-only `status`, `verify`, `plan`, and
  `prune` preview immediately refuse mismatched `(data_root, state_root)` installations.

## [0.5.2] - 2026-12-04

### Fixed

- **Prune TOCTOU & bidirectional installation pairing:** Confirmed `prune` now selects candidates
  inside the two-lock guard, `apply_prune` re-verifies live retention under lock (refusing
  `STALE_PLAN`), and `locks.py` records and checks `(data_root, state_root)` on both
  `state_root/installation.json` and `data_root/installation.json` (refusing unpaired pre-existing
  data roots).
- **Review lost-update race:** `review` now reads `desired.json`, derives the proposed policy, and
  writes under the same lock guard (reloading `desired.json` under lock after interactive prompts),
  preserving concurrent Library updates.
- **Review authority & ambiguous selectors:** `--json` no longer skips human confirmation on
  interactive `review`; selectors matching one Skill's name and another Skill's path are rejected as
  ambiguous; interactive review prints every selected subject including provenance-only relocations.
- **Explicit per-Publication atomic identity:** `current` now points to
  `publications/<pub-id> -> ../generations/<gen-id>` so binding-only changes (unchanged
  `generation_id`) are unambiguously distinguishable before and after `current` swap during crash
  recovery.
- **Revoked predecessor recovery escape hatch:** Added explicitly confirmed
  `recover --abandon-revoked --confirm <attempt-id>` to detach managed links and `current`, record
  `detached_after` in `publications.json`, and unblock publishing a clean `desired.json` while
  keeping revocations sticky.
- **Truly read-only installed Generations:** Stripped write bits (`0o444`/`0o555`) across installed
  Generations (files, directories, `generation.json`, and `views/`), keeping executable scripts at
  `0o555`, binding the frozen `installed_tree` v2 hash in `generation.json`, and enforcing read-only
  permissions in `verify`.

### Changed

- Standardised active code identifiers, CLI diagnostics, and documentation on Australian English
  (`authorise`, `summarise`, `normalised`, `materialise`, `finalise`, `uninitialised`, `serialised`,
  `organised`).

## [0.5.1] - 2026-12-03

### Added

- `agent-loadout check [provider]` command querying upstream Git `HEAD` over hardened HTTPS without
  fetching or auto-approving.
- `--version` flag reporting installed package version.
- Clean, scannable terminal formatting for all CLI commands (keeping `--json` canonical for scripts
  and agents), including `new` / `changed` / `unchanged` summaries on `prepare` and `review`.
- Automated GitHub Actions CI workflow running `unittest`, `ruff`, strict `pyright`, LikeC4
  validation/formatting, and `markdownlint-cli2`.

### Changed

- Split `storage/` (`filesystem.py`, `locks.py`) out of `sources/` (`git.py`, `reader.py`) for a
  strict 5-layer package hierarchy (`cli` -> `lifecycle` -> `review` -> `sources` -> `storage` ->
  `core`).
- Excluded active Git revisions in `desired.json` from `status` `pending_soaks`.

## [0.5.0] - 2026-12-03

### Added

- Schema-2 portable `desired.json` and machine-local `locations.json` with pure
  `HarnessBinding(path, view)` symlinks and zero hardcoded harness CLIs.
- 100% XDG-pure placement (`config`, `state`, `cache`, `data`) with immutable layout-4
  `generations/<id>/`, direct atomic `current` swap, append-only `publications.json`, and
  per-attempt crash recovery (`journals/<attempt-id>.json`).
- Hardened bare-mirror Git object streaming (`sources/git.py`) and local `observations.json` soak
  enforcement with monotonic `clock_floor` (`review/observations.py`).
- Dual-mode interactive and saved-ID CLI (`prepare`, `review`, `revoke`, `plan`, `apply`,
  `rollback`, `recover`, `verify`, `prune`, `status`).

## [0.4.0] - 2026-09-18

- Initial modular loadout manager with v2 tree hashing and `~/.agents/` runtime catalogs.
