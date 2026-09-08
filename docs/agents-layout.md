# `~/.agents` Ownership Map

`~/.agents` contains authored agent material and the generated files that harnesses discover. Agent
Loadout code, caches, locks, and rollback transactions live elsewhere.

## Authored material

- `principles/` is William-authored guidance.
- `research/` contains supporting research and reference material.
- `skill-sources/william/skills/` is the authoritative source for William-owned skills. Publish
  changes through Agent Loadout.
- `skill-catalog.json` is Agent Loadout's published desired state. Edit the XDG configuration copy
  instead.
- `skill-evidence.json` is Agent Loadout's published provenance evidence. Edit the XDG configuration
  copy instead.

## Generated runtime material

- `skill-bundles/` contains Agent Loadout's immutable installed snapshots. Never edit them in place.
- `skills/` is the universal generated catalog. Never edit its links manually.
- `skill-adapters/` contains generated harness additions. Never edit its links manually.

## Material kept elsewhere

```text
Agent-Loadout Git repository       CLI code, schemas, tests, and tool research
~/.config/agent-loadout/           desired catalog and evidence
~/.local/state/agent-loadout/      persistent lock and one rollback generation
~/.cache/agent-loadout/sources/    re-fetchable pinned third-party repositories
uv tool environment                installed CLI and dependencies
~/.local/bin/agent-loadout         PATH-visible console entry point
```

Do not add ad hoc backups, tool source, third-party caches, migration scripts, or generated reports
under `~/.agents`. Preserve a recovery generation through Agent Loadout state rather than creating
manual sibling backups.
