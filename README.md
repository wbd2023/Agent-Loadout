# Agent Loadout

Agent Loadout maintains a trusted Library of reviewed agent Skills and one cross-Harness Loadout. See
[the domain glossary](CONTEXT.md) for the project-specific language.

## Rewrite branch status

This branch is the clean-slate replacement described by the
[rewrite plan](docs/rewrite-plan.md). The current implementation remains runnable in the sibling
`current` worktree. This branch currently implements the strict domain and record foundation only; it
does not publish or modify live Harness state.

Implemented records:

- human-owned `desired.json`
- private `reviews.json`
- private `observations.json`
- strict packaged JSON Schemas
- pure one-shot conversion of v0.4 catalog and evidence records

## Interface

```text
agent-loadout validate [--format text|json]
agent-loadout schema <desired|reviews|observations>
```

`validate` parses all three foundation records and proves that every selected Library Skill has an
exact approval and is not revoked. It does not inspect Sources or mutate state.

Running `agent-loadout` without a subcommand is equivalent to text validation.

## Record placement

```text
$XDG_CONFIG_HOME/agent-loadout/desired.json
$XDG_STATE_HOME/agent-loadout/reviews.json
$XDG_STATE_HOME/agent-loadout/observations.json
```

Relative XDG directory values are ignored in favor of the standard directories beneath `$HOME`.

## Development

The Python runtime requires Python 3.12 and uses only the standard library.

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
uvx ruff check .
uvx ruff format --check .
```

## Architecture model

The hand-authored LikeC4 model under [`architecture/`](architecture/) is the authoritative source for
architecture relationships and generated views. Domain language remains in `CONTEXT.md`; decisions
and rationale remain in [`docs/adr/`](docs/adr/).

Install the pinned development toolchain and validate the model:

```sh
npm install
npm run architecture:check
```

Use `npm run architecture:dev` for local interactive preview. Static-site output from
`npm run architecture:build` is generated under `.likec4-dist/` and is not committed.

Architecture decisions and open findings are recorded in [the audit ledger](docs/audit.md). The
historical architecture documents describe the v0.4 implementation until the replacement is
complete and verified.
