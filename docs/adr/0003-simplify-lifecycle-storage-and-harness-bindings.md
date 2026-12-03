# Simplify lifecycle, storage, locking, and Harness bindings

- **Status:** accepted
- **Date:** 2026-12-03
- **Supersedes:** the native-binding, two-phase bootstrap election, and orphan-reclamation sections
  of [ADR 0002](0002-separate-portable-policy-and-machine-locations.md), plus `AL-D020`–`AL-D037`
  from the earlier audit ledger.

## Context

The initial architecture-first modelling pass on `rewrite` and its prototype on
`rewrite-implementation` expanded into >16,000 lines of LikeC4 and >10,500 lines of Python before
Git acquisition, soak enforcement, native bindings, or pruning were even implemented.

Most of that complexity came from kernel-adversarial storage machinery disproportionate to a
single-user local CLI:

- a lock-free two-phase `PendingBinding`/`BoundBinding` bootstrap election (`installation.py`,
  1,023 lines);
- `/proc/self/mountinfo` + `ctypes` `FS_IOC_GETFLAGS` casefold probing and recursive
  `FinalizationFailure` close-vector envelopes (`storage.py`, 1,402 lines);
- `publications/<id>/` wrapper directories on top of `generations/<id>/`;
- a compiled operation-program VM with recursive child-attempt recovery lineages;
- external OMP CLI subprocess management even though `current/views/additions/<group>` is a
  constant path;
- an exception-based `RecordShapeError` decoder split from the `fields.py`/`LoadoutError` style.

## Decision

Keep the portable-vs-machine configuration split from ADR 0002 and the core trust/immutability
guarantees, while simplifying every overbuilt boundary on the `next` branch:

1. **Two-lock exclusion (`locks.py`, ~60 lines):** Acquire `flock` on both `state_root/catalog.lock`
   and `data_root/.lock` (`$XDG_DATA_HOME/agent-loadout/.lock`) in canonical path order, then verify
   `(data_root, state_root)` in `installation.json`. Retain `O_NOFOLLOW` pinned traversal/copying on
   untrusted Skill trees and atomic `temp -> fsync -> os.replace` writes; drop the two-phase
   election, `/proc/mountinfo` + `ioctl` casefold prover, and `FinalizationFailure` close-vector
   wrappers.
2. **Pure `HarnessBinding` only:** Every entry in `locations.json` `harness_bindings` is a pure
   `HarnessBinding(path, view)` symlink targeting
   `$XDG_DATA_HOME/agent-loadout/current/views/{shared|additions|effective}`.
   Drop `ClaudeHomeBinding`, `OmpProfileBinding`, and all external harness CLI subprocesses (OMP
   points `skills.customDirectories` once at
   `~/.local/share/agent-loadout/current/views/additions/<group>`).
3. **Direct `current -> generations/<gen-id>` + `publications.json`:** Drop `publications/<id>/`
   wrapper directories; store append-only publication history in `state_root/publications.json`.
4. **Simple per-attempt journals + idempotent `recover`:** Each `apply` writes
   `journals/<attempt-id>.json` (`in_progress -> committed | restored`). On interruption, `recover`
   inspects `current`, restores prior links (before switch) or finishes remaining steps (after
   switch), and marks the same journal resolved. No bytecode VM, recursive child-attempt lineage,
   or synthetic mid-recovery revoked-predecessor generation builder.
5. **Unified `fields.py` + `LoadoutError` codec style:** Reuse `fields.py` (`Field`, `RecordSpec`,
   `Address`), shared `records.py` validators, explicit `encode_*`, and `LoadoutError` return
   values across all config and state JSON files.
6. **Dual-mode CLI UX:** Fast interactive `review` (with `--approve <name>` and opt-in
   `--write-desired`), `apply`, and `rollback` for terminal use, backed by the same saved-ID
   `prepare` and `plan` engine for async/agent handoffs. Replace `orphans.py` with ordinary
   confirmed `prune`.
7. **Lean LikeC4 model:** Keep LikeC4 strictly at module, store, and high-level flow granularity
   (~400 lines, 5 views, zero function inventories or nested `alt` trees).

## Consequences

Positive:

- Target codebase drops from a ~25–35k-line trajectory to ~3.5–5k lines of idiomatic Python 3.14.
- Zero external harness CLI subprocesses or hardcoded harness names in code.
- Concurrent agents (including misconfigured `XDG_STATE_HOME`/`HOME` races) remain serialized.
- Every real security guarantee (`O_NOFOLLOW`, v2 tree hashing, explicit Review, Git soak +
  `clock_floor`, sticky revocations, atomic `current` swap, crash recovery) is preserved.

Negative:

- Operators configure OMP's single stable `current/views/additions/<group>` path once manually.
- If a skill is revoked while an interrupted publish is pending recovery, `recover` refuses to
  restore it and directs the operator to remove it from `desired.json` and publish clean state.

## Alternatives

### Keep polishing `rewrite-implementation` in place

Rejected because the bulk came from the over-specified storage/bootstrap/VM contracts rather than
local style issues; polishing it would still leave a disproportionate ~25k-line storage engine.

### Drop LikeC4 entirely

Rejected because a small module/store/flow LikeC4 model (~400 lines) genuinely helps interactive
architecture-first planning without causing drift once function inventories are excluded.
