"""Immutable layout-4 Generations: descriptor codec, staging, reuse, and offline verification."""

import os
import secrets
import stat
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Final, assert_never, cast

from ..core import model, schema
from ..core.config import encode_loadout, parse_loadout
from ..core.errors import ErrorCode, LoadoutError
from ..core.fields import (
    Address,
    Field,
    MapNode,
    Record,
    RecordNode,
    RecordSpec,
    SequenceNode,
    ValueNode,
)
from ..core.integrity import TREE_HASH_VERSION
from ..core.paths import ResolvedPaths
from ..core.records import (
    SubjectRecord,
    TreeRecord,
    check_fields,
    check_name,
    check_object,
    check_schema_version,
    check_string,
    decode_json,
    encode_canonical_json,
    encode_subject,
    encode_tree_identity,
    parse_subject,
    parse_tree_identity,
    record_id,
)
from ..sources.git import ensure_commit, extract_git_skill
from ..sources.reader import copy_directory_skill, inspect_skill, observe_directory_skill
from ..storage.filesystem import (
    ChangedTreeError,
    UnsafeTreeError,
    UnsupportedRuntimeError,
    ensure_directory,
    freeze_tree_read_only,
    open_directory_root,
    read_bytes_no_follow,
    remove_tree_no_follow,
    write_bytes_atomic,
)
from ..storage.locks import LockGuard

_GEN_SCHEMA_VERSION: Final = 1
_LAYOUT_VERSION: Final = 4
_GEN_DOMAIN = b"agent-loadout-generation-v1"
_RECORD_FILE = "generation.json"
_LIBRARY_DIR = "library"
_VIEWS_DIR = "views"
_SHARED_DIR = "shared"
_ADDITIONS_DIR = "additions"
_EFFECTIVE_DIR = "effective"

_DUPLICATE_SKILL = "Skill is selected for more than one Provider"
_STATE_INVALID = "unknown Library state"
_ARCHIVE_REASON_FORBIDDEN = "available Skill has no archive reason"
_ARCHIVE_REASON_REQUIRED = "archived Skill requires a reason"
_ARRAY_REQUIRED = "expected array"
_NAME_MISMATCH = "Generation Skill key must match subject name"
_GENERATION_IO_ERROR = "cannot access Generation: {cause}"
_GENERATION_ID_MISMATCH = "Generation directory name does not match descriptor ID"
_GENERATION_DESCRIPTOR_MISMATCH = "Generation descriptor differs from expected target"
_LIBRARY_ENTRIES_MISMATCH = "Generation library entries do not match descriptor"
_SKILL_HASH_MISMATCH = "Generation Skill {name!a} hash differs from descriptor"
_SKILL_NAME_MISMATCH = "Generation Skill {name!a} frontmatter name differs from descriptor"
_VIEW_MISMATCH = "Generation view {view!a} links do not match descriptor"
_WRITABLE_GENERATION_ENTRY = "Generation file or directory must be read-only"


class _GenSkillRecord(RecordNode):
    subject: Final[Field[_GenSkillRecord, SubjectRecord]] = Field("subject")
    installed_tree: Final[Field[_GenSkillRecord, TreeRecord]] = Field("installed_tree")
    state: Final[Field[_GenSkillRecord, ValueNode]] = Field("state")
    archive_reason: Final[Field[_GenSkillRecord, ValueNode]] = Field("archive_reason")
    former_names: Final[Field[_GenSkillRecord, SequenceNode[ValueNode]]] = Field("former_names")


class _GenerationDocument(RecordNode):
    schema_version: Final[Field[_GenerationDocument, ValueNode]] = Field("schema_version")
    layout_version: Final[Field[_GenerationDocument, ValueNode]] = Field("layout_version")
    tree_hash_version: Final[Field[_GenerationDocument, ValueNode]] = Field("tree_hash_version")
    library: Final[Field[_GenerationDocument, MapNode[_GenSkillRecord]]] = Field("library")
    loadout: Final[Field[_GenerationDocument, schema.Loadout]] = Field("loadout")


