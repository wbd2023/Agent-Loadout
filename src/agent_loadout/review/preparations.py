"""
Prepare candidate Skill snapshots, compute diffs, and record Review approvals.
"""

import secrets
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Final, assert_never, cast

from ..core.config import encode_desired
from ..core.errors import ErrorCode, LoadoutError
from ..core.fields import Address, Field, Record, RecordNode, RecordSpec, SequenceNode, ValueNode
from ..core.model import (
    Archived,
    Available,
    DesiredPolicy,
    DirectoryPolicy,
    DirectoryProvenance,
    DirectorySelection,
    GitPolicy,
    GitProvenance,
    GitSelection,
    LibraryEntry,
    LibraryState,
    Loadout,
    MachineBindings,
    ProviderPolicy,
    SkillSubject,
    is_clean_name,
)
from ..core.path_syntax import parse_relative
from ..core.paths import ResolvedPaths
from ..core.records import (
    SubjectRecord,
    check_absolute_path,
    check_fields,
    check_hex,
    check_name,
    check_relative_path,
    check_schema_version,
    check_string,
    check_utc,
    decode_json,
    encode_canonical_json,
    encode_subject,
    format_utc,
    parse_subject,
    record_id,
)
from ..sources.git import ensure_commit, extract_git_skill, path_within_skill_roots, scan_git_skills
from ..sources.reader import copy_directory_skill
from ..storage.filesystem import (
    ChangedTreeError,
    UnsafeTreeError,
    UnsupportedRuntimeError,
    ensure_directory,
    open_directory_root,
    read_bytes_no_follow,
    read_current_target,
    remove_tree_no_follow,
    scan_directory_skills,
    write_bytes_atomic,
)
from ..storage.locks import LockGuard
from .diff import FileDiff, diff_skill_trees
from .observations import check_soak, load_observations, record_observation
from .reviews import ApprovalFact, ReviewAuthority, append_approvals

_PREP_VERSION: Final = 1
_PREP_DOMAIN = b"agent-loadout-preparation-v1"
_MATERIAL_DOMAIN = b"agent-loadout-material-v1"
_PREP_RECORD = "preparation.json"
_MATERIAL_DIR = "material"
_GIT_REVISION_WIDTH: Final = 40

_DIRECTORY_PROVIDER_REQUIRED = "expected a configured Directory Provider"
_GIT_PROVIDER_REQUIRED = "expected a configured Git Provider"
_GIT_REPOSITORY_MISMATCH = "Git Provider repository differs from Preparation"
_MISSING_DIRECTORY_ROOT = "missing Directory Provider root"
_INVALID_EXPLICIT_PATH = "expected unique normalised relative Skill paths"
_OUTSIDE_SKILL_ROOTS = "Skill path is outside configured Git skill_roots"
_INVALID_SKILL_NAME = "SKILL.md declared name is not a clean ASCII name: {name!a}"
_PREP_NOT_FOUND = "Preparation {prep_id!a} does not exist"
_PREP_IO_ERROR = "cannot access Preparation: {cause}"
_PREP_ID_MISMATCH = "Preparation record does not match its directory ID"
_MATERIAL_KEY_MISMATCH = "material_key does not match path"
_UNKNOWN_SOURCE_KIND = "unknown Preparation source kind"
_ARRAY_REQUIRED = "expected array"
_EMPTY_SELECTION = "expected at least one Skill name or path to approve"
_UNKNOWN_SELECTOR = "selector {selector!a} is not in this Preparation"
_AMBIGUOUS_SELECTOR = (
    "selector {selector!a} matches multiple Skills in this Preparation; "
    "use an explicit ./<path> selector to disambiguate"
)
_DUPLICATE_SKILL_IN_SELECTION = "cannot approve two different paths for Skill {name!a} at once"
_DESIRED_WRITE_ERROR = "cannot write desired.json: {cause}"
_UNKNOWN_ADDITION_SET = "addition set {group!a} is not configured in loadout.additions"
_CANNOT_EXPOSE_ARCHIVED = "cannot expose archived Skill {name!a} in loadout"
_ALREADY_IN_SHARED = "Skill {name!a} is already in loadout.shared"


