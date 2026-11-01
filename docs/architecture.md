# Shared Skill Discovery Architecture

> **Status:** Historical v0.4 discovery/transition notes, not current changeover instructions. The
> rewrite uses a later manual fresh start. See `architecture/`, `docs/rewrite-plan.md` and
> `docs/adr/` for the current target.

## Current architecture and behaviour

The current global installation conflates two different concerns under `~/.agents/skills`:

- provider/ownership bundles: `~/.agents/skills/<provider>/skills/<skill>/SKILL.md`
- a path that several harnesses expect to be a flat runtime catalog:
  `~/.agents/skills/<skill>/SKILL.md`

Installed bundles observed:

- `~/.agents/skills/william/skills` - 6 William-owned skills
- `~/.agents/skills/matt-pocock/skills` - 23 third-party skills
- `~/.agents/skills/cc-skills-golang/skills` - the Go skill collection
- `~/.agents/skills/cursor/skills` - `thermo-nuclear-code-quality-review`
- `~/.agents/skills/dmmulroy/skills` - `install-anti-slop` as a link-backed entry

OMP works around the nesting with five explicit `skills.customDirectories` entries in
`~/.omp/agent/config.yml:119-125`. OMP scans each listed directory only one level deep.
Custom-directory skills override default providers; duplicate names among custom directories are
first-wins in configuration order. The current order is Go, Cursor, Matt Pocock, William, then
dmmulroy, so a collision can select a third-party skill ahead of a William-owned skill.

Claude does not consume those provider roots directly. Its personal root currently contains 12
individual directory symlinks under `~/.claude/skills`, each pointing to
`../../.agents/skills/matt-pocock/skills/<skill>`. The repaired set includes upstream-renamed names
such as `diagnosing-bugs`, `to-spec`, `to-tickets`, and `writing-great-skills`.

The old backup at `~/.agents/skill-backups/claude-skills-pre-repair` contains 15 symlinks with the
previous flat targets `../../.agents/skills/<name>`: `caveman`, `diagnose`, `find-skills`,
`grill-me`, `grill-with-docs`, `handoff`, `improve-codebase-architecture`, `prototype`,
`setup-matt-pocock-skills`, `tdd`, `to-issues`, `to-prd`, `triage`, `write-a-skill`, and `zoom-out`.

`~/.agents/.skill-lock.json` still records those older clean names and their original repositories,
paths, timestamps, and folder hashes. It identifies 14 Matt Pocock entries plus Vercel's
`find-skills`, but it does not describe the current provider-bundled installation or the repaired
12-skill Claude selection. It is useful provenance evidence, but it is not a reliable active-catalog
manifest.

## Repository evidence

- `~/.agents/skills/<provider>/skills/*`: actual provider-bundled installation.
- `~/.claude/skills/*`: 12 live personal-skill symlinks into the Matt Pocock provider bundle.
- `~/.agents/skill-backups/claude-skills-pre-repair/*`: the exact 15-link pre-repair name/target
  map.
- `~/.agents/.skill-lock.json`: installer provenance for the older 15-name installation, including
  source URLs, upstream paths, and folder hashes.
- `~/.omp/agent/config.yml:119-125`, `skills.customDirectories`: OMP's explicit provider-directory
  adapters.
- `omp://skills.md`, especially `loadSkills()`, `scanSkillsFromDir`, provider precedence, collision
  handling, realpath deduplication, and `skill://` resolution: OMP discovery is one level under a
  skills root, names are deduplicated first-wins, custom directories override default providers, and
  assets resolve relative to the discovered skill directory.
- `~/.agents/research/cross-harness-instruction-loading.md`, "Reusable skills and rules":
  Codex expects user skills directly under `$HOME/.agents/skills`; Claude expects
  `~/.claude/skills`; Gemini recognizes Agent Skills and the `.agents/skills` alias in documented
  scope; OMP and OpenCode have `.agents/skills` providers; Claude and OMP also support
  plugin-provided skills.
- `~/.agents/skills/william/skills/skills-layout/SKILL.md`: the current policy deliberately makes
  provider-nested `~/.agents/skills` authoritative and prohibits flattening. That policy is the
  architectural point that should change.