_GEN_SKILL_SPEC: Final[RecordSpec[_GenSkillRecord]] = RecordSpec(
    required=(_GenSkillRecord.subject, _GenSkillRecord.installed_tree, _GenSkillRecord.state),
    optional=(_GenSkillRecord.archive_reason, _GenSkillRecord.former_names),
)
_GEN_SPEC: Final[RecordSpec[_GenerationDocument]] = RecordSpec(
    required=(
        _GenerationDocument.schema_version,
        _GenerationDocument.layout_version,
        _GenerationDocument.tree_hash_version,
        _GenerationDocument.library,
        _GenerationDocument.loadout,
    ),
)
_GEN_ROOT: Final[Address[_GenerationDocument]] = Address(context="generation")


@dataclass(frozen=True, slots=True)
class GenerationSkill:
    """Exact subject, frozen read-only tree identity, and metadata for one Skill in a Generation."""

    subject: model.SkillSubject
    installed_tree: model.TreeIdentity
    state: model.LibraryState
    former_names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class GenerationDescriptor:
    """Immutable portable Library and Loadout defining one content-addressed Generation."""

    library: Mapping[str, GenerationSkill]
    loadout: model.Loadout
    _canonical: bytes = field(init=False, repr=False, compare=False)
    _id: str = field(init=False, repr=False, compare=False)
    _subjects: Mapping[str, model.SkillSubject] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        library = MappingProxyType(dict(self.library))
        loadout = model.Loadout(self.loadout.shared, MappingProxyType(dict(self.loadout.additions)))
        object.__setattr__(self, "library", library)
        object.__setattr__(self, "loadout", loadout)
        canonical = encode_generation(self)
        object.__setattr__(self, "_canonical", canonical)
        object.__setattr__(self, "_id", record_id(_GEN_DOMAIN, canonical))
        object.__setattr__(
            self,
            "_subjects",
            MappingProxyType({name: skill.subject for name, skill in library.items()}),
        )

    @property
    def generation_id(self) -> str:
        return self._id

    @property
    def subjects(self) -> Mapping[str, model.SkillSubject]:
        return self._subjects

    def encode(self) -> bytes:
        return self._canonical


def view_relative_path(selection: model.ViewSelection) -> str:
    """Return the stable Generation-relative directory path for a ViewSelection."""
    match selection:
        case model.Shared():
            return f"{_VIEWS_DIR}/{_SHARED_DIR}"
        case model.Additions(addition_set=group):
            return f"{_VIEWS_DIR}/{_ADDITIONS_DIR}/{group}"
        case model.Effective(addition_set=group):
            return f"{_VIEWS_DIR}/{_EFFECTIVE_DIR}/{group}"
        case _:
            assert_never(selection)


def encode_generation(descriptor: GenerationDescriptor) -> bytes:
    """Encode GenerationDescriptor into canonical generation.json bytes."""
    record = Record[_GenerationDocument]()
    record[_GenerationDocument.schema_version] = _GEN_SCHEMA_VERSION
    record[_GenerationDocument.layout_version] = _LAYOUT_VERSION
    record[_GenerationDocument.tree_hash_version] = TREE_HASH_VERSION
    record[_GenerationDocument.library] = {
        name: _encode_gen_skill(skill) for name, skill in descriptor.library.items()
    }
    record[_GenerationDocument.loadout] = encode_loadout(descriptor.loadout)
    return encode_canonical_json(record.value)


def parse_generation(data: bytes | str) -> GenerationDescriptor | LoadoutError:
    """Decode and validate generation.json."""
    decoded = decode_json(data)
    if isinstance(decoded, LoadoutError):
        return decoded

    record = check_fields(decoded, _GEN_ROOT, spec=_GEN_SPEC)
    if isinstance(record, LoadoutError):
        return record

    for field_ref, expected in (
        (_GenerationDocument.schema_version, _GEN_SCHEMA_VERSION),
        (_GenerationDocument.layout_version, _LAYOUT_VERSION),
        (_GenerationDocument.tree_hash_version, TREE_HASH_VERSION),
    ):
        value = check_schema_version(record[field_ref], _GEN_ROOT[field_ref], expected=expected)
        if isinstance(value, LoadoutError):
            return value

    library = _parse_library(
        record[_GenerationDocument.library], _GEN_ROOT[_GenerationDocument.library]
    )
    if isinstance(library, LoadoutError):
        return library

    states = {name: skill.state for name, skill in library.items()}
    loadout = parse_loadout(record[_GenerationDocument.loadout], states)
    if isinstance(loadout, LoadoutError):
        return loadout

    return GenerationDescriptor(library=library, loadout=loadout)


