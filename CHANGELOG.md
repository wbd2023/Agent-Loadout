# Changelog

All notable changes to Agent Loadout are documented in this file.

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