class _PreparationSourceRecord(RecordNode):
    kind: Final[Field[_PreparationSourceRecord, ValueNode]] = Field("kind")
    root: Final[Field[_PreparationSourceRecord, ValueNode]] = Field("root")
    repository: Final[Field[_PreparationSourceRecord, ValueNode]] = Field("repository")
    revision: Final[Field[_PreparationSourceRecord, ValueNode]] = Field("revision")


class _PreparedSkillRecord(RecordNode):
    path: Final[Field[_PreparedSkillRecord, ValueNode]] = Field("path")
    material_key: Final[Field[_PreparedSkillRecord, ValueNode]] = Field("material_key")
    subject: Final[Field[_PreparedSkillRecord, SubjectRecord]] = Field("subject")


class _PreparationDocument(RecordNode):
    schema_version: Final[Field[_PreparationDocument, ValueNode]] = Field("schema_version")
    provider: Final[Field[_PreparationDocument, ValueNode]] = Field("provider")
    source: Final[Field[_PreparationDocument, _PreparationSourceRecord]] = Field("source")
    recorded_at: Final[Field[_PreparationDocument, ValueNode]] = Field("recorded_at")
    skills: Final[Field[_PreparationDocument, SequenceNode[_PreparedSkillRecord]]] = Field("skills")


_SOURCE_KIND_SPEC: Final[RecordSpec[_PreparationSourceRecord]] = RecordSpec(
    required=(_PreparationSourceRecord.kind,),
    optional=(
        _PreparationSourceRecord.root,
        _PreparationSourceRecord.repository,
        _PreparationSourceRecord.revision,
    ),
)
_DIR_SOURCE_SPEC: Final[RecordSpec[_PreparationSourceRecord]] = RecordSpec(
    required=(_PreparationSourceRecord.kind, _PreparationSourceRecord.root),
)
_GIT_SOURCE_SPEC: Final[RecordSpec[_PreparationSourceRecord]] = RecordSpec(
    required=(
        _PreparationSourceRecord.kind,
        _PreparationSourceRecord.repository,
        _PreparationSourceRecord.revision,
    ),
)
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
        _PreparationDocument.source,
        _PreparationDocument.recorded_at,
        _PreparationDocument.skills,
    ),
)
_PREP_ROOT: Final[Address[_PreparationDocument]] = Address(context="preparation")


@dataclass(frozen=True, slots=True)
class DirectoryPreparationSource:
    """
    Resolved Directory root for a Preparation.
    """

    root: str


@dataclass(frozen=True, slots=True)
class GitPreparationSource:
    """
    Resolved Git repository and pinned commit revision for a Preparation.
    """

    repository: str
    revision: str


type PreparationSource = DirectoryPreparationSource | GitPreparationSource


@dataclass(frozen=True, slots=True)
class PreparedSkill:
    """
    One snapshotted candidate Skill inside a Preparation.
    """

    path: str
    material_key: str
    subject: SkillSubject
    changes: tuple[FileDiff, ...] = ()


@dataclass(frozen=True, slots=True)
class Preparation:
    """
    Retained candidate Skills and provenance awaiting Review.
    """

    preparation_id: str
    provider: str
    source: PreparationSource
    recorded_at: str
    skills: tuple[PreparedSkill, ...]


@dataclass(frozen=True, slots=True)
class ApprovalResult:
    """
    Outcome of approving one or more Skills from a Preparation.
    """

    preparation_id: str
    approvals: tuple[tuple[SkillSubject, str], ...]
    proposed_desired: DesiredPolicy
    wrote_desired: bool
    authority: ReviewAuthority


def material_key(relative_path: str) -> str:
    """
    Derive a stable filesystem-safe directory name for a candidate relative path.
    """
    return record_id(_MATERIAL_DOMAIN, relative_path.encode("utf-8"))[:16]