## Current failure model

The 15 Claude links did not fail because per-skill symlinks are intrinsically invalid. They failed
because they encoded the old physical runtime path. Moving the installed bodies from
`~/.agents/skills/<name>` to `~/.agents/skills/<provider>/skills/<name>` invalidated every target at
once. Upstream renames then made several old names invalid even after adding the provider path:

- `diagnose` -> `diagnosing-bugs`
- `to-issues` -> `to-tickets`
- `to-prd` -> `to-spec`
- `write-a-skill` -> `writing-great-skills`
- `caveman`, `zoom-out`, and Vercel's `find-skills` are not in the current Matt bundle and therefore
  cannot be repaired by path substitution alone.

The failure has four reinforcing causes:

1. **A standards path was repurposed as an ownership hierarchy.** Harnesses that scan only
   `~/.agents/skills/*/SKILL.md` cannot see `~/.agents/skills/<provider>/skills/<skill>/SKILL.md`
   recursively.
2. **Adapters contain physical provider paths.** Every source move or provider rename fans out into
   many broken links/config entries.
3. **No authoritative active-selection manifest exists.** `.skill-lock.json` records installer
   history, not current active names, providers, harness exposure, or collision decisions.
4. **Renames are not modeled as catalog transactions.** Directory name, frontmatter name, active
   selection, harness adapters, and retired-name handling can drift independently.

The relocated old backup has no skill content. Its relative targets are meaningful only as text:
after moving the symlinks out of `~/.claude/skills`, the same relative target resolves from a
different parent and is not a directly restorable working tree. Once its 15-name mapping and the old
lock provenance are preserved in a reviewable migration record, it has no unique recovery value.

## Problems and constraints

### Verified defects

- The current provider nesting prevents direct standards-style one-level discovery from
  `~/.agents/skills`.
- Claude requires a separately maintained link for each selected skill.
- OMP requires a separately maintained provider-directory list.
- OMP's current custom-directory order gives collision priority to Go/Cursor/Matt over William.
- `.skill-lock.json` and the installed Matt bundle describe different generations of names/content.
- The pre-repair backup cannot restore skill bodies and its relative links are no longer valid at
  their backup location.

### Architectural constraints

- A discovered clean name is generally not provider-namespaced. Provider nesting therefore does not
  solve invocation-name collisions.
- Harness collision/precedence rules differ. Codex may expose same-named skills rather than merge
  them; OMP is first-wins; Claude has enterprise/personal/project/plugin scopes. A filesystem
  hierarchy cannot make these semantics uniform.
- Third-party bodies must remain untouched. A collision cannot be solved by silently rewriting
  third-party frontmatter.
- Managed/plugin skills have their own update lifecycle and must not be edited behind the manager.
- Project-local skills belong to their repositories and must not be promoted automatically into a
  global catalog.
- Relative assets/scripts require the entire skill directory to remain the discovery unit; linking
  only `SKILL.md` is unsafe.
- Activating a third-party skill exposes instructions and possibly executable content to every
  consuming harness. Active publication is a trust/allowlist decision, not just installation.

## Recommended final architecture

Adopt option **B**: provider-owned installed bundles outside the standards path, plus one flat,
explicitly allowlisted active runtime catalog.

### Exact paths

```text
~/.agents/
  skill-bundles/
    william/skills/<skill>/SKILL.md
    matt-pocock/skills/<skill>/SKILL.md
    cc-skills-golang/skills/<skill>/SKILL.md
    cursor/skills/<skill>/SKILL.md
    dmmulroy/skills/<skill>/SKILL.md

  skill-sources/
    <provider-or-repository>/...       # optional upstream clones/checkouts; not installed runtime

  skills/
    <clean-name> -> ../skill-bundles/<provider>/skills/<clean-name>

  skill-catalog.json                   # William-owned active selection/provenance manifest
  .skill-lock.json                     # installer-owned input/history, not catalog authority
```

`~/.agents/skill-bundles` owns installed provider snapshots. For William-owned skills it may also be
the authoring authority unless a separate source is recorded. For third-party skills, upstream
remains the content authority; the bundle is the reviewed installed snapshot.
`~/.agents/skill-sources` remains a checkout/source area and is never discovered directly.

