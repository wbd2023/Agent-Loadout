# Adopt LikeC4 for architecture modeling

- **Status:** accepted
- **Date:** 2026-09-16

## Context

Agent Loadout's rewrite has several related architectural projections: domain flow, module
ownership, persistence, runtime Harness discovery, update and Review preparation, Publication,
Rollback, and Recovery. Maintaining these as separate hand-authored diagrams would duplicate
relationships and make drift difficult to detect during AI-assisted changes.

LikeC4 provides one text model with named filtered and dynamic views, validation, local preview, and
portable exports. Adoption adds a pinned Node toolchain and another representation that must remain
synchronized with code and prose.

## Decision

Adopt [LikeC4](https://likec4.dev/) in the rewrite branch as the authoritative source for
architecture diagrams and model relationships.

- Pin LikeC4 and pnpm in the repository package manifest and commit the pnpm lockfile.
- Commit one small project configuration and hand-authored `.c4` sources.
- Model responsibility owners, significant domain types, structural contracts and selected runtime
  collaborations. Omit scalar validators and exhaustive class/function inventories.
- Nest implementation detail beneath its existing owner and derive navigable views from one model.
- Distinguish implemented capabilities, partial modules and planned workflows locally in the model.
- Validate and format the model through repository-owned pnpm commands.
- Update the model in the same change that alters represented architecture.
- Ignore generated diagrams, screenshots, and static-site output by default.

LikeC4 does not replace `CONTEXT.md`, this ADR collection, prose invariants, the rewrite plan while
it remains active, or executable verification.

The Node toolchain uses pnpm for dependency installation and repository scripts. Its lockfile
replaces the earlier npm lockfile.

## Consequences

Positive:

- architectural relationships have one model source
- several audience- and workflow-specific views can be derived consistently
- local interactive exploration and model validation become available
- AI-assisted changes have an explicit architecture artifact to inspect and update

Negative:

- the Python CLI gains a Node-based development toolchain
- contributors must understand the LikeC4 DSL
- model drift becomes a review responsibility
- upgrades require release, Node-engine, model, and view review

Remove LikeC4 if the model repeatedly drifts, becomes ceremonial, or no longer informs design and
review.

## Alternatives

### Markdown and Mermaid

Lower tooling cost and better inline rationale, but several diagrams would duplicate model facts and
provide no shared architecture validation.

### Structurizr DSL

More prescriptive C4 semantics, but still adds a second toolchain and is less aligned with the
desired flexible model and interactive view workflow.

### Generated diagrams only

Rejected because generated output is a representation, not an editable source of architectural
truth.

## Evidence

- [LikeC4 documentation](https://likec4.dev/)
- [LikeC4 repository](https://github.com/likec4/likec4)
- [C4 model](https://c4model.com/)
- [Structurizr DSL](https://docs.structurizr.com/dsl)
- William's shared LikeC4 research at `~/.agents/research/likec4.md`
