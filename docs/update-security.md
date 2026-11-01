# Update Security

> **Status:** Current v0.4 security behavior, retained as historical/manual-changeover reference.
> The accepted rewrite contract is in `docs/rewrite-plan.md`, `docs/adr/` and the LikeC4 model.

## Trust model

A fetched repository is an untrusted candidate. A pinned Git revision identifies bytes but does not
make those bytes safe. `SKILL.md` is executable prompt authority, and bundled scripts may execute
code with the invoking agent's permissions.

The active installation must never follow a moving branch or working tree. Agent Loadout reads the
reviewed revision directly from Git objects, copies approved trees into immutable provider bundles,
and publishes runtime links only after complete validation.

## Update sequence

1. Fetch the expected repository without changing installed bundles.
2. Select an immutable candidate revision.
3. Enforce the configured minimum-age soak period.
4. Reject replacement refs, symlinks, unsupported modes, and paths outside the approved skill root.
5. Diff every changed instruction, script, reference, asset, and executable bit.
6. Bind review evidence and the publication plan to complete tree hashes.
7. Require the exact plan identity before publication.
8. Build complete provider bundles and runtime roots beside live paths.
9. Recheck desired bytes, source objects, harness configuration, and the live preimage.
10. Publish atomically, verify actual runtime state, and retain one guarded rollback generation.

## What automation may do

Automation may fetch, identify candidates, enforce age thresholds, calculate diffs, validate paths,
and produce a plan. It must not activate fetched instructions without review and hash-confirmed
publication.

A soak period reduces exposure to quickly detected compromises. It does not prevent a persistent
malicious revision from eventually becoming old enough; content review remains required.

## Digest framing

Tree-hash version 2 distinguishes file contents, directory structure, modes, and symlink targets
with explicit node framing. The publication identity records that fixed hash version.
`agent-loadout hashes` reports current digests without modifying review evidence, configuration, or
published runtime state.

The CLI does not schedule upstream fetches or enforce a soak period itself. Those are review/update
policy steps; do not infer approval from a successful digest calculation.
