# Agent Loadout

Agent Loadout reconciles a reviewed skill catalog into the discovery layouts used by local agent
harnesses. It treats fetched repositories as candidates, provider bundles as immutable installed
artifacts, and runtime catalogs as generated output.

## Interface

```text
agent-loadout validate
agent-loadout plan
agent-loadout apply --confirm <publication-id>
agent-loadout verify
agent-loadout rollback --confirm <transaction-name>
```

`validate` and `plan` do not modify live state. `apply` stages complete bundles and runtime roots,
creates a guarded rollback generation, rechecks the preimage, and swaps each discovery root
atomically. `verify` checks desired documents, source Git objects, installed hashes, runtime links,
and harness configuration. `rollback` refuses drift and preserves the displaced post-state.

## Data placement

Agent-authored and active material remains under `~/.agents`:

```text
~/.agents/skill-sources/william/skills/  William-owned sources
~/.agents/skill-bundles/                 installed provider snapshots
~/.agents/skills/                        universal shared catalog
~/.agents/skill-adapters/                harness-specific additions
~/.agents/skill-catalog.json             published desired state
~/.agents/skill-evidence.json            published provenance evidence
~/.agents/principles/                     authored principles
~/.agents/research/                       supporting research
```

Tool configuration, state, and cache follow XDG conventions:

```text
~/.config/agent-loadout/                  desired catalog and evidence
~/.local/state/agent-loadout/catalog.lock persistent advisory-lock inode
~/.local/state/agent-loadout/publications guarded rollback generations
~/.cache/agent-loadout/sources/           re-fetchable pinned Git repositories
```

Retain the latest verified recovery generation. The current implementation does not automatically
prune superseded generations; remove them explicitly after rollback/reapply verification.

Claude's native `~/.claude/skills` directory is a generated materialization of the universal set and
its Claude adapter. OMP consumes `~/.agents/skills` plus `~/.agents/skill-adapters/omp`.

## Source safety

Agent Loadout reads third-party skills from pinned Git object trees with replacement objects disabled
and replacement refs rejected. Dirty, ignored, untracked, or skip-worktree files cannot enter a
publication. Source trees containing symlinks or unsupported entries are rejected.

Fetching discovers candidates but never activates them. Review evidence is bound to complete tree
hashes, and publication requires the exact plan identity. A soak period provides detection time but
does not make a persistent malicious update safe.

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
python3 -m unittest discover -s tests -v
```

The implementation uses only the Python standard library. See `docs/` for architecture, placement,
and update-security rationale.
