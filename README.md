# Agent Loadout

Agent Loadout reconciles a reviewed skill catalog into the discovery layouts used by local agent
harnesses. It treats fetched repositories as candidates, provider bundles as immutable installed
artifacts, and runtime catalogs as generated output.

## Interface

```text
agent-loadout validate
agent-loadout hashes --format json
agent-loadout plan
agent-loadout apply --confirm <publication-id>
agent-loadout verify
agent-loadout rollback --confirm <transaction-name>
agent-loadout recover <transaction-name> --confirm <transaction-name>
```

`validate` and `plan` do not modify live state. `apply` stages complete bundles and runtime roots,
creates a guarded rollback generation, rechecks the preimage, and swaps each discovery root
atomically. Its publication identity includes output-layout version 2 and tree-hash version 2.
`hashes` reports the current version-2 source digests without editing the catalog or review
evidence. `verify` checks desired documents, source Git objects, installed hashes, runtime links,
and harness configuration. `rollback` refuses drift and preserves the displaced post-state.

## Data placement

Agent-authored and active material remains under `~/.agents`:

```text
~/.agents/skill-sources/william/skills/  William-owned sources
~/.agents/skill-bundles/                 installed provider snapshots
~/.agents/skills/                        universal shared catalog
~/.agents/skill-adapters/                generated harness output
~/.agents/skill-catalog.json             published desired state
~/.agents/skill-evidence.json            published provenance evidence
~/.agents/principles/                     authored principles
~/.agents/research/                       supporting research
```

Shared skill references remain rooted at `~/.agents/research`; generated adapters do not relocate
that path.

Tool configuration, state, and cache follow XDG conventions:

```text
~/.config/agent-loadout/                  desired catalog and evidence
~/.local/state/agent-loadout/catalog.lock persistent advisory-lock inode
~/.local/state/agent-loadout/publications guarded rollback generations
~/.cache/agent-loadout/sources/           re-fetchable pinned Git repositories
```

Retain the latest verified recovery generation. The current implementation does not automatically
prune superseded generations; remove them explicitly after rollback/reapply verification.

The desired catalog has five shared skills, 59 OMP additions, and 12 Claude additions. These are
logical memberships. OMP already discovers `~/.agents/skills`, so
`~/.agents/skill-adapters/omp` contains its 59 additions. For Claude's personal discovery,
`~/.agents/skill-adapters/claude` materializes its effective 17 skills (five shared plus 12
additions), and `~/.claude/skills` is the single relative symlink
`../.agents/skill-adapters/claude`.

Claude 2.1.259 was observed discovering the root symlink at startup. Restarting Claude after a
topology replacement is safest; no watcher retarget behavior is promised.

### Shared discovery checks

- Codex CLI 0.114.0: a fresh app-server `skills/list` request from `/tmp` returned all five shared
  skills enabled in user scope, with no discovery errors. Its two bundled system skills were
  separate from the shared catalog.
- Gemini CLI 0.57.0: `gemini skills list` from an empty, untrusted directory returned all five shared
  skills enabled at `~/.agents/skills`. No additional adapter or trust-setting change was needed.

These checks exercise native discovery, not model-trigger selection or skill execution. Gemini
0.1.4 lacks Agent Skills support; use a compatible client rather than changing the catalog layout.

## Source safety

Agent Loadout reads third-party skills from pinned Git object trees with replacement objects disabled
and replacement refs rejected. Dirty, ignored, untracked, or skip-worktree files cannot enter a
publication. Source trees containing symlinks or unsupported entries are rejected.

Fetching discovers candidates but never activates them. Review evidence is bound to complete tree
hashes, and publication requires the exact plan identity. A soak period provides detection time but
does not make a persistent malicious update safe.

## Recovery

`rollback` restores the latest completed transaction only when its recorded post-state still
matches. It reads the transaction's published documents, so editing the next desired configuration
does not disable rollback.

`recover` restores a retained failed or interrupted transaction. It requires the exact transaction
name both as its argument and in `--confirm`. Recovery validates the backup and accepts only the
recorded failed state or a valid interrupted-operation prefix; unrelated live changes are refused.
Interrupted restoration can be resumed from its durable journal. Transactions with unknown formats
are rejected without editing their records rather than guessed at.

Retain the original transaction and displaced entries on failure. Do not edit its journal, delete
its backup, or use manual file replacement to bypass recovery guards.

## Installation

From the repository root, install a fixed package snapshot:

```sh
uv tool install .
```

Use `uv tool install --editable .` only when intentionally developing the operational command.
After development, replace it with `uv tool install --reinstall .`; ordinary source edits then no
longer change the installed CLI.

uv stores the isolated environment in its persistent tool directory and exposes the
`agent-loadout` console script through its executable directory, normally `~/.local/bin` on Linux.
Use `uv tool dir` and `uv tool dir --bin` to inspect the actual locations.

The installed distribution includes both JSON schemas. Print either with:

```sh
agent-loadout schema catalog
agent-loadout schema evidence
```

## Development

```sh
uv run python -m unittest discover -s tests -v
```

The implementation uses only the Python standard library. It is divided into document/model,
filesystem/integrity, source, runtime/planner, staging/transaction, manager, and CLI modules under
`src/agent_loadout`. Use the installed `agent-loadout` command. See `docs/` for architecture,
placement, and update-security rationale.

See the [domain glossary](CONTEXT.md) for the project-specific language used in design and
implementation discussions.

The [rewrite plan](docs/rewrite-plan.md) specifies the proposed replacement architecture and clean
migration. It does not describe the current v0.4.0 runtime.
