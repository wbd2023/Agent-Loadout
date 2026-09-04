# Migration from Agent Policy Staging

This one-time cutover moves the verified v3 inputs and operational state into Agent Loadout's
permanent paths without changing live skill bundles or harness discovery.

## Preconditions

- Live publication is exactly
  `e82685096b1caa3a5bbac05b70d6b04ab5c539a29f2c07c30f00ec623229412f`.
- The current rollback transaction is complete.
- The old publisher and the new Agent Loadout lifecycle are idle.
- uv is installed and available on `PATH`.
- Every destination is absent; the migration never merges or overwrites directories.

## Transaction

`tools/migrate_from_staging.py`:

1. Acquires the old catalog lock and a migration lock.
2. Verifies the old publisher's exact live publication identity.
3. Stages and hash-checks desired documents, William sources, pinned third-party Git repositories,
   and the current rollback transaction.
4. Stages the `~/.agents` ownership map and repairs the principles research location.
5. Publishes each absent destination with no-replace renames.
6. Acquires the new persistent lifecycle lock before installing the CLI.
7. Installs the repository editably with `uv tool install --editable .`.
8. Invokes the exact executable reported by `uv tool dir --bin`.
9. Requires installed `verify` to report the expected publication and `plan` to report no changes.
10. Retires the old publisher while both lifecycle locks remain held. The now-inert old lock and
    one-time migration lock remain until final cleanup so no held inode is unlinked prematurely.

The migration copies before retiring. Before the old publisher is removed, a failure uninstalls the
new CLI and removes every target created by that attempt. Original desired documents, sources,
rollback state, and runtime trees remain available. Inspect the reported error before retrying.

## After cutover

- Commit the final Agent Loadout repository.
- Replace the editable uv installation with a built snapshot from the committed source.
- Re-run `agent-loadout validate`, `plan`, and `verify` outside the checkout.
- Remove copied legacy sources and state only after the new command and rollback path are verified.
- Delete the exact `retiredPublisher` path returned by the migration after the installed command and
  new rollback state are verified.
- Delete the inert old lock and migration lock after the old publisher and migration script are no
  longer executable.
- Remove this migration document and script from the working tree; Git history retains the cutover.
