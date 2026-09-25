# Agent Loadout Domain Glossary

Agent Loadout maintains a reviewed personal Library of agent Skills and controls which local agent
Harnesses can discover them through a Loadout. This glossary defines only the project-specific
language used to describe that work; implementation and architecture mechanisms belong in
architecture documentation.

## Language

**Skill**:
A complete, named collection of agent instructions and supporting files that provides a discoverable
capability.

**Provider**:
The person, group, or project that supplies a Skill. It does not identify where or how the Skill's
contents are obtained.
_Avoid_: Author, owner, Source

**Source**:
The authoritative origin from which the exact contents of a Skill are obtained.
_Avoid_: Provider, cache

**Review**:
A human trust decision approving the exact contents of a Skill for inclusion in the Library.
_Avoid_: Fetch, validation, Publication

**Library**:
The trusted collection of reviewed Skills retained by Agent Loadout. It contains at most one
selected Provider's contents for each clean Skill name. A Skill may be available, exposed through
the Loadout, or archived; alternative Sources remain outside the Library until selected.
_Avoid_: Bundle, Catalog, installation

**Harness**:
A local agent program that discovers and uses Skills.
_Avoid_: Provider, client

**Loadout**:
The single selection policy describing which Library Skills Harnesses should discover, including
shared and Harness-specific selections.
_Avoid_: Library, Catalog, installation

**Plan**:
The complete proposed change from the observed current Library and Loadout to a desired Library and
Loadout.
_Avoid_: Diff, target

**Publication**:
The confirmed application of a Plan.
_Avoid_: Review, update, deployment

**Rollback**:
An intentional return from a completed Publication to the Library and Loadout that preceded it.
_Avoid_: Recovery

**Recovery**:
The safe restoration of the previous Library and Loadout after an interrupted or failed Publication
or Rollback, including continuation of an interrupted restoration.
_Avoid_: Rollback, continuing Publication