`~/.agents/skills` becomes a disposable, standards-compatible runtime projection. Each child is a
whole-directory symlink, preserving assets, scripts, relative paths, and file modes. No provider
directories live beneath it. It contains only explicitly active skills.

`~/.agents/skill-catalog.json` should be separate from `.skill-lock.json`, because installer updates
may rewrite the latter and its current schema cannot represent active-provider selection or harness
policy. The catalog needs, at minimum:

- schema version
- clean active name
- selected provider and bundle-relative path
- ownership/lifecycle: `owned`, `upstream-installed`, or `managed`
- upstream source URL/path and installed revision or immutable folder hash
- reviewed/trusted status and activation decision
- optional recorded former names for migration history only, never runtime aliases
- intended exposure: normally `shared`; explicit harness exceptions only when unavoidable
- collision candidates and the explicit selected winner

The generated catalog must enforce these invariants before publication:

1. exactly one globally active target per clean name;
2. directory name equals frontmatter `name`;
3. target resolves beneath an approved bundle root;
4. target contains a valid `SKILL.md` and all referenced packaged assets;
5. no dangling or escaping symlink is published;
6. every active third-party target has source and immutable revision/hash provenance;
7. unreviewed installed bundle entries are not exposed automatically.

### Why this is less fragile

- Source ownership moves no longer repurpose a harness-standard discovery root.
- Codex/OMP/OpenCode and any Gemini scope supporting `.agents/skills` consume one stable flat path.
- Claude needs one root adapter rather than one hand-maintained link per skill.
- Updating or renaming a provider skill changes one manifest selection and one generated catalog,
  not every harness.
- Collisions become an explicit activation decision rather than an accidental directory/config
  order.
- Rollback swaps one complete catalog/bundle snapshot rather than reconstructing many historical
  links.
- Bundles may contain more installed/reviewed candidates than are globally active, so installation
  and trust exposure are no longer conflated.

### Per-harness discovery adapters

- **Codex:** consume `~/.agents/skills` directly. No adapter and no provider nesting.
- **OMP:** enable its `agents` user provider and consume `~/.agents/skills` directly. Remove the
  five `skills.customDirectories` entries only after parity is verified. Do not keep both paths: OMP
  realpath dedup protects identical targets, but duplicate-name precedence and warnings would still
  make the configuration ambiguous.
- **OpenCode:** consume the documented global `.agents/skills` location directly. No copied
  installation.
- **Gemini CLI:** consume the documented `.agents/skills` alias directly where the installed version
  supports it at user scope. If that version only accepts `~/.gemini/skills`, use one directory
  adapter: `~/.gemini/skills -> ../.agents/skills`. Verify the installed version follows a symlinked
  root before cutover.
- **Claude Code:** replace the 12 per-skill links with one directory adapter:
  `~/.claude/skills -> ../.agents/skills`. This is valid only if `~/.claude/skills` contains no
  independently managed personal entries that must coexist and the installed Claude version follows
  the root symlink. If coexistence is required, use a generated flat `~/.claude/skills` projection
  from the same manifest; do not return to manually maintained links.
- **Managed skills/plugins:** leave them in native managed/plugin roots. Audit their discovered
  names against the catalog because harness precedence may shadow or duplicate shared skills.
  Promote one into the shared catalog only through an explicit lifecycle change: copy/install a
  reviewed immutable snapshot into an owned/provider bundle, record provenance, then disable the
  managed competing copy where supported.
- **Project-local skills:** remain in each repository's native project path (`.agents/skills`,
  `.claude/skills`, `.gemini/skills`, `.opencode/skills`, `.omp/skills`, as applicable). They are
  not catalog inputs. Per-repository collision checks are needed because project/global precedence
  differs by harness.

A single shared active set is the default. If William genuinely wants different global sets per
harness, generate separate flat adapter directories from one manifest; do not hand-edit them. That
is more machinery and should be introduced only for a concrete differing allowlist.

### Collision and provenance rules