def measure_generation(
    desired: model.DesiredPolicy,
    locations: model.MachineBindings,
    *,
    paths: ResolvedPaths | None = None,
) -> GenerationDescriptor | LoadoutError:
    """Inspect every selected Skill against policy and assemble its GenerationDescriptor."""
    library: dict[str, GenerationSkill] = {}
    for provider, policy in desired.providers.items():
        for name, entry in policy.entries.items():
            if name in library:
                return LoadoutError.at(
                    ErrorCode.INVALID_POLICY, schema.LIBRARY[name], _DUPLICATE_SKILL
                )
            inspected = inspect_skill(desired, locations, provider, name, paths=paths)
            if isinstance(inspected, LoadoutError):
                return inspected
            library[name] = GenerationSkill(
                subject=inspected.subject,
                installed_tree=inspected.installed_tree or inspected.subject.tree,
                state=entry.state,
                former_names=entry.former_names,
            )

    return GenerationDescriptor(library=library, loadout=desired.loadout)


def build_or_reuse_generation(
    guard: LockGuard, descriptor: GenerationDescriptor
) -> Path | LoadoutError:
    """Reuse an already-verified Generation or stage, verify, and atomically install a new one."""
    paths = guard.paths
    gen_id = descriptor.generation_id
    final_dir = paths.generations_dir / gen_id

    if final_dir.exists():
        verified = verify_generation(final_dir, expected=descriptor)
        if isinstance(verified, LoadoutError):
            return verified
        return final_dir

    try:
        ensure_directory(paths.generations_dir, mode=0o755)
        ensure_directory(paths.staging_dir, mode=0o700)
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(paths.generations_dir), _GENERATION_IO_ERROR.format(cause=exc)
        )

    stage_dir = paths.staging_dir / f"{gen_id}-{secrets.token_hex(6)}"
    try:
        error = _populate_stage(stage_dir, descriptor, paths=paths)
        if error is not None:
            if stage_dir.exists():
                remove_tree_no_follow(stage_dir)
            return error

        verified = verify_generation(stage_dir, expected=descriptor, check_dir_name=False)
        if isinstance(verified, LoadoutError):
            remove_tree_no_follow(stage_dir)
            return verified

        stage_dir.rename(final_dir)
        os.chmod(final_dir, 0o555)
        parent_fd = os.open(paths.generations_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
        return final_dir
    except (OSError, UnsafeTreeError, ChangedTreeError, UnsupportedRuntimeError) as exc:
        if stage_dir.exists():
            with suppress(OSError):
                remove_tree_no_follow(stage_dir)
        return _map_generation_error(exc, stage_dir)


def verify_generation(
    gen_dir: Path,
    *,
    expected: GenerationDescriptor | None = None,
    check_dir_name: bool = True,
) -> GenerationDescriptor | LoadoutError:
    """Verify generation.json, every Skill hash and SKILL.md name, and every View symlink."""
    record_path = gen_dir / _RECORD_FILE
    try:
        record_stat = os.lstat(record_path)
        if stat.S_IMODE(record_stat.st_mode) & 0o222:
            return LoadoutError(ErrorCode.UNSAFE_TREE, str(record_path), _WRITABLE_GENERATION_ENTRY)
        raw = read_bytes_no_follow(record_path)
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(record_path), _GENERATION_IO_ERROR.format(cause=exc)
        )

    descriptor = parse_generation(raw)
    if isinstance(descriptor, LoadoutError):
        return descriptor

    if check_dir_name:
        if gen_dir.name != descriptor.generation_id:
            return LoadoutError(ErrorCode.INVALID_RECORD, str(gen_dir), _GENERATION_ID_MISMATCH)
        try:
            if stat.S_IMODE(os.lstat(gen_dir).st_mode) & 0o222:
                return LoadoutError(ErrorCode.UNSAFE_TREE, str(gen_dir), _WRITABLE_GENERATION_ENTRY)
        except OSError as exc:
            return LoadoutError(
                ErrorCode.IO_FAILURE, str(gen_dir), _GENERATION_IO_ERROR.format(cause=exc)
            )

    if expected is not None and descriptor != expected:
        return LoadoutError(
            ErrorCode.INVALID_RECORD, str(record_path), _GENERATION_DESCRIPTOR_MISMATCH
        )

    library_dir = gen_dir / _LIBRARY_DIR
    try:
        if stat.S_IMODE(os.lstat(library_dir).st_mode) & 0o222:
            return LoadoutError(ErrorCode.UNSAFE_TREE, str(library_dir), _WRITABLE_GENERATION_ENTRY)
        actual_names = set(os.listdir(library_dir))
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(library_dir), _GENERATION_IO_ERROR.format(cause=exc)
        )

    if actual_names != set(descriptor.library):
        return LoadoutError(ErrorCode.INVALID_RECORD, str(library_dir), _LIBRARY_ENTRIES_MISMATCH)

    try:
        with open_directory_root(str(library_dir)) as lib_fd:
            for name, skill in descriptor.library.items():
                observed = observe_directory_skill(
                    lib_fd,
                    name,
                    diagnostic_path=str(library_dir / name),
                    require_read_only=True,
                )
                if isinstance(observed, LoadoutError):
                    return observed
                declared, tree = observed
                if declared != name:
                    return LoadoutError(
                        ErrorCode.SOURCE_MISMATCH,
                        str(library_dir / name),
                        _SKILL_NAME_MISMATCH.format(name=name),
                    )
                if tree != skill.installed_tree:
                    return LoadoutError(
                        ErrorCode.SOURCE_MISMATCH,
                        str(library_dir / name),
                        _SKILL_HASH_MISMATCH.format(name=name),
                    )
    except (OSError, UnsafeTreeError, ChangedTreeError, UnsupportedRuntimeError) as exc:
        return _map_generation_error(exc, library_dir)

    view_error = _verify_views(gen_dir, descriptor.loadout)
    if view_error is not None:
        return view_error

    return descriptor


