"""Prepare candidate Skill snapshots, compute diffs, and record Review approvals."""

import os
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Final, cast

from .config import encode_desired
from .diff import FileDiff, diff_skill_trees
from .errors import ErrorCode, LoadoutError
from .fields import Address, Field, Record, RecordNode, RecordSpec, SequenceNode, ValueNode
from .filesystem import (
    ChangedTreeError,
    UnsafeTreeError,
    UnsupportedRuntimeError,
    ensure_directory,
    open_directory_root,
    read_bytes_no_follow,
    remove_tree_no_follow,
    scan_directory_skills,
    write_bytes_atomic,
)
from .locks import LockGuard
from .model import (
    Available,
    DesiredPolicy,
    DirectoryPolicy,
    DirectoryProvenance,
    DirectorySelection,
    LibraryEntry,
    MachineBindings,
    ProviderPolicy,
    SkillSubject,
    is_clean_name,
)
from .paths import ResolvedPaths
from .path_syntax import parse_relative
from .records import (
    SubjectRecord,
    check_absolute_path,
    check_fields,
    check_name,
    check_relative_path,
    check_schema_version,
    check_utc,
    decode_json,
    encode_canonical_json,
    encode_subject,
    format_utc,
    parse_subject,
    record_id,
)
from .reviews import ApprovalFact, ReviewAuthority, append_approvals
from .sources import copy_directory_skill

_PREP_VERSION: Final = 1
_PREP_DOMAIN = b"agent-loadout-preparation-v1"
_MATERIAL_DOMAIN = b"agent-loadout-material-v1"
_PREP_RECORD = "preparation.json"
_MATERIAL_DIR = "material"

_DIRECTORY_PROVIDER_REQUIRED = "expected a configured Directory Provider"
_MISSING_DIRECTORY_ROOT = "missing Directory Provider root"
_INVALID_EXPLICIT_PATH = "expected unique normalised relative Skill paths"
_INVALID_SKILL_NAME = "SKILL.md declared name is not a clean ASCII name: {name!a}"
_PREP_NOT_FOUND = "Preparation {prep_id!a} does not exist"
_PREP_IO_ERROR = "cannot access Preparation: {cause}"
_PREP_ID_MISMATCH = "Preparation record does not match its directory ID"
_MATERIAL_KEY_MISMATCH = "material_key does not match path"
_ARRAY_REQUIRED = "expected array"
_EMPTY_SELECTION = "expected at least one Skill name or path to approve"
_UNKNOWN_SELECTOR = "selector {selector!a} is not in this Preparation"
_AMBIGUOUS_NAME = "Skill name {name!a} appears at multiple paths; select by relative path"
_DUPLICATE_SKILL_IN_SELECTION = "cannot approve two different paths for Skill {name!a} at once"
_DESIRED_WRITE_ERROR = "cannot write desired.json: {cause}"


class _PreparedSkillRecord(RecordNode):
    path: Final[Field[_PreparedSkillRecord, ValueNode]] = Field("path")
    material_key: Final[Field[_PreparedSkillRecord, ValueNode]] = Field("material_key")
    subject: Final[Field[_PreparedSkillRecord, SubjectRecord]] = Field("subject")


class _PreparationDocument(RecordNode):
    schema_version: Final[Field[_PreparationDocument, ValueNode]] = Field("schema_version")
    provider: Final[Field[_PreparationDocument, ValueNode]] = Field("provider")
    root: Final[Field[_PreparationDocument, ValueNode]] = Field("root")
    recorded_at: Final[Field[_PreparationDocument, ValueNode]] = Field("recorded_at")
    skills: Final[Field[_PreparationDocument, SequenceNode[_PreparedSkillRecord]]] = Field("skills")


_PREPARED_SKILL_SPEC: Final[RecordSpec[_PreparedSkillRecord]] = RecordSpec(
    required=(
        _PreparedSkillRecord.path,
        _PreparedSkillRecord.material_key,
        _PreparedSkillRecord.subject,
    ),
)
_PREP_SPEC: Final[RecordSpec[_PreparationDocument]] = RecordSpec(
    required=(
        _PreparationDocument.schema_version,
        _PreparationDocument.provider,
        _PreparationDocument.root,
        _PreparationDocument.recorded_at,
        _PreparationDocument.skills,
    ),
)
_PREP_ROOT: Final[Address[_PreparationDocument]] = Address(context="preparation")