- Clean skill name is the global key; provider path is provenance, not an invocation namespace.
- On duplicate clean names, publication fails until William chooses one active provider.
  Installation of both bundles is allowed; simultaneous global exposure is not.
- William-owned content wins only when explicitly selected; do not rely on OMP path order or assume
  ownership always implies semantic superiority.
- Do not rename a third-party skill merely to force coexistence. If both behaviors are required,
  create a distinctly named William-owned derivative, document the upstream source and
  modifications, and leave the third-party body untouched.
- Former names are recorded as history, not aliases. Clean cutover updates callers/config/docs;
  stale aliases would conceal incomplete migrations and can collide with future upstream skills.
- Installer locks are provenance inputs. The William-owned catalog records the reviewed installed
  outcome and must not be silently regenerated from every installed skill.
- Plugin/managed skills are recorded as external discovered candidates when collision auditing, but
  their manager remains lifecycle authority.

### Update and rename workflow

1. Update or stage the complete provider bundle outside the active catalog. Preserve the whole
   directory, hidden files, modes, scripts, assets, and symlinks.
2. For third-party content, record upstream repository/path and immutable revision/hash; review
   executable and instructional content before activation. Never edit the third-party body in place.
3. Validate every candidate's directory/frontmatter name and scan all bundle, managed, plugin, and
   selected project scopes for collisions.
4. Update `skill-catalog.json` with the exact selected provider/path/hash. For a rename, update the
   bundle directory and frontmatter together only where lifecycle authority permits; otherwise
   accept the upstream rename as a new selected identity.
5. Update owned references, allowlists, docs, and callers from the retired name. Do not add a
   compatibility alias by default.
6. Build a complete sibling runtime directory such as `~/.agents/.skills.next`, containing
   whole-directory links with targets that remain correct after it becomes `~/.agents/skills`.
7. Validate the staged projection completely, then atomically swap the runtime catalog.
   Refresh/restart harnesses at their documented boundary.
8. Verify all harnesses discover the same expected shared set and invoke a skill with packaged
   assets/scripts.
9. Keep the immediately previous complete runtime catalog and provider snapshot for rollback until
   the acceptance window closes. Rollback swaps the complete prior catalog/config, not individual
   links.
10. Only after parity and rollback validation remove stale adapters/backups, with William's explicit
    approval.

## Alternatives considered

### A. Current provider bundles plus individual per-harness links/config entries

**Advantages:** provider ownership is visible; third-party bodies can stay grouped; it already works
for OMP and the repaired Claude subset.

**Disadvantages:** it occupies the standard `~/.agents/skills` path with a non-discoverable nested
layout; every added/removed/renamed skill requires adapter churn; Claude links encode physical
provider paths; OMP collision outcomes depend on custom-directory order; Codex and other flat
consumers cannot use the catalog directly.

**Why inferior:** this is precisely the topology that caused all 15 Claude links to dangle after one
source-layout change. Repairing individual links treats the symptom, not the boundary error.

### C. Native independent installation in every harness

**Advantages:** each harness uses only documented native paths and can have a distinct allowlist.

**Disadvantages:** five copies, five update transactions, diverging hashes and renames, fractured
provenance, greater risk of editing a managed/third-party copy, and no single auditable active set.

**Why inferior:** the skill format and packaged directories are already shareable. Native
duplication buys no necessary isolation for the default common catalog.

### D. Provider plugins where supported

**Advantages:** plugins can package skills with their own lifecycle and may be the best native
distribution mechanism for Claude-only or OMP-only capabilities.

**Disadvantages:** plugin availability and precedence are harness-specific; Codex, Gemini, and
OpenCode do not thereby receive the same skills; managers may update content independently; plugin
skills can shadow catalog names.

**Why inferior as the shared architecture:** plugins cannot provide one cross-harness source/runtime
contract. Keep them as harness-specific managed extensions, not the universal catalog. A plugin is
appropriate only when the capability is intentionally harness-specific or depends on plugin code
beyond a portable skill directory.

## Migration sequence

1. **Freeze and record current state.** Preserve the current provider directory inventory, current
   12 Claude targets, old 15-link map, `.skill-lock.json`, OMP custom-directory order, and
   hashes/modes. No content deletion.