def preparation_id_for(
    provider: str, source: PreparationSource, skills: Sequence[PreparedSkill]
) -> str:
    """
    Derive the content-addressed Preparation ID from its immutable body.
    """
    body = {
        "schema_version": _PREP_VERSION,
        "provider": provider,
        "source": _encode_source(source),
        "skills": [_encode_prepared_skill(skill) for skill in skills],
    }
    return record_id(_PREP_DOMAIN, encode_canonical_json(body))


def parse_preparation(data: bytes | str) -> Preparation | LoadoutError:
    """
    Decode and validate preparation.json.
    """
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

    source = _parse_source(
        record[_PreparationDocument.source], _PREP_ROOT[_PreparationDocument.source]
    )
    if isinstance(source, LoadoutError):
        return source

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

    prep_id = preparation_id_for(provider, source, skills)
    return Preparation(
        preparation_id=prep_id,
        provider=provider,
        source=source,
        recorded_at=recorded_at,
        skills=skills,
    )


def encode_preparation(preparation: Preparation) -> bytes:
    """
    Encode Preparation metadata into canonical JSON.
    """
    record = Record[_PreparationDocument]()
    record[_PreparationDocument.schema_version] = _PREP_VERSION
    record[_PreparationDocument.provider] = preparation.provider
    record[_PreparationDocument.source] = _encode_source(preparation.source)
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
    """
    Snapshot candidate Directory Skills and diff them against the active Generation.
    """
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

    if _has_invalid_explicit_paths(explicit_paths):
        return LoadoutError(ErrorCode.INVALID_POLICY, "paths", _INVALID_EXPLICIT_PATH)

    paths = guard.paths
    stage = _create_stage(paths)
    if isinstance(stage, LoadoutError):
        return stage
    stage_dir, material_root = stage

    try:
        skills = _capture_directory_skills(root, provider, explicit_paths, material_root, paths)
        if isinstance(skills, LoadoutError):
            remove_tree_no_follow(stage_dir)
            return skills

        return _finalise_preparation(
            paths,
            stage_dir,
            provider,
            DirectoryPreparationSource(root=root),
            skills,
            now=now,
        )
    except (OSError, UnsafeTreeError, ChangedTreeError, UnsupportedRuntimeError) as exc:
        _cleanup_stage(stage_dir)
        return _map_capture_error(exc, root)


def prepare_git(
    guard: LockGuard,
    desired: DesiredPolicy,
    provider: str,
    revision: str,
    *,
    explicit_paths: Sequence[str] = (),
    now: datetime | None = None,
) -> Preparation | LoadoutError:
    """
    Fetch/verify a pinned Git commit, record first_observed_at, and snapshot candidate Skills.

    Preparation succeeds immediately while a commit is still soaking so the operator can inspect
    diffs right away; approval refuses until minimum_soak has elapsed.
    """
    policy = desired.providers.get(provider)
    if not isinstance(policy, GitPolicy):
        return LoadoutError(ErrorCode.INVALID_POLICY, f"sources.{provider}", _GIT_PROVIDER_REQUIRED)

    if _has_invalid_explicit_paths(explicit_paths):
        return LoadoutError(ErrorCode.INVALID_POLICY, "paths", _INVALID_EXPLICIT_PATH)

    for rel_path in explicit_paths:
        if not path_within_skill_roots(rel_path, policy.skill_roots):
            return LoadoutError(ErrorCode.INVALID_POLICY, rel_path, _OUTSIDE_SKILL_ROOTS)

    paths = guard.paths
    cache_dir = ensure_commit(
        paths, policy.repository, revision, diagnostic_path=f"sources.{provider}"
    )
    if isinstance(cache_dir, LoadoutError):
        return cache_dir

    observed = record_observation(guard, policy.repository, revision, now=now)
    if isinstance(observed, LoadoutError):
        return observed

    stage = _create_stage(paths)
    if isinstance(stage, LoadoutError):
        return stage
    stage_dir, material_root = stage

    try:
        skills = _capture_git_skills(
            cache_dir,
            policy,
            provider,
            revision,
            explicit_paths,
            material_root,
            paths,
        )
        if isinstance(skills, LoadoutError):
            remove_tree_no_follow(stage_dir)
            return skills

        return _finalise_preparation(
            paths,
            stage_dir,
            provider,
            GitPreparationSource(repository=policy.repository, revision=revision),
            skills,
            now=now,
        )
    except (OSError, UnsafeTreeError, ChangedTreeError, UnsupportedRuntimeError) as exc:
        _cleanup_stage(stage_dir)
        return _map_capture_error(exc, policy.repository)


