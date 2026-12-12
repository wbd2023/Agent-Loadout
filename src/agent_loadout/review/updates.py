"""
Compare Git selections with an upstream snapshot, without changing policy or Review authority.
"""

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from ..core.model import GitPolicy, GitSelection, LibraryEntry
from ..sources.git import GitSkill

type UpdateStatus = Literal[
    "unchanged", "changed", "moved", "renamed", "removed", "ambiguous", "not_inspected"
]


@dataclass(frozen=True, slots=True)
class SkillUpdate:
    """
    Retention is an operator decision, independent of what happened upstream.
    """

    name: str
    entry: LibraryEntry[GitSelection]
    status: UpdateStatus
    upstream: GitSkill | None = None
    alternatives: tuple[GitSkill, ...] = ()

    @property
    def content_changed(self) -> bool | None:
        if self.upstream is None:
            return None
        return self.upstream.tree.sha256 != self.entry.tree_sha256


@dataclass(frozen=True, slots=True)
class UpdateReport:
    """
    None means the inventory is unavailable, not that the Provider has no other Skills.
    """

    skills: tuple[SkillUpdate, ...]
    unselected: tuple[GitSkill, ...] | None


def compare_upstream(policy: GitPolicy, inventory: tuple[GitSkill, ...] | None) -> UpdateReport:
    """
    Match exact selections before moves or renames. Never infer lineage from text similarity.
    """
    entries = sorted(policy.entries.items())
    if inventory is None:
        return UpdateReport(
            tuple(SkillUpdate(name, entry, "not_inspected") for name, entry in entries), None
        )

    by_path = {skill.path: skill for skill in inventory}
    by_name: dict[str, list[GitSkill]] = defaultdict(list)
    for skill in inventory:
        by_name[skill.name].append(skill)

    # Resolve all claims before accepting any. Otherwise iteration order could decide a rename.
    matches: dict[str, Sequence[GitSkill]] = {}
    for name, entry in entries:
        selection = entry.selection
        occupant = by_path.get(selection.path)
        if occupant is not None and occupant.name == name:
            matches[name] = (occupant,)
        elif name in by_name:
            matches[name] = by_name[name]
        else:
            possible: set[str] = set()
            if selection.renamed_to is not None:
                possible.add(selection.renamed_to)
            if occupant is not None:
                possible.add(occupant.name)
            matches[name] = [
                skill for candidate in sorted(possible) for skill in by_name.get(candidate, ())
            ]

    claims = Counter(skill.path for candidates in matches.values() for skill in candidates)
    rows: list[SkillUpdate] = []
    matched: set[str] = set()
    for name, entry in entries:
        candidates = matches[name]
        if not candidates:
            rows.append(SkillUpdate(name, entry, "removed"))
            continue
        if len(candidates) != 1:
            rows.append(SkillUpdate(name, entry, "ambiguous", alternatives=tuple(candidates)))
            continue

        target = candidates[0]
        status: UpdateStatus
        if target.name != name:
            if target.name in policy.entries or claims[target.path] > 1:
                rows.append(SkillUpdate(name, entry, "ambiguous", alternatives=(target,)))
                continue
            status = "renamed"
        elif target.path != entry.selection.path:
            status = "moved"
        elif target.tree.sha256 != entry.tree_sha256:
            status = "changed"
        else:
            status = "unchanged"
        matched.add(target.path)
        rows.append(SkillUpdate(name, entry, status, target))

    return UpdateReport(tuple(rows), tuple(s for s in inventory if s.path not in matched))
