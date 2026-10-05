# Separate portable policy from machine-local Directory roots

- **Status:** accepted
- **Date:** 2026-09-18

## Context

Agent Loadout must identify who provides each Skill, where exact contents come from, which reviewed
contents belong in the Library, and which Harnesses receive them. Git origins are portable policy,
but absolute Directory Source roots vary by machine.

The v0.4 implementation hardcodes William's authored root and maps every owned Provider to it. The
first rewrite draft removed that name from code but placed absolute Directory roots inside
`desired.json`, making the complete desired policy machine-specific.

Runtime, state, cache, lock, shared discovery, Claude, and OMP paths have existing XDG or native
integration contracts. Making every path configurable would expand atomicity, Recovery, ownership,
and validation without a concrete second topology.

## Decision

Use two human-owned documents with no overlay or precedence stack:

```text
$XDG_CONFIG_HOME/agent-loadout/desired.json
$XDG_CONFIG_HOME/agent-loadout/locations.json
```

`desired.json` is portable policy. It contains Provider-keyed Source kinds, Git origins and soak
policy, Library selection, and the Loadout. A Directory Source contains `kind: directory` but no
absolute root.

`locations.json` is machine-local acquisition binding. Schema version 1 contains only:

```json
{
  "schema_version": 1,
  "directory_roots": {
    "local-provider": "/absolute/path/to/source-root"
  }
}
```

The key set must equal the configured Directory Providers. Values are normalised absolute POSIX
paths, including literal backslashes in machine-local directory names. This does not relax the
portable relative Skill-path grammar.
There is no fallback search, Provider-derived directory, path template, environment overlay, or
Harness/runtime topology configuration.

Tool placement derives from HOME/XDG. Shared, Claude, and OMP integration follows the supported
native contracts. The runtime geometry and `catalog.lock` path are versioned invariants rather than
user-selected paths.

Directory approvals and Generation provenance retain the exact resolved `{root, path, tree}`
subject. Moving a root requires inspection and a new provenance approval, but unchanged bytes
produce an empty content diff and require no pretend second content review. Rollback and Recovery
of retained Generations do not require the current Source root.

## Consequences

Positive:

- desired Library and Loadout policy can move between machines
- personal directory names never enter application code
- Directory roots are explicit and unambiguous
- standard runtime and Harness paths retain a small proof surface
- Source acquisition receives validated inputs instead of discovering user files

Negative:

- operators maintain a second small configuration document on machines with Directory Sources
- copying desired policy does not copy current trust; new roots require exact approval
- a future real second Source for one Provider requires a schema migration in both documents

## Alternatives

### Keep absolute roots in desired.json

Simpler parsing, but forces otherwise portable policy to diverge per machine and entangles policy
identity with checkout placement.

### Configure every installation and Harness path

Rejected as speculative. It duplicates XDG/native contracts and expands lock, staging, symlink,
cross-filesystem, and Recovery behavior.

### Derive authored roots from Provider names

Rejected because it recreates the v0.4 hardcoding defect and makes filesystem layout silently decide
Source identity.