def load_preparation(paths: ResolvedPaths, prep_id: str) -> Preparation | LoadoutError:
    """
    Load and verify a saved Preparation and compute current diffs against current.
    """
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
    """
    Resolve Skill names (when unambiguous) or relative paths from a Preparation.
    """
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
    desired: DesiredPolicy,
    selected: Sequence[SkillSubject],
    *,
    expose: str | None = None,
) -> DesiredPolicy | LoadoutError:
    """
    Return an updated DesiredPolicy adopting the selected Directory or Git SkillSubjects.
    """
    existing_meta: dict[str, tuple[str, LibraryState, tuple[str, ...]]] = {}
    dir_entries: dict[str, dict[str, LibraryEntry[DirectorySelection]]] = {}
    git_entries: dict[str, dict[str, LibraryEntry[GitSelection]]] = {}

    for provider_name, policy in desired.providers.items():
        match policy:
            case DirectoryPolicy(entries=entries):
                dir_entries[provider_name] = dict(entries)
                for skill_name, entry in entries.items():
                    existing_meta[skill_name] = (provider_name, entry.state, entry.former_names)
            case GitPolicy(entries=entries):
                git_entries[provider_name] = dict(entries)
                for skill_name, entry in entries.items():
                    existing_meta[skill_name] = (provider_name, entry.state, entry.former_names)
            case _:
                assert_never(policy)

    for subject in selected:
        prior = existing_meta.get(subject.name)
        state: LibraryState = Available()
        former_names: tuple[str, ...] = ()
        if prior is not None:
            old_provider, state, former_names = prior
            if old_provider in dir_entries:
                dir_entries[old_provider].pop(subject.name, None)
            if old_provider in git_entries:
                git_entries[old_provider].pop(subject.name, None)

        provenance = subject.provenance
        match provenance:
            case DirectoryProvenance(path=rel_path):
                if subject.provider not in dir_entries:
                    return LoadoutError(
                        ErrorCode.INVALID_POLICY,
                        f"sources.{subject.provider}",
                        _DIRECTORY_PROVIDER_REQUIRED,
                    )
                dir_entries[subject.provider][subject.name] = LibraryEntry(
                    selection=DirectorySelection(rel_path),
                    tree_sha256=subject.tree.sha256,
                    state=state,
                    former_names=former_names,
                )
            case GitProvenance(repository=repo, revision=rev, path=rel_path):
                git_policy = desired.providers.get(subject.provider)
                if not isinstance(git_policy, GitPolicy):
                    return LoadoutError(
                        ErrorCode.INVALID_POLICY,
                        f"sources.{subject.provider}",
                        _GIT_PROVIDER_REQUIRED,
                    )
                if git_policy.repository != repo:
                    return LoadoutError(
                        ErrorCode.INVALID_POLICY,
                        f"sources.{subject.provider}",
                        _GIT_REPOSITORY_MISMATCH,
                    )
                if not path_within_skill_roots(rel_path, git_policy.skill_roots):
                    return LoadoutError(
                        ErrorCode.INVALID_POLICY,
                        f"library.{subject.name}.path",
                        _OUTSIDE_SKILL_ROOTS,
                    )
                git_entries[subject.provider][subject.name] = LibraryEntry(
                    selection=GitSelection(revision=rev, path=rel_path),
                    tree_sha256=subject.tree.sha256,
                    state=state,
                    former_names=former_names,
                )
            case _:
                assert_never(provenance)

        existing_meta[subject.name] = (subject.provider, state, former_names)

    new_loadout = _apply_loadout_exposure(
        desired.loadout,
        selected,
        {name: meta[1] for name, meta in existing_meta.items()},
        expose,
    )
    if isinstance(new_loadout, LoadoutError):
        return new_loadout

    new_providers: dict[str, ProviderPolicy] = {}
    for provider_name, policy in desired.providers.items():
        match policy:
            case DirectoryPolicy():
                new_providers[provider_name] = DirectoryPolicy(
                    entries=MappingProxyType(dir_entries[provider_name])
                )
            case GitPolicy():
                new_providers[provider_name] = GitPolicy(
                    repository=policy.repository,
                    skill_roots=policy.skill_roots,
                    minimum_soak=policy.minimum_soak,
                    entries=MappingProxyType(git_entries[provider_name]),
                )
            case _:
                assert_never(policy)

    return DesiredPolicy(providers=MappingProxyType(new_providers), loadout=new_loadout)


