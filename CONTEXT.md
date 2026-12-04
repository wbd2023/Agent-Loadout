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

**Source observation**:
Measured content identity and resolved origin from reading a Source. It is neither retained content
nor Review approval.

**Revision observation**:
Local evidence of when an exact Git revision from a particular repository origin was first obtained
and verified. It is not content approval or evidence of the revision's upstream age.

**Review**:
A human trust decision approving exact Skill content and resolved Source provenance for the Library.
_Avoid_: Fetch, validation, Publication

**Approval**:
The recorded authority granted by a Review for exact Skill content and resolved Source provenance.
An approval never overrides a revocation.

**Revocation**:
A permanent refusal to trust exact versioned Skill content, regardless of Provider or Source.
Previously published bytes may remain until an explicitly confirmed removal.

**Preparation**:
Retained proposed Skill content, provenance and comparison material for Review.
It is not approval or Publication.

**Library**:
The selected collection of reviewed Skills retained by Agent Loadout, with at most one Provider's
contents for each clean Skill name. Skills may be available, exposed or archived; current Review
authority governs Publication/restoration, while alternative selections remain outside the Library.
_Avoid_: Bundle, Catalog, installation

**Harness**:
A local agent program that discovers and uses Skills.
_Avoid_: Provider, client

**Loadout**:
The one portable selection policy: shared Skills plus named addition sets that Harness bindings use.
_Avoid_: Library, Catalog, installation

**Addition set**:
A named portable set of available Library Skills used alongside the shared selection.
Several Harness bindings may use the same set.

**Harness binding**:
A machine-local association between a consumer's discovery context and its Loadout exposure.
It is neither Skill trust nor a Provider identity.

**Generation**:
An immutable, complete realization of one Library and Loadout, including Skill content and Harness
Views. A Generation may exist without being selected by a Publication.

**Plan**:
The complete proposed managed-state/lifecycle transition from observed state to an exact target.
_Avoid_: Diff, target

**Publication**:
A confirmed selection of one complete Library, Loadout and managed Harness topology.
_Avoid_: Review, update, deployment

**Attempt**:
One execution of a confirmed Plan, distinct from every other execution of that Plan.

**Attempt journal**:
The record binding one attempt to its intended operations and exact progress for Recovery.
It records execution, not human approval.

**Rollback**:
An intentional return to retained Library, Loadout and topology before a completed Publication.
_Avoid_: Recovery

**Recovery**:
Confirmed resolution of interrupted execution: restore uncommitted state, settle committed
selection, or complete authorised prune/cleanup work. It includes resuming interrupted resolution.
_Avoid_: Rollback, continuing Publication