def _populate_stage(
    stage_dir: Path, descriptor: GenerationDescriptor, *, paths: ResolvedPaths
) -> LoadoutError | None:
    ensure_directory(stage_dir, mode=0o755)
    library_dir = stage_dir / _LIBRARY_DIR
    ensure_directory(library_dir, mode=0o755)

    for name, skill in descriptor.library.items():
        provenance = skill.subject.provenance
        copied: tuple[str, model.TreeIdentity] | LoadoutError
        match provenance:
            case model.DirectoryProvenance(root=root, path=rel_path):
                with open_directory_root(root) as root_fd:
                    copied = copy_directory_skill(
                        root_fd,
                        rel_path,
                        library_dir / name,
                        diagnostic_path=f"library.{name}",
                    )
            case model.GitProvenance(repository=repository, revision=revision, path=rel_path):
                cache_dir = ensure_commit(
                    paths, repository, revision, diagnostic_path=f"library.{name}"
                )
                if isinstance(cache_dir, LoadoutError):
                    return cache_dir
                copied = extract_git_skill(
                    cache_dir,
                    revision,
                    rel_path,
                    library_dir / name,
                    diagnostic_path=f"library.{name}",
                )
            case _:
                assert_never(provenance)

        if isinstance(copied, LoadoutError):
            return copied
        declared, tree = copied

        if declared != name:
            return LoadoutError(
                ErrorCode.SOURCE_MISMATCH,
                f"library.{name}",
                _SKILL_NAME_MISMATCH.format(name=name),
            )
        if tree != skill.subject.tree:
            return LoadoutError(
                ErrorCode.SOURCE_MISMATCH,
                f"library.{name}",
                _SKILL_HASH_MISMATCH.format(name=name),
            )
        freeze_tree_read_only(library_dir / name)

    _materialise_views(stage_dir, descriptor.loadout)
    write_bytes_atomic(stage_dir / _RECORD_FILE, descriptor.encode(), mode=0o444)
    os.chmod(library_dir, 0o555)
    return None