def _apply_loadout_exposure(
    loadout: Loadout,
    subjects: Sequence[SkillSubject],
    states: Mapping[str, LibraryState],
    expose: str | None,
) -> Loadout | LoadoutError:
    if expose is None:
        return loadout

    for subject in subjects:
        if isinstance(states[subject.name], Archived):
            return LoadoutError(
                ErrorCode.INVALID_POLICY,
                f"loadout.{expose}",
                _CANNOT_EXPOSE_ARCHIVED.format(name=subject.name),
            )

    names = {subject.name for subject in subjects}
    if expose == "shared":
        new_shared = tuple(sorted(set(loadout.shared) | names))
        new_additions = MappingProxyType(
            {
                group: tuple(name for name in members if name not in names)
                for group, members in loadout.additions.items()
            }
        )
        return Loadout(shared=new_shared, additions=new_additions)

    if expose not in loadout.additions:
        return LoadoutError(
            ErrorCode.INVALID_POLICY,
            f"loadout.additions.{expose}",
            _UNKNOWN_ADDITION_SET.format(group=expose),
        )

    for subject in subjects:
        if subject.name in loadout.shared:
            return LoadoutError(
                ErrorCode.INVALID_POLICY,
                f"loadout.additions.{expose}",
                _ALREADY_IN_SHARED.format(name=subject.name),
            )

    new_additions = dict(loadout.additions)
    new_additions[expose] = tuple(sorted(set(loadout.additions[expose]) | names))
    return Loadout(shared=loadout.shared, additions=MappingProxyType(new_additions))


def approve_preparation(
    guard: LockGuard,
    desired: DesiredPolicy,
    locations: MachineBindings,
    prep_id: str,
    selectors: Sequence[str],
    *,
    write_desired: bool = False,
    expose: str | None = None,
    now: datetime | None = None,
) -> ApprovalResult | LoadoutError:
    """
    Record approvals for selected Skills (enforcing Git soak) and optionally write desired.
    """
    preparation = load_preparation(guard.paths, prep_id)
    if isinstance(preparation, LoadoutError):
        return preparation

    source_error = _verify_approval_source(guard.paths, preparation, desired, locations, now=now)
    if source_error is not None:
        return source_error

    chosen = resolve_selection(preparation, selectors)
    if isinstance(chosen, LoadoutError):
        return chosen

    subjects = tuple(skill.subject for skill in chosen)
    proposed = propose_desired(desired, subjects, expose=expose)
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