2. **Resolve identity/provenance.** Map every current bundle skill to owner, upstream
   source/revision/hash, current clean name, old name if any, and active/inactive decision.
   Explicitly resolve the stale `caveman`, `zoom-out`, and `find-skills` outcomes and all
   cross-provider clean-name collisions.
3. **Create provider bundle roots.** Copy/move complete bundles to
   `~/.agents/skill-bundles/<provider>/skills` without changing third-party bodies. Keep the current
   `~/.agents/skills` tree intact as rollback at this stage.
4. **Create and review the manifest.** Populate `~/.agents/skill-catalog.json`. Treat
   `.skill-lock.json` as historical/upstream evidence, not as the selected-runtime truth.
5. **Stage the flat runtime catalog.** Generate one whole-directory link per allowlisted skill in a
   sibling staging directory. Reject broken targets, duplicate clean names, frontmatter mismatches,
   path escapes, or missing packaged files.
6. **Cut over direct consumers.** Swap the staged flat catalog into `~/.agents/skills`; start fresh
   Codex/OpenCode sessions and verify direct discovery. Preserve the previous provider-nested tree
   under a clearly dated rollback path.
7. **Cut over OMP.** Verify the `agents` user provider yields manifest parity, then remove the
   provider `customDirectories`. Start a new OMP session and inspect discovered source/provider and
   collision warnings.
8. **Cut over Gemini.** Use direct user `.agents/skills` discovery if supported by the installed
   version; otherwise install and verify the one root adapter.
9. **Cut over Claude.** Preserve the current personal directory as rollback, install the single root
   adapter, start a new Claude session, inspect loaded skills, and invoke representative skills. If
   root-symlink discovery fails or managed coexistence is required, fall back to a generated
   manifest-owned flat adapter directory-not hand-maintained links.
10. **Close migration.** Run cross-harness set comparison, representative invocation,
    rename/update/rollback drills, and managed/project collision probes. Update `skills-layout`
    policy only after the architecture is accepted. Retain all substantive research.
11. **Cleanup only by approval.** After the rollback window, request William's explicit approval for
    each obsolete adapter/backup artifact before deleting it.

Temporary mixed states must never expose both provider custom directories and the flat projection to
the same harness beyond a bounded verification session. Containment is the preserved old complete
catalog/config; rollback restores those as a unit.

## Compatibility and regression risks

- **Existing callers:** renamed invocation names and owned documentation may still use `diagnose`,
  `to-issues`, `to-prd`, or `write-a-skill`. Clean cutover requires repository/home guidance
  searches before retiring them.
- **Public skill names:** harnesses key primarily by frontmatter/directory name, not provider. An
  unnoticed collision can silently choose a different body.
- **Assets/scripts:** linking only a Markdown file or copying an incomplete directory breaks
  relative resources and executable modes.
- **Configuration:** OMP must not retain provider custom directories after direct `.agents`
  discovery is proven. Its current ordering is observable behavior and may hide collisions that
  emerge during migration.
- **Managed/plugin content:** native precedence may shadow the shared catalog even when the catalog
  itself is unique.
- **Project-local content:** projects may add a same-named skill with harness-specific precedence or
  duplicate display behavior. This cannot be normalized solely from the global catalog.
- **Security:** an allowlisted runtime link is an instruction/code trust grant. Validate resolved
  paths and provenance; do not auto-publish every new upstream bundle entry.
- **Updates:** in-place provider updates can change content beneath stable links mid-session. Stage
  and atomically publish reviewed bundle/catalog generations instead.
- **Deployment:** skill discovery generally refreshes at new-session/reload boundaries; an on-disk
  correct migration may not affect already-running sessions.
- **Installer interaction:** tools that assume ownership of `~/.agents/skills` or `.skill-lock.json`
  could overwrite the projection. Their install target must be redirected to a staging/source area
  or followed by reviewed catalog publication.

## Tests and validation

Before declaring migration complete:

1. Compare the manifest's expected active name/provider/hash set with every harness's discovered
   set.
2. `lstat`, `readlink`, and resolve every runtime and harness adapter; require all targets beneath
   approved bundle roots and no dangling/escaping links.