def _materialise_views(gen_dir: Path, loadout: model.Loadout) -> None:
    views_dir = gen_dir / _VIEWS_DIR
    shared_dir = views_dir / _SHARED_DIR
    additions_dir = views_dir / _ADDITIONS_DIR
    effective_dir = views_dir / _EFFECTIVE_DIR

    for directory in (views_dir, shared_dir, additions_dir, effective_dir):
        ensure_directory(directory, mode=0o755)

    for name in loadout.shared:
        os.symlink(f"../../{_LIBRARY_DIR}/{name}", shared_dir / name)

    for group, extras in loadout.additions.items():
        add_group = additions_dir / group
        eff_group = effective_dir / group
        ensure_directory(add_group, mode=0o755)
        ensure_directory(eff_group, mode=0o755)

        for name in extras:
            os.symlink(f"../../../{_LIBRARY_DIR}/{name}", add_group / name)
        for name in sorted(set(loadout.shared) | set(extras)):
            os.symlink(f"../../../{_LIBRARY_DIR}/{name}", eff_group / name)

    freeze_tree_read_only(views_dir)


def _verify_views(gen_dir: Path, loadout: model.Loadout) -> LoadoutError | None:
    views_dir = gen_dir / _VIEWS_DIR
    expected_groups = set(loadout.additions)

    error = _verify_view_dir(views_dir / _SHARED_DIR, loadout.shared, f"../../{_LIBRARY_DIR}")
    if error is not None:
        return error

    for sub, expected_map in (
        (_ADDITIONS_DIR, {g: tuple(names) for g, names in loadout.additions.items()}),
        (
            _EFFECTIVE_DIR,
            {
                group: tuple(sorted(set(loadout.shared) | set(names)))
                for group, names in loadout.additions.items()
            },
        ),
    ):
        parent = views_dir / sub
        try:
            actual_groups = set(os.listdir(parent))
        except OSError as exc:
            return LoadoutError(
                ErrorCode.IO_FAILURE, str(parent), _GENERATION_IO_ERROR.format(cause=exc)
            )
        if actual_groups != expected_groups:
            return LoadoutError(
                ErrorCode.INVALID_RECORD, str(parent), _VIEW_MISMATCH.format(view=sub)
            )
        for group, members in expected_map.items():
            error = _verify_view_dir(parent / group, members, f"../../../{_LIBRARY_DIR}")
            if error is not None:
                return error

    return None


def _verify_view_dir(
    view_dir: Path, expected_names: tuple[str, ...], target_prefix: str
) -> LoadoutError | None:
    try:
        if stat.S_IMODE(os.lstat(view_dir).st_mode) & 0o222:
            return LoadoutError(ErrorCode.UNSAFE_TREE, str(view_dir), _WRITABLE_GENERATION_ENTRY)
        actual = set(os.listdir(view_dir))
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(view_dir), _GENERATION_IO_ERROR.format(cause=exc)
        )
    if actual != set(expected_names):
        return LoadoutError(
            ErrorCode.INVALID_RECORD, str(view_dir), _VIEW_MISMATCH.format(view=view_dir.name)
        )

    for name in expected_names:
        link_path = view_dir / name
        try:
            target = os.readlink(link_path)
        except OSError:
            return LoadoutError(
                ErrorCode.INVALID_RECORD, str(link_path), _VIEW_MISMATCH.format(view=view_dir.name)
            )
        if target != f"{target_prefix}/{name}":
            return LoadoutError(
                ErrorCode.INVALID_RECORD, str(link_path), _VIEW_MISMATCH.format(view=view_dir.name)
            )

    return None