@dataclass(frozen=True, slots=True)
class PreparedSkill:
    """One snapshotted candidate Skill inside a Preparation."""

    path: str
    material_key: str
    subject: SkillSubject
    changes: tuple[FileDiff, ...] = ()


@dataclass(frozen=True, slots=True)
class Preparation:
    """Retained candidate Skills and provenance awaiting Review."""

    preparation_id: str
    provider: str
    root: str
    recorded_at: str
    skills: tuple[PreparedSkill, ...]


@dataclass(frozen=True, slots=True)
class ApprovalResult:
    """Outcome of approving one or more Skills from a Preparation."""

    preparation_id: str
    approvals: tuple[tuple[SkillSubject, str], ...]
    proposed_desired: DesiredPolicy
    wrote_desired: bool
    authority: ReviewAuthority


def material_key(relative_path: str) -> str:
    """Derive a stable filesystem-safe directory name for a candidate relative path."""
    return record_id(_MATERIAL_DOMAIN, relative_path.encode("utf-8"))[:16]


def preparation_id_for(
    provider: str, root: str, skills: Sequence[PreparedSkill]
) -> str:
    """Derive the content-addressed Preparation ID from its immutable body."""
    body = {
        "schema_version": _PREP_VERSION,
        "provider": provider,
        "root": root,
        "skills": [_encode_prepared_skill(skill) for skill in skills],
    }
    return record_id(_PREP_DOMAIN, encode_canonical_json(body))


def parse_preparation(data: bytes | str) -> Preparation | LoadoutError:
    """Decode and validate preparation.json."""
    decoded = decode_json(data)
    if isinstance(decoded, LoadoutError):
        return decoded

    record = check_fields(decoded, _PREP_ROOT, spec=_PREP_SPEC)
    if isinstance(record, LoadoutError):
        return record

    version = check_schema_version(
        record[_PreparationDocument.schema_version],
        _PREP_ROOT[_PreparationDocument.schema_version],
        expected=_PREP_VERSION,
    )
    if isinstance(version, LoadoutError):
        return version

    provider = check_name(
        record[_PreparationDocument.provider], _PREP_ROOT[_PreparationDocument.provider]
    )
    if isinstance(provider, LoadoutError):
        return provider

    root = check_absolute_path(
        record[_PreparationDocument.root], _PREP_ROOT[_PreparationDocument.root]
    )
    if isinstance(root, LoadoutError):
        return root

    recorded_at = check_utc(
        record[_PreparationDocument.recorded_at], _PREP_ROOT[_PreparationDocument.recorded_at]
    )
    if isinstance(recorded_at, LoadoutError):
        return recorded_at

    skills = _parse_prepared_skills(
        record[_PreparationDocument.skills], _PREP_ROOT[_PreparationDocument.skills]
    )
    if isinstance(skills, LoadoutError):
        return skills

    prep_id = preparation_id_for(provider, root, skills)
    return Preparation(
        preparation_id=prep_id,
        provider=provider,
        root=root,
        recorded_at=recorded_at,
        skills=skills,
    )


def encode_preparation(preparation: Preparation) -> bytes:
    """Encode Preparation metadata into canonical JSON."""
    record = Record[_PreparationDocument]()
    record[_PreparationDocument.schema_version] = _PREP_VERSION
    record[_PreparationDocument.provider] = preparation.provider
    record[_PreparationDocument.root] = preparation.root
    record[_PreparationDocument.recorded_at] = preparation.recorded_at
    record[_PreparationDocument.skills] = [
        _encode_prepared_skill(skill) for skill in preparation.skills
    ]
    return encode_canonical_json(record.value)


