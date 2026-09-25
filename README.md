# Agent Loadout

Agent Loadout will maintain a trusted Library of reviewed agent Skills and one cross-Harness
Loadout.
See the [domain glossary](CONTEXT.md) for the project-specific language.

## Rewrite status

This branch is intentionally architecture-first. The previous Python foundation was removed so the
complete system can be designed and reviewed in LikeC4 before implementation begins. There is no
runnable Agent Loadout package in this worktree yet.

The current v0.4 implementation remains runnable in the sibling `current` worktree.

Authoritative design artifacts:

- [`CONTEXT.md`](CONTEXT.md): domain vocabulary
- [`architecture/`](architecture/): modeled architecture relationships and generated views
- [`docs/rewrite-plan.md`](docs/rewrite-plan.md): invariants, persistence, lifecycle, and migration
- [`docs/adr/`](docs/adr/): consequential technical decisions
- [`docs/audit.md`](docs/audit.md): findings and accepted product-policy decisions

## Architecture model

The hand-authored LikeC4 model under [`architecture/`](architecture/) is the authoritative source
for architecture relationships and generated views. It does not replace domain language, decision
rationale, prose invariants, or future executable verification.

From the root of this `rewrite` worktree, with Node >=22.22.3 and Corepack available, install
the pinned toolchain and validate the architecture model and Markdown:

```sh
corepack pnpm install --frozen-lockfile &&
corepack pnpm run architecture:check &&
corepack pnpm run lint:md
```

Use `corepack pnpm run architecture:dev` for local interactive preview. Static-site output from
`corepack pnpm run architecture:build` is generated under `.likec4-dist/` and is not committed.

## Worktrees

```text
../current/  Current v0.4 implementation on main
./           Architecture-first rewrite on rewrite
```

Implementation resumes only after the permanent configuration, ownership, state, runtime, and
failure/recovery models are complete and reviewed.
