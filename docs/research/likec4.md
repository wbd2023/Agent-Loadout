# LikeC4 fit assessment

**Decision date:** 2026-09-16.

**Scope:** architecture documentation for the small Python Agent Loadout CLI and its rewrite,
not the Loadout's runtime model. External statements below link to first-party sources. Facts
marked **version-sensitive** must be rechecked before adoption.

## What LikeC4 is

[LikeC4](https://github.com/likec4/likec4) is an MIT-licensed architecture-as-code
language and toolchain: authored `.c4`/`.likec4` files are merged into one model, from
which diagrams and a web application are generated. A source can contain `specification`,
`model`, `views`, and `global` blocks ([DSL introduction](https://likec4.dev/dsl/intro/)).

It is *inspired by* C4 and Structurizr, rather than an implementation of a compulsory C4
vocabulary: users define element and relationship kinds and may use any nesting depth
([project README](https://github.com/likec4/likec4#what-is-likec4-why-like)). By contrast,
the C4 model's canonical static levels are system context, container, component, and code;
it also defines landscape, dynamic, and deployment diagrams
([C4 model](https://c4model.com/diagrams)). Thus LikeC4 can represent those levels, but
Agent Loadout would need to choose and maintain its own notation rather than receive C4
governance for free.

### Model and diagram mechanics

- A model is hierarchical elements with identifiers, kind, optional summary/description, tags,
  links, and string metadata; nested elements have qualified names
  ([model](https://likec4.dev/dsl/model/)). Relationships use directed `->` or bidirectional
  `<->`, may have a kind, title, technology, tags, links, metadata, and can link to a dynamic
  view ([relationships](https://likec4.dev/dsl/relationships/)).
- Tags are model metadata that view predicates can select. Styling applies by
  element/relationship kind, individual model item, or per view; it includes shape, colour,
  icon, size, borders, and relationship arrows/lines
  ([styling](https://likec4.dev/dsl/styling/)). This is more expressive than a small Mermaid
  diagram, but creates a second, specialized language and visual policy.
- A named view is a projection of the model, selected and styled by predicates. Scoped views,
  inherited/extended views, groups, filters by kind/tag/metadata, and auto-layout permit
  several diagrams from one model; view names also become export filenames and shared URLs
  ([views](https://likec4.dev/dsl/views/),
  [predicates](https://likec4.dev/dsl/views/predicates/)). Changes to model facts regenerate
  affected views rather than requiring duplicated diagram definitions.
- A dynamic view records a particular scenario without adding those interactions to the
  persistent model. It supports diagram and sequence variants plus parallel, optional, loop,
  alternative, and try/catch/finally flow blocks
  ([dynamic views](https://likec4.dev/dsl/views/dynamic/)). A separate deployment model defines
  hierarchical physical nodes, `instanceOf` logical elements, and deployment-specific
  relationships; deployment views project those nodes and instances
  ([deployment model](https://likec4.dev/dsl/deployment/model/),
  [deployment views](https://likec4.dev/dsl/deployment/views/)).
- All files inside a project are merged; `extend` can enrich elements and relationships in
  separate files. A project can include outside directories, share a specification, or import
  named elements from another LikeC4 project
  ([extension](https://likec4.dev/dsl/extend/),
  [configuration](https://likec4.dev/dsl/config/),
  [multi-project imports](https://likec4.dev/dsl/config/multi-projects/#import-elements)). For
  this single CLI, one small project is preferable; imports and multi-project partitioning would
  be needless machinery.

## Tooling, outputs, and delivery

- The CLI provides local hot-reload preview, static-site build, validation, formatting/check
  mode, PNG/JPEG/JSON/Draw.io export, and Mermaid/DOT/D2/PlantUML generation
  ([CLI](https://likec4.dev/tooling/cli/)). PNG/JPEG export starts a local server and uses
  Playwright; it is therefore materially heavier than text-only Mermaid generation
  ([CLI export](https://likec4.dev/tooling/cli/#export-to-png)).
- `build` emits a static Vite site, including a relocatable single-file option. LikeC4 also
  offers a Vite plugin, generated React components, and Web Components; these are embedding
  routes for a web documentation site, not an advantage for the present Python CLI
  ([CLI build](https://likec4.dev/tooling/cli/#build-static-website),
  [package README](https://github.com/likec4/likec4/tree/main/packages/likec4#vite-plugin)).
  The 1.59.3 release additionally introduced `export markdown`, producing GitHub-flavoured
  Markdown with embedded Mermaid
  ([release notes](https://github.com/likec4/likec4/releases/tag/v1.59.3)).
- An official VS Code extension supplies diagnostics, semantic highlighting, preview/editing,
  navigation, rename, and an MCP server; a standalone `@likec4/lsp` supports other editors,
  with documented Neovim, Emacs, and JetBrains integrations
  ([editors](https://likec4.dev/tooling/editors/)). Browser-oriented editing is available
  through the universal VS Code extension and documented `github.dev`/`vscode.dev` examples,
  while the local browser UI is served by `likec4 serve`
  ([editors](https://likec4.dev/tooling/editors/),
  [CLI preview](https://likec4.dev/tooling/cli/#preview-diagrams)).
- CI can call the CLI directly or use the official `likec4/actions` GitHub Action for build,
  PNG export, and code generation
  ([GitHub Actions](https://likec4.dev/tooling/github/),
  [action definition](https://github.com/likec4/actions/blob/main/action.yml)). A static site
  can be published to Pages or any Vite-compatible static host
  ([static-site guide](https://likec4.dev/guides/static-website/)).
- **Version-sensitive runtime:** current npm metadata for `likec4@1.59.3` declares
  `node >=22.22.3` ([npm registry metadata](https://registry.npmjs.org/likec4/1.59.3)), whereas
  portions of the website still say Node 20+
  ([package README](https://github.com/likec4/likec4/tree/main/packages/likec4#install)). Treat
  the package `engines` field of the pinned release as authoritative for an installation. Docker
  is an alternative, but its official image adds Node, Graphviz, Playwright, and the CLI
  ([Docker guide](https://likec4.dev/tooling/docker/)).

## Source control and maintenance posture

**Recommended repository boundary if ever used:** commit the hand-authored
`likec4.config.json` and small `.c4` sources, plus the pinned npm manifest and lockfile.
Treat exported PNG/JPEG, Draw.io, generated Mermaid/DOT/D2/PlantUML, static `dist/`, and
generated React/Web Components as build outputs: ignore them unless a particular rendered
artifact is deliberately reviewed and published. Do not make both a `.c4` model and manually
edited generated diagrams authoritative. The CLI's named views make intentional checked-in
export names possible, but they do not make binary artifacts a better source of truth
([views](https://likec4.dev/dsl/views/)).

The source is public under MIT ([license](https://github.com/likec4/likec4/blob/main/LICENSE)).
At the assessment point, the GitHub project was created in 2023, was not archived, had recent
pushes, and published immutable `v1.59.3` on 2026-09-02; that release spans DSL, exports,
manual layout, MCP, and editor fixes
([repository metadata](https://api.github.com/repos/likec4/likec4),
[release](https://github.com/likec4/likec4/releases/tag/v1.59.3)). **Inference:** these are
credible signs of active maintenance, but frequent feature work plus the Node-version
documentation mismatch make pinning and upgrade review necessary; they are not a promise of
API, DSL, or output stability.

## Fit for Agent Loadout

### Markdown plus Mermaid today

- Plain text already holds the glossary, audit ledger, and rewrite plan; readers need no new
  runtime.
- A small CLI can state its state machine, files, ownership, and decisions directly beside their
  rationale. Mermaid covers the few relationship diagrams.
- Git-renderable Markdown and Mermaid work without a server. The accepted domain language and
  audit remain authoritative prose.

### LikeC4

- `.c4` remains text, but readers and agents need DSL knowledge; useful editor/LSP support
  exists.
- It is strong when one normalized model must drive many filtered, dynamic, and deployment
  views. No evidence establishes that the present CLI needs that multiplicity.
- It introduces a Node 22+ toolchain or Docker, package pinning, an additional model/style
  vocabulary, and optional browser/Playwright CI.
- It can build and host interactive diagrams and now generate Markdown/Mermaid, but that makes
  LikeC4 a generator before Markdown is consumed.
- A parallel architecture model could drift from the rewrite plan, audit ledger, and code unless
  an owner and update rule are introduced.

Structurizr DSL is the more prescriptive nearby alternative: its official DSL has explicit
software-system/container/component/deployment constructs and C4-specific view types, modular
`!include`, validation, and exports to PlantUML, Mermaid, DOT, and others
([DSL language](https://docs.structurizr.com/dsl/language),
[includes](https://docs.structurizr.com/dsl/includes),
[CLI](https://docs.structurizr.com/cli)). That is a reason to consider it only if strict
canonical C4 semantics become the goal; it does not remove the extra-toolchain/second-model
cost for this small Python project.

### Unresolved or version-sensitive facts

- Whether Agent Loadout will gain multiple independently useful audiences/views, physical
  deployment topology, or a web documentation surface is a product decision, not established by
  the current rewrite documents.
- Exact CLI command names, Node support, generated Markdown filename/location, export fidelity,
  and action/container versions are release-sensitive. Recheck the pinned release's `--help`,
  package metadata, and release notes before relying on any of them.
- This assessment did not execute LikeC4 or benchmark install/build/export cost; it relies only
  on first-party documentation, package metadata, source, and releases.

## Recommendation — REJECT adoption now

**Reject LikeC4 as a dependency or authoritative architecture model for the ongoing rewrite.**
Keep repository-owned Markdown, the glossary, audit ledger, rewrite plan, and narrowly chosen
Mermaid diagrams as the source of truth. For the current small Python CLI, LikeC4's modelling
power does not repay the Node/browser/tooling surface or the new drift boundary.

Reconsider only when a concrete requirement demands at least several maintained projections from
the same facts (for example, a landscape, a sequence/use-case view, and a deployment view)
**and** an interactive published diagram is an explicit consumer need. If that happens, run a
reversible one-commit evaluation: add an isolated `docs/architecture-poc/` LikeC4 project with a
pinned `likec4@1.59.3`, one model containing only the CLI, its managed state, and its Harnesses,
plus three named views; run `validate` and `build` once; inspect the static output; then delete
that directory and its lockfile unless all three views remove real duplicated maintenance from
the existing Markdown. Do not migrate existing documents, add CI, commit `dist/`, or make
generated exports authoritative during the evaluation.