def prepare_directory(
    guard: LockGuard,
    desired: DesiredPolicy,
    locations: MachineBindings,
    provider: str,
    *,
    explicit_paths: Sequence[str] = (),
    now: datetime | None = None,
) -> Preparation | LoadoutError:
    """Snapshot candidate Directory Skills and diff them against the active Generation."""
    policy = desired.providers.get(provider)
    if not isinstance(policy, DirectoryPolicy):
        return LoadoutError(
            ErrorCode.INVALID_POLICY, f"sources.{provider}", _DIRECTORY_PROVIDER_REQUIRED
        )

    root = locations.directory_roots.get(provider)
    if root is None:
        return LoadoutError(
            ErrorCode.INVALID_POLICY, f"directory_roots.{provider}", _MISSING_DIRECTORY_ROOT
        )

    if any(parse_relative(item) is None for item in explicit_paths) or len(
        set(explicit_paths)
    ) != len(explicit_paths):
        return LoadoutError(ErrorCode.INVALID_POLICY, "paths", _INVALID_EXPLICIT_PATH)

    paths = guard.paths
    try:
        ensure_directory(paths.preparations_dir, mode=0o700)
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(paths.preparations_dir), _PREP_IO_ERROR.format(cause=exc)
        )

    stage_dir = paths.preparations_dir / f".staging-{secrets.token_hex(8)}"
    material_root = stage_dir / _MATERIAL_DIR
    recorded_at = format_utc(datetime.now(UTC) if now is None else now)

    try:
        ensure_directory(stage_dir, mode=0o700)
        ensure_directory(material_root, mode=0o700)
        skills = _capture_directory_skills(root, provider, explicit_paths, material_root, paths)
        if isinstance(skills, LoadoutError):
            remove_tree_no_follow(stage_dir)
            return skills

        prep_id = preparation_id_for(provider, root, skills)
        preparation = Preparation(
            preparation_id=prep_id,
            provider=provider,
            root=root,
            recorded_at=recorded_at,
            skills=skills,
        )
        final_dir = paths.preparations_dir / prep_id
        if final_dir.exists():
            remove_tree_no_follow(stage_dir)
            existing = load_preparation(paths, prep_id)
            if isinstance(existing, LoadoutError):
                return existing
            return _attach_diffs(existing, paths)

        write_bytes_atomic(stage_dir / _PREP_RECORD, encode_preparation(preparation), mode=0o600)
        stage_dir.rename(final_dir)
        return preparation
    except (OSError, UnsafeTreeError, ChangedTreeError, UnsupportedRuntimeError) as exc:
        if stage_dir.exists():
            try:
                remove_tree_no_follow(stage_dir)
            except OSError:
                pass
        return _map_capture_error(exc, root)


def load_preparation(paths: ResolvedPaths, prep_id: str) -> Preparation | LoadoutError:
    """Load and verify a saved Preparation and compute current diffs against current."""
    prep_dir = paths.preparations_dir / prep_id
    record_path = prep_dir / _PREP_RECORD
    try:
        raw = read_bytes_no_follow(record_path)
    except FileNotFoundError:
        return LoadoutError(
            ErrorCode.NOT_FOUND, str(record_path), _PREP_NOT_FOUND.format(prep_id=prep_id)
        )
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(record_path), _PREP_IO_ERROR.format(cause=exc)
        )

    parsed = parse_preparation(raw)
    if isinstance(parsed, LoadoutError):
        return parsed

    if parsed.preparation_id != prep_id:
        return LoadoutError(ErrorCode.INVALID_RECORD, str(record_path), _PREP_ID_MISMATCH)

    return _attach_diffs(parsed, paths)


def resolve_selection(
    preparation: Preparation, selectors: Sequence[str]
) -> tuple[PreparedSkill, ...] | LoadoutError:
    """Resolve Skill names (when unambiguous) or relative paths from a Preparation."""
    if not selectors:
        return LoadoutError(ErrorCode.INVALID_POLICY, "approve", _EMPTY_SELECTION)

    by_path = {skill.path: skill for skill in preparation.skills}
    by_name: dict[str, list[PreparedSkill]] = {}
    for skill in preparation.skills:
        by_name.setdefault(skill.subject.name, []).append(skill)

    selected: list[PreparedSkill] = []
    seen_names: set[str] = set()
    for selector in selectors:
        chosen = _resolve_one(selector, by_path, by_name)
        if isinstance(chosen, LoadoutError):
            return chosen
        if chosen.subject.name in seen_names:
            return LoadoutError(
                ErrorCode.INVALID_POLICY,
                "approve",
                _DUPLICATE_SKILL_IN_SELECTION.format(name=chosen.subject.name),
            )
        seen_names.add(chosen.subject.name)
        selected.append(chosen)

    return tuple(selected)