3. Parse every active `SKILL.md`; require directory/frontmatter name agreement and description where
   the consuming scanner requires it.
4. Verify complete-directory integrity, hidden files, executable modes, internal symlinks,
   referenced assets, and scripts.
5. Start fresh sessions or use documented reloads: Codex/Claude/OMP/OpenCode fresh sessions; Gemini
   `/skills reload` where supported.
6. Inspect actual loaded discovery sources, not merely filesystem presence. For OMP confirm the
   winning source is the agents user provider and no custom-directory duplicate remains.
7. Invoke at least one simple skill and one skill with relative references/scripts in every harness
   adapter path.
8. Introduce a staged duplicate-name candidate and prove catalog generation fails until a provider
   is explicitly selected.
9. Stage an upstream rename and prove the old name disappears, the new name resolves, owned callers
   are migrated, and no compatibility alias remains.
10. Exercise full rollback to the prior complete catalog/config and then reapply the new catalog.
11. Audit managed/plugin and representative project-local names for shadowing/duplicates.
12. Verify third-party installed hashes/revisions against recorded provenance without modifying
    their bodies.

## Policy change

The current `skills-layout` rule "Do not flatten provider bundles in the global catalog" should be
reversed. It is preserving provider ownership by breaking the standard discovery contract of the
path it occupies. The revised policy should say:

- `~/.agents/skill-bundles/<provider>/skills` stores provider-owned installed bundles;
- `~/.agents/skills` is a flat, generated, allowlisted runtime projection;
- `~/.agents/skill-catalog.json` records selection, provenance, and collisions;
- adapters are disposable and never authoritative;
- project-local and managed skills remain outside the shared runtime unless explicitly promoted.

This retains the policy's valuable ownership/source/whole-directory/deletion guardrails while
correcting its source/runtime boundary.

## Artifacts safe to delete only after explicit approval

After their information is preserved and the new architecture is verified, the following have no
continuing runtime value, but must not be deleted without William's explicit approval:

- `~/.agents/skill-backups/claude-skills-pre-repair`: safe after the exact 15-name/target mapping is
  stored in a durable migration record. It contains no skill bodies and is not a directly functional
  rollback.
- the current 12 per-skill entries in `~/.claude/skills`: safe only after the root adapter/generated
  projection is verified and a complete Claude rollback directory exists.
- the old provider-nested `~/.agents/skills` rollback tree: safe only after bundle
  hashes/provenance, cross-harness parity, update/rename, and rollback drills pass.
- obsolete OMP `customDirectories` configuration: removable only after direct agents-provider parity
  is observed.
- stale generated adapter directories from any failed migration attempt: removable after their state
  and failure evidence are recorded.

Do **not** delete the permanent research note. Do not delete `.skill-lock.json` yet: despite being
stale as runtime truth, it contains unique old source paths and folder hashes until that provenance
is durably migrated. Do not delete retired third-party bodies/source snapshots merely because they
are inactive; substantive source/research deletion still requires William's approval.

## Genuine user decisions

1. Approve or reject the boundary change: provider bundles move to `~/.agents/skill-bundles`, while
   `~/.agents/skills` becomes the flat active runtime catalog.
2. Choose the active winner for every duplicate clean name; specifically decide whether
   William-owned content should be preferred by policy or only case-by-case.
3. Decide the fate of old-only skills `caveman`, `zoom-out`, and Vercel `find-skills`: reacquire
   from recorded sources, leave installed but inactive, or retire after provenance preservation.
4. Confirm whether all harnesses should share one global allowlist. If not, identify the concrete
   harness-specific exceptions that justify generated per-harness projections.
5. Decide whether any Claude/OMP plugin skills are intentionally harness-specific and should remain
   outside the shared catalog.
6. Approve the manifest name/schema ownership (`~/.agents/skill-catalog.json`) and whether
   publication is manual-reviewed or implemented by a small deterministic generator.
7. Approve each cleanup deletion after verification, especially the old dangling-link backup and old
   provider-nested rollback tree.

No repository evidence supports keeping the old dangling-link backup once its mapping is durably
recorded; retention after that point is a preference, not a recovery requirement.