def _verify_approval_source(
    paths: ResolvedPaths,
    preparation: Preparation,
    desired: DesiredPolicy,
    locations: MachineBindings,
    *,
    now: datetime | None,
) -> LoadoutError | None:
    source = preparation.source
    match source:
        case DirectoryPreparationSource(root=root):
            current_root = locations.directory_roots.get(preparation.provider)
            if current_root != root:
                return LoadoutError(
                    ErrorCode.INVALID_POLICY,
                    f"directory_roots.{preparation.provider}",
                    _MISSING_DIRECTORY_ROOT,
                )
            return None
        case GitPreparationSource(repository=repository, revision=revision):
            policy = desired.providers.get(preparation.provider)
            if not isinstance(policy, GitPolicy):
                return LoadoutError(
                    ErrorCode.INVALID_POLICY,
                    f"sources.{preparation.provider}",
                    _GIT_PROVIDER_REQUIRED,
                )
            if policy.repository != repository:
                return LoadoutError(
                    ErrorCode.INVALID_POLICY,
                    f"sources.{preparation.provider}",
                    _GIT_REPOSITORY_MISMATCH,
                )
            ledger = load_observations(paths.observations_path)
            if isinstance(ledger, LoadoutError):
                return ledger
            soak = check_soak(ledger, repository, revision, policy.minimum_soak, now=now)
            if isinstance(soak, LoadoutError):
                return soak
            return None
        case _:
            assert_never(source)


def _create_stage(paths: ResolvedPaths) -> tuple[Path, Path] | LoadoutError:
    try:
        ensure_directory(paths.preparations_dir, mode=0o700)
        stage_dir = paths.preparations_dir / f".staging-{secrets.token_hex(8)}"
        material_root = stage_dir / _MATERIAL_DIR
        ensure_directory(stage_dir, mode=0o700)
        ensure_directory(material_root, mode=0o700)
        return stage_dir, material_root
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(paths.preparations_dir), _PREP_IO_ERROR.format(cause=exc)
        )