def propose_desired(
    desired: DesiredPolicy, selected: Sequence[SkillSubject]
) -> DesiredPolicy | LoadoutError:
    """Return an updated DesiredPolicy adopting the selected Directory SkillSubjects."""
    existing_entries: dict[str, tuple[str, LibraryEntry[DirectorySelection]]] = {}
    new_providers: dict[str, ProviderPolicy] = dict(desired.providers)

    for provider_name, policy in desired.providers.items():
        if isinstance(policy, DirectoryPolicy):
            for skill_name, entry in policy.entries.items():
                existing_entries[skill_name] = (provider_name, entry)

    mutable_dir_entries: dict[str, dict[str, LibraryEntry[DirectorySelection]]] = {
        name: dict(policy.entries)
        for name, policy in desired.providers.items()
        if isinstance(policy, DirectoryPolicy)
    }

    for subject in selected:
        if not isinstance(subject.provenance, DirectoryProvenance):
            return LoadoutError(
                ErrorCode.INVALID_POLICY,
                f"sources.{subject.provider}",
                _DIRECTORY_PROVIDER_REQUIRED,
            )
        if subject.provider not in mutable_dir_entries:
            return LoadoutError(
                ErrorCode.INVALID_POLICY,
                f"sources.{subject.provider}",
                _DIRECTORY_PROVIDER_REQUIRED,
            )

        prior = existing_entries.get(subject.name)
        if prior is not None:
            old_provider, old_entry = prior
            mutable_dir_entries[old_provider].pop(subject.name, None)
            state = old_entry.state
            former_names = old_entry.former_names
        else:
            state = Available()
            former_names = ()

        mutable_dir_entries[subject.provider][subject.name] = LibraryEntry(
            selection=DirectorySelection(subject.provenance.path),
            tree_sha256=subject.tree.sha256,
            state=state,
            former_names=former_names,
        )

    for provider_name, entries in mutable_dir_entries.items():
        new_providers[provider_name] = DirectoryPolicy(entries=MappingProxyType(entries))

    return DesiredPolicy(providers=MappingProxyType(new_providers), loadout=desired.loadout)


def approve_preparation(
    guard: LockGuard,
    desired: DesiredPolicy,
    locations: MachineBindings,
    prep_id: str,
    selectors: Sequence[str],
    *,
    write_desired: bool = False,
    now: datetime | None = None,
) -> ApprovalResult | LoadoutError:
    """Record approvals for selected Skills and optionally write canonical desired.json."""
    preparation = load_preparation(guard.paths, prep_id)
    if isinstance(preparation, LoadoutError):
        return preparation

    current_root = locations.directory_roots.get(preparation.provider)
    if current_root != preparation.root:
        return LoadoutError(
            ErrorCode.INVALID_POLICY,
            f"directory_roots.{preparation.provider}",
            _MISSING_DIRECTORY_ROOT,
        )

    chosen = resolve_selection(preparation, selectors)
    if isinstance(chosen, LoadoutError):
        return chosen

    subjects = tuple(skill.subject for skill in chosen)
    proposed = propose_desired(desired, subjects)
    if isinstance(proposed, LoadoutError):
        return proposed

    recorded_at = format_utc(datetime.now(UTC) if now is None else now)
    facts = [
        ApprovalFact(subject=subject, preparation_id=prep_id, recorded_at=recorded_at)
        for subject in subjects
    ]
    appended = append_approvals(guard, facts)
    if isinstance(appended, LoadoutError):
        return appended

    authority, recorded_pairs = appended
    if write_desired:
        try:
            write_bytes_atomic(
                guard.paths.desired_path, encode_desired(proposed) + b"\n", mode=0o644
            )
        except OSError as exc:
            return LoadoutError(
                ErrorCode.IO_FAILURE,
                str(guard.paths.desired_path),
                _DESIRED_WRITE_ERROR.format(cause=exc),
            )

    return ApprovalResult(
        preparation_id=prep_id,
        approvals=recorded_pairs,
        proposed_desired=proposed,
        wrote_desired=write_desired,
        authority=authority,
    )


def _capture_directory_skills(
    root: str,
    provider: str,
    explicit_paths: Sequence[str],
    material_root: Path,
    paths: ResolvedPaths,
) -> tuple[PreparedSkill, ...] | LoadoutError:
    with open_directory_root(root) as root_fd:
        discovered = scan_directory_skills(root_fd)
        candidate_paths = sorted(set(discovered) | set(explicit_paths))
        skills: list[PreparedSkill] = []

        for rel_path in candidate_paths:
            key = material_key(rel_path)
            dest = material_root / key
            copied = copy_directory_skill(root_fd, rel_path, dest, diagnostic_path=rel_path)
            if isinstance(copied, LoadoutError):
                return copied
            declared_name, tree = copied

            if not is_clean_name(declared_name):
                return LoadoutError(
                    ErrorCode.SOURCE_MISMATCH,
                    rel_path,
                    _INVALID_SKILL_NAME.format(name=declared_name),
                )

            subject = SkillSubject(
                name=declared_name,
                provider=provider,
                provenance=DirectoryProvenance(root=root, path=rel_path),
                tree=tree,
            )
            installed_dir = _installed_skill_dir(paths, declared_name)
            changes = diff_skill_trees(installed_dir, dest)
            skills.append(
                PreparedSkill(path=rel_path, material_key=key, subject=subject, changes=changes)
            )

    return tuple(skills)