def _parse_library(
    value: object, address: Address[MapNode[_GenSkillRecord]]
) -> dict[str, GenerationSkill] | LoadoutError:
    records = check_object(value, address)
    if isinstance(records, LoadoutError):
        return records

    result: dict[str, GenerationSkill] = {}
    for raw_name, raw_entry in records.items():
        item_addr = address[raw_name]
        name = check_name(raw_name, item_addr)
        if isinstance(name, LoadoutError):
            return name

        record = check_fields(raw_entry, item_addr, spec=_GEN_SKILL_SPEC)
        if isinstance(record, LoadoutError):
            return record

        subject = parse_subject(record[_GenSkillRecord.subject], item_addr[_GenSkillRecord.subject])
        if isinstance(subject, LoadoutError):
            return subject
        if subject.name != name:
            return LoadoutError.at(ErrorCode.INVALID_RECORD, item_addr, _NAME_MISMATCH)

        installed_tree = parse_tree_identity(
            record[_GenSkillRecord.installed_tree], item_addr[_GenSkillRecord.installed_tree]
        )
        if isinstance(installed_tree, LoadoutError):
            return installed_tree

        state = _parse_state(record, item_addr)
        if isinstance(state, LoadoutError):
            return state

        former = _parse_former_names(
            record.get(_GenSkillRecord.former_names, []),
            item_addr[_GenSkillRecord.former_names],
        )
        if isinstance(former, LoadoutError):
            return former

        result[name] = GenerationSkill(
            subject=subject,
            installed_tree=installed_tree,
            state=state,
            former_names=former,
        )

    return result


def _parse_state(
    record: Record[_GenSkillRecord], address: Address[_GenSkillRecord]
) -> model.LibraryState | LoadoutError:
    state_val = record[_GenSkillRecord.state]
    if state_val == schema.AVAILABLE_STATE:
        if record.has(_GenSkillRecord.archive_reason):
            return LoadoutError.at(
                ErrorCode.INVALID_RECORD,
                address[_GenSkillRecord.archive_reason],
                _ARCHIVE_REASON_FORBIDDEN,
            )
        return model.Available()

    if state_val != schema.ARCHIVED_STATE:
        return LoadoutError.at(
            ErrorCode.INVALID_RECORD, address[_GenSkillRecord.state], _STATE_INVALID
        )

    reason = check_string(
        record.get(_GenSkillRecord.archive_reason),
        address[_GenSkillRecord.archive_reason],
        nonempty=True,
    )
    if isinstance(reason, LoadoutError):
        return LoadoutError.at(
            ErrorCode.INVALID_RECORD,
            address[_GenSkillRecord.archive_reason],
            _ARCHIVE_REASON_REQUIRED,
        )

    return model.Archived(reason)


def _parse_former_names(
    value: object, address: Address[SequenceNode[ValueNode]]
) -> tuple[str, ...] | LoadoutError:
    if not isinstance(value, list):
        return LoadoutError.at(ErrorCode.INVALID_RECORD, address, _ARRAY_REQUIRED)

    names: list[str] = []
    for index, raw in enumerate(cast(list[object], value)):
        name = check_name(raw, address[index])
        if isinstance(name, LoadoutError):
            return name
        names.append(name)

    return tuple(names)


def _encode_gen_skill(skill: GenerationSkill) -> dict[str, object]:
    record = Record[_GenSkillRecord]()
    record[_GenSkillRecord.subject] = encode_subject(skill.subject)
    record[_GenSkillRecord.installed_tree] = encode_tree_identity(skill.installed_tree)
    match skill.state:
        case model.Available():
            record[_GenSkillRecord.state] = schema.AVAILABLE_STATE
        case model.Archived(reason=reason):
            record[_GenSkillRecord.state] = schema.ARCHIVED_STATE
            record[_GenSkillRecord.archive_reason] = reason
        case _:
            assert_never(skill.state)

    if skill.former_names:
        record[_GenSkillRecord.former_names] = list(skill.former_names)
    return record.value


def _map_generation_error(exc: Exception, path: Path) -> LoadoutError:
    if isinstance(exc, UnsupportedRuntimeError):
        return LoadoutError(ErrorCode.UNSUPPORTED_RUNTIME, "$", str(exc))
    if isinstance(exc, UnsafeTreeError):
        return LoadoutError(ErrorCode.UNSAFE_TREE, str(path), str(exc))
    if isinstance(exc, ChangedTreeError):
        return LoadoutError(ErrorCode.SOURCE_MISMATCH, str(path), str(exc))
    return LoadoutError(ErrorCode.IO_FAILURE, str(path), _GENERATION_IO_ERROR.format(cause=exc))