def _finalise_preparation(
    paths: ResolvedPaths,
    stage_dir: Path,
    provider: str,
    source: PreparationSource,
    skills: tuple[PreparedSkill, ...],
    *,
    now: datetime | None,
) -> Preparation | LoadoutError:
    recorded_at = format_utc(datetime.now(UTC) if now is None else now)
    prep_id = preparation_id_for(provider, source, skills)
    preparation = Preparation(
        preparation_id=prep_id,
        provider=provider,
        source=source,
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


def _cleanup_stage(stage_dir: Path) -> None:
    if stage_dir.exists():
        with suppress(OSError):
            remove_tree_no_follow(stage_dir)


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


def _capture_git_skills(
    cache_dir: Path,
    policy: GitPolicy,
    provider: str,
    revision: str,
    explicit_paths: Sequence[str],
    material_root: Path,
    paths: ResolvedPaths,
) -> tuple[PreparedSkill, ...] | LoadoutError:
    discovered = scan_git_skills(
        cache_dir, revision, policy.skill_roots, diagnostic_path=f"sources.{provider}"
    )
    if isinstance(discovered, LoadoutError):
        return discovered

    candidate_paths = sorted(set(discovered) | set(explicit_paths))
    skills: list[PreparedSkill] = []
    for rel_path in candidate_paths:
        key = material_key(rel_path)
        dest = material_root / key
        extracted = extract_git_skill(cache_dir, revision, rel_path, dest, diagnostic_path=rel_path)
        if isinstance(extracted, LoadoutError):
            return extracted
        declared_name, tree = extracted

        if not is_clean_name(declared_name):
            return LoadoutError(
                ErrorCode.SOURCE_MISMATCH,
                rel_path,
                _INVALID_SKILL_NAME.format(name=declared_name),
            )

        subject = SkillSubject(
            name=declared_name,
            provider=provider,
            provenance=GitProvenance(
                repository=policy.repository, revision=revision, path=rel_path
            ),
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
        source=preparation.source,
        recorded_at=preparation.recorded_at,
        skills=tuple(updated),
    )


def _installed_skill_dir(paths: ResolvedPaths, skill_name: str) -> Path | None:
    try:
        observed = read_current_target(paths.current_path, paths.publications_dir)
    except OSError, ValueError:
        return None
    if observed is None:
        return None
    candidate = paths.generations_dir / observed.generation_id / "library" / skill_name
    return candidate if candidate.is_dir() else None


def _resolve_one(
    selector: str,
    by_path: Mapping[str, PreparedSkill],
    by_name: Mapping[str, list[PreparedSkill]],
) -> PreparedSkill | LoadoutError:
    if selector.startswith("./"):
        exact = by_path.get(selector.removeprefix("./"))
        if exact is None:
            return LoadoutError(
                ErrorCode.INVALID_POLICY, "approve", _UNKNOWN_SELECTOR.format(selector=selector)
            )
        return exact

    matches: dict[str, PreparedSkill] = {}
    for item in by_name.get(selector, ()):
        matches[item.path] = item
    path_match = by_path.get(selector)
    if path_match is not None:
        matches[path_match.path] = path_match

    if not matches:
        return LoadoutError(
            ErrorCode.INVALID_POLICY, "approve", _UNKNOWN_SELECTOR.format(selector=selector)
        )
    if len(matches) > 1:
        return LoadoutError(
            ErrorCode.INVALID_POLICY, "approve", _AMBIGUOUS_SELECTOR.format(selector=selector)
        )
    return next(iter(matches.values()))


def _parse_source(
    value: object, address: Address[_PreparationSourceRecord]
) -> PreparationSource | LoadoutError:
    raw = check_fields(value, address, spec=_SOURCE_KIND_SPEC)
    if isinstance(raw, LoadoutError):
        return raw

    kind = raw[_PreparationSourceRecord.kind]
    if kind == "directory":
        dir_rec = check_fields(value, address, spec=_DIR_SOURCE_SPEC)
        if isinstance(dir_rec, LoadoutError):
            return dir_rec
        root = check_absolute_path(
            dir_rec[_PreparationSourceRecord.root], address[_PreparationSourceRecord.root]
        )
        if isinstance(root, LoadoutError):
            return root
        return DirectoryPreparationSource(root=root)

    if kind == "git":
        git_rec = check_fields(value, address, spec=_GIT_SOURCE_SPEC)
        if isinstance(git_rec, LoadoutError):
            return git_rec
        repo = check_string(
            git_rec[_PreparationSourceRecord.repository],
            address[_PreparationSourceRecord.repository],
            nonempty=True,
        )
        if isinstance(repo, LoadoutError):
            return repo
        rev = check_hex(
            git_rec[_PreparationSourceRecord.revision],
            address[_PreparationSourceRecord.revision],
            width=_GIT_REVISION_WIDTH,
        )
        if isinstance(rev, LoadoutError):
            return rev
        return GitPreparationSource(repository=repo, revision=rev)

    return LoadoutError.at(
        ErrorCode.UNSUPPORTED_RECORD, address[_PreparationSourceRecord.kind], _UNKNOWN_SOURCE_KIND
    )


def _encode_source(source: PreparationSource) -> dict[str, object]:
    record = Record[_PreparationSourceRecord]()
    match source:
        case DirectoryPreparationSource(root=root):
            record[_PreparationSourceRecord.kind] = "directory"
            record[_PreparationSourceRecord.root] = root
        case GitPreparationSource(repository=repository, revision=revision):
            record[_PreparationSourceRecord.kind] = "git"
            record[_PreparationSourceRecord.repository] = repository
            record[_PreparationSourceRecord.revision] = revision
        case _:
            assert_never(source)
    return record.value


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


def _has_invalid_explicit_paths(explicit_paths: Sequence[str]) -> bool:
    return any(parse_relative(item) is None for item in explicit_paths) or len(
        set(explicit_paths)
    ) != len(explicit_paths)


def _map_capture_error(exc: Exception, origin: str) -> LoadoutError:
    if isinstance(exc, UnsupportedRuntimeError):
        return LoadoutError(ErrorCode.UNSUPPORTED_RUNTIME, "$", str(exc))
    if isinstance(exc, UnsafeTreeError):
        return LoadoutError(ErrorCode.UNSAFE_TREE, origin, str(exc))
    if isinstance(exc, ChangedTreeError):
        return LoadoutError(ErrorCode.SOURCE_MISMATCH, origin, str(exc))
    return LoadoutError(ErrorCode.IO_FAILURE, origin, str(exc))