def _attach_diffs(preparation: Preparation, paths: ResolvedPaths) -> Preparation:
    material_root = paths.preparations_dir / preparation.preparation_id / _MATERIAL_DIR
    updated: list[PreparedSkill] = []
    for skill in preparation.skills:
        candidate_dir = material_root / skill.material_key
        installed_dir = _installed_skill_dir(paths, skill.subject.name)
        changes = diff_skill_trees(installed_dir, candidate_dir) if candidate_dir.is_dir() else ()
        updated.append(
            PreparedSkill(
                path=skill.path,
                material_key=skill.material_key,
                subject=skill.subject,
                changes=changes,
            )
        )
    return Preparation(
        preparation_id=preparation.preparation_id,
        provider=preparation.provider,
        root=preparation.root,
        recorded_at=preparation.recorded_at,
        skills=tuple(updated),
    )


def _installed_skill_dir(paths: ResolvedPaths, skill_name: str) -> Path | None:
    try:
        target = os.readlink(paths.current_path)
    except OSError:
        return None
    if not target.startswith("generations/"):
        return None
    candidate = paths.data_root / target / "library" / skill_name
    return candidate if candidate.is_dir() else None


def _resolve_one(
    selector: str,
    by_path: Mapping[str, PreparedSkill],
    by_name: Mapping[str, list[PreparedSkill]],
) -> PreparedSkill | LoadoutError:
    if selector in by_name:
        matches = by_name[selector]
        if len(matches) == 1:
            return matches[0]
        return LoadoutError(
            ErrorCode.INVALID_POLICY, "approve", _AMBIGUOUS_NAME.format(name=selector)
        )

    if selector in by_path:
        return by_path[selector]

    return LoadoutError(
        ErrorCode.INVALID_POLICY, "approve", _UNKNOWN_SELECTOR.format(selector=selector)
    )


def _parse_prepared_skills(
    value: object, address: Address[SequenceNode[_PreparedSkillRecord]]
) -> tuple[PreparedSkill, ...] | LoadoutError:
    if not isinstance(value, list):
        return LoadoutError.at(ErrorCode.INVALID_RECORD, address, _ARRAY_REQUIRED)

    items: list[PreparedSkill] = []
    for index, raw in enumerate(cast(list[object], value)):
        item_addr = address[index]
        record = check_fields(raw, item_addr, spec=_PREPARED_SKILL_SPEC)
        if isinstance(record, LoadoutError):
            return record

        path = check_relative_path(
            record[_PreparedSkillRecord.path], item_addr[_PreparedSkillRecord.path]
        )
        if isinstance(path, LoadoutError):
            return path

        key = record[_PreparedSkillRecord.material_key]
        if not isinstance(key, str) or key != material_key(path):
            return LoadoutError.at(
                ErrorCode.INVALID_RECORD,
                item_addr[_PreparedSkillRecord.material_key],
                _MATERIAL_KEY_MISMATCH,
            )

        subject = parse_subject(
            record[_PreparedSkillRecord.subject], item_addr[_PreparedSkillRecord.subject]
        )
        if isinstance(subject, LoadoutError):
            return subject

        items.append(PreparedSkill(path=path, material_key=key, subject=subject))

    return tuple(items)


def _encode_prepared_skill(skill: PreparedSkill) -> dict[str, object]:
    record = Record[_PreparedSkillRecord]()
    record[_PreparedSkillRecord.path] = skill.path
    record[_PreparedSkillRecord.material_key] = skill.material_key
    record[_PreparedSkillRecord.subject] = encode_subject(skill.subject)
    return record.value


def _map_capture_error(exc: Exception, root: str) -> LoadoutError:
    if isinstance(exc, UnsupportedRuntimeError):
        return LoadoutError(ErrorCode.UNSUPPORTED_RUNTIME, "$", str(exc))
    if isinstance(exc, UnsafeTreeError):
        return LoadoutError(ErrorCode.UNSAFE_TREE, root, str(exc))
    if isinstance(exc, ChangedTreeError):
        return LoadoutError(ErrorCode.SOURCE_MISMATCH, root, str(exc))
    return LoadoutError(ErrorCode.IO_FAILURE, root, str(exc))
