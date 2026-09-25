# Repository and State Placement Research

## Question and decision rule

This note distinguishes the durable, reviewable things William authors from the per-user
installation that makes a tool available at the command line and to agent harnesses. It uses the
XDG Base Directory Specification for Linux user-home state, PyPA guidance for a standalone Python
CLI, and the Agent Skills specification and discovery guidance for skills. Neither XDG nor Agent
Skills specifies a Git repository layout; repository boundaries therefore remain an architectural
choice rather than a directory-convention requirement.

## What the relevant primary sources establish

- **XDG separates user data, configuration, state, cache, and session runtime files.** Defaults are
  `~/.local/share` (`XDG_DATA_HOME`), `~/.config` (`XDG_CONFIG_HOME`),
  `~/.local/state` (`XDG_STATE_HOME`), and `~/.cache` (`XDG_CACHE_HOME`). State is data retained
  across application restarts but not important or portable enough to be user data; the
  specification explicitly gives logs, history, and restartable application state as examples.
  Cache data is explicitly non-essential. [XDG Base Directory Specification, §§2–3][xdg]
- **Session runtime is a separate, short-lived category.** `XDG_RUNTIME_DIR` is for non-essential
  runtime objects such as sockets and named pipes; it is user-private, is tied to login lifetime,
  and its files must not survive reboot or a full logout/login cycle. [XDG Base Directory
  Specification, §3](https://specifications.freedesktop.org/basedir/latest/#variables)
- **User executables have a conventional PATH location.** XDG permits user-specific executables in
  `~/.local/bin` and says distributions should put that directory on `PATH`. [XDG Base Directory
  Specification, §3](https://specifications.freedesktop.org/basedir/latest/#variables)
- **A standalone Python CLI need not run from its source checkout.** PyPA recommends `pipx` for
  command-line applications: it creates one virtual environment per package and exposes the
  application through a directory on `PATH`, allowing independent upgrades and uninstalls without
  dependency conflicts. [Python Packaging User Guide: installing stand-alone command-line
  tools](https://packaging.python.org/en/latest/guides/installing-stand-alone-command-line-tools/)
  pipx's Unix defaults make the distinction concrete: environments live below
  `~/.local/share/pipx`, while application entry-point symlinks live in `~/.local/bin`.
  [pipx environment variables](https://pipx.pypa.io/latest/reference/environment-variables.html)
- **Agent Skills defines skill shape, not a canonical source-repository location.** A skill is a
  directory containing `SKILL.md`; its frontmatter name must match the parent directory name.
  [Agent Skills specification: directory structure and name
  field](https://agentskills.io/specification)
  The official implementation guide recommends user-level `~/.agents/skills/` as the cross-client
  discovery convention and illustrates direct child skill directories there. It also says the
  specification itself does not mandate discovery paths. [Agent Skills: discovery
  guidance](https://agentskills.io/client-implementation/adding-skills-support#where-to-scan)

## Placement by kind of thing

- **Versioned source of truth:** A deliberately chosen working repository outside ephemeral runtime
  paths. This is where authored CLI code, release metadata, and history belong. The standards define
  installed and discovered locations, not the authoritative checkout.
- **Installed CLI executable:** A package-managed environment with a command exposed on `PATH`. The
  installation is an executable deployment of a release, not the source checkout from which the
  release was authored. [PyPA][pypa]
- **User configuration:** `$XDG_CONFIG_HOME/<tool>`, normally `~/.config/<tool>`. XDG reserves this
  category for user-specific configuration.
- **Mutable persistent state:** `$XDG_STATE_HOME/<tool>`, normally `~/.local/state/<tool>`.
  XDG gives logs, histories, and restartable state as examples.
- **Cache and disposable checkouts:** `$XDG_CACHE_HOME/<tool>`. This includes fetched indexes,
  downloaded artifacts, and clones that may be deleted and re-fetched without loss. A checkout that
  is the authoring source of truth is not a cache.
- **Generated runtime artifacts:** `XDG_RUNTIME_DIR/<tool>` for session-only locks, sockets, and
  pipes; cache for reproducible disposable output; data or state only when output must persist.
- **Backups:** A location with retention independent of the active installation. Restoration data
  does not belong in runtime or cache storage.
- **Human-authored skills and principles:** The deliberate authoring location is authoritative. The
  active skill catalog may be exposed at `~/.agents/skills`; tool-specific configuration belongs in
  XDG config when a tool consumes it.

## Is `~/.agents` a reasonable home for authored material?

Yes - for the **active, user-level skill catalog**. The Agent Skills implementation guidance
explicitly names `~/.agents/skills/` as a cross-client user scope and expects each discovered skill
to be a subdirectory containing `SKILL.md`. Thus the interoperable runtime shape is
`~/.agents/skills/<skill-name>/SKILL.md`, with each skill's scripts, references, and assets below
that skill directory. [Agent Skills discovery][discovery]
[Agent Skills specification](https://agentskills.io/specification)

That conclusion does **not** make `~/.agents` the sole canonical authoring repository. A source
repository supplies history, review, reproducibility, and release identity; the home-directory
catalog supplies discovery by installed harnesses. Keeping the authored body under `~/.agents` is
reasonable only if it is still managed as the deliberate source of truth. It is otherwise safer to
treat it as the active exposure of a source tree. Human policy files that are not skills have no
Agent Skills-defined `~/.agents` location; their placement should follow the consuming tool's
configuration contract, while their authored source remains versioned.

## When a repository boundary is justified

A separate repository is justified when the CLI and a catalog/policy set need independently
reviewed history, releases, permissions, provenance, or lifecycle. It is not justified merely
because the installed CLI, its virtual environment, its PATH entry point, configuration, state, and
cache occupy different runtime locations: those are deployment and retention categories, not
independent authored products. This is an architectural conclusion from the separation above; no
cited specification requires either a monorepo or multiple repositories.

## Concrete implications for this architecture

1. Treat the separately versioned William skill-catalog CLI as source code released and installed
   independently from its development checkout; a `pipx` installation with an entry point on `PATH`
   matches the PyPA model.
2. Treat `~/.agents/skills` as the active cross-client catalog, not as an ownership hierarchy. Keep
   the direct `<skill-name>/SKILL.md` discovery shape unless a particular consumer is deliberately
   configured to discover another shape.
3. Keep authored skills and principles under explicit version control. The current unversioned
   miscellaneous `Agent-Policy-Staging` workspace should not become the canonical source merely
   because it currently contains working material.
4. Put selections and per-user preferences in XDG configuration; logs, history, lock records, and
   other restart-persistent operational facts in XDG state; re-fetchable material in XDG cache; and
   only session-lifetime coordination artifacts in XDG runtime.
5. Keep backups outside cache and runtime, with retention separate from the active catalog or CLI
   installation. A repository boundary should reflect independent ownership or release lifecycle,
   not these filesystem categories.

[xdg]: https://specifications.freedesktop.org/basedir/latest/#variables
[pypa]: https://packaging.python.org/en/latest/guides/installing-stand-alone-command-line-tools/
[discovery]: https://agentskills.io/client-implementation/adding-skills-support#where-to-scan
