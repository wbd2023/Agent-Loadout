# `~/.agents` Ownership Map

> **Status:** Current v0.4 ownership map, retained for manual changeover. It does not define the
> accepted rewrite layout or require automated conversion.

`~/.agents` contains authored agent material and the generated files that harnesses discover. Agent
Loadout code, caches, locks, and rollback transactions live elsewhere.

## Authored material

- `principles/` is William-authored guidance.
- `research/` contains supporting research and reference material. Shared skill references remain
  rooted at `~/.agents/research`; generated adapters do not relocate that path.
- `skill-sources/william/skills/` is the authoritative source for William-owned skills. Stage
  changes for Agent Loadout to hash and publish; do not install them manually.
- `skill-catalog.json` is Agent Loadout's published desired state. Edit the XDG configuration copy
  instead.
- `skill-evidence.json` is Agent Loadout's published provenance evidence. Edit the XDG configuration
  copy instead.

## Generated runtime material

- `skill-bundles/` contains Agent Loadout's immutable installed snapshots. Never edit them in place.
- `skills/` is the generated five-skill shared catalog. Never edit its links manually.
- `skill-adapters/` is generated harness output, selected by native discovery rather than a general
  inheritance or plugin framework. OMP's adapter has its 59 logical additions because it already
  discovers `skills/`. Claude's adapter materializes its effective 17 skills: five shared and 12
  logical additions.
- `~/.claude/skills` is the single relative symlink `../.agents/skill-adapters/claude`.

Publication identity uses output-layout version 2 and tree-hash version 2. Use
`agent-loadout recover` for supported failed or interrupted transactions rather than manually
manipulating published files; unknown transaction formats are rejected without editing their
records.
Claude 2.1.259 was observed discovering its root symlink at startup; restart after a topology
replacement is safest. No watcher retarget behavior is promised.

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
