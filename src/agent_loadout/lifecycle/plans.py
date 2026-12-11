"""
Pure transition Plan construction, saved Plans, and offline Rollback selection.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Final, Literal

from ..core.errors import ErrorCode, LoadoutError
from ..core.fields import Address, Field, MapNode, Record, RecordNode, RecordSpec, ValueNode
from ..core.model import DesiredPolicy, HarnessBinding, Loadout, MachineBindings
from ..core.paths import ResolvedPaths
from ..core.records import (
    check_fields,
    check_schema_version,
    decode_json,
    encode_canonical_json,
    format_utc,
    record_id,
)
from ..core.schema import Binding
from ..review.reviews import load_reviews
from ..storage.filesystem import ensure_directory, read_bytes_no_follow, write_bytes_atomic
from ..storage.locks import LockGuard, check_installation_pairing
from .generations import (
    GenerationDescriptor,
    encode_generation,
    measure_generation,
    parse_generation,
    verify_generation,
)
from .harnesses import check_link_readiness, lower_bindings
from .publications import (
    PublicationHistory,
    PublicationRecord,
    check_optional_hex,
    derive_publication_id,
    encode_bindings_map,
    load_publication_history,
    observed_current,
    parse_approvals_map,
    parse_bindings_map,
)

_PLAN_VERSION: Final = 1
_PLAN_DOMAIN = b"agent-loadout-plan-v1"

type PlanIntent = Literal["publish", "rollback"]

_INVALID_INTENT = "expected publish or rollback intent"
_PLAN_NOT_FOUND = "Plan {plan_id!a} does not exist"
_PLAN_IO_ERROR = "cannot access Plan: {cause}"
_PLAN_ID_MISMATCH = "Plan record does not match its filename ID"
_CURRENT_DRIFT = "live current symlink does not match the latest Publication"
_NO_PREDECESSOR = "no earlier Publication is available for Rollback"
_PUBLICATION_NOT_FOUND = "Publication {pub_id!a} does not exist in history"


class _PlanDoc(RecordNode):
    schema_version: Final[Field[_PlanDoc, ValueNode]] = Field("schema_version")
    intent: Final[Field[_PlanDoc, ValueNode]] = Field("intent")
    before_publication_id: Final[Field[_PlanDoc, ValueNode]] = Field("before_publication_id")
    before_generation_id: Final[Field[_PlanDoc, ValueNode]] = Field("before_generation_id")
    before_bindings: Final[Field[_PlanDoc, MapNode[Binding]]] = Field("before_bindings")
    target_generation: Final[Field[_PlanDoc, ValueNode]] = Field("target_generation")
    target_bindings: Final[Field[_PlanDoc, MapNode[Binding]]] = Field("target_bindings")
    approvals: Final[Field[_PlanDoc, MapNode[ValueNode]]] = Field("approvals")


_PLAN_SPEC: Final[RecordSpec[_PlanDoc]] = RecordSpec(
    required=(
        _PlanDoc.schema_version,
        _PlanDoc.intent,
        _PlanDoc.before_publication_id,
        _PlanDoc.before_generation_id,
        _PlanDoc.before_bindings,
        _PlanDoc.target_generation,
        _PlanDoc.target_bindings,
        _PlanDoc.approvals,
    ),
)
_PLAN_ROOT: Final[Address[_PlanDoc]] = Address(context="plan")


@dataclass(frozen=True, slots=True)
class Plan:
    """
    Exact transition from observed state to a verified target Generation and bindings.
    """

    intent: PlanIntent
    before_publication_id: str | None
    before_generation_id: str | None
    before_bindings: Mapping[str, HarnessBinding]
    target_descriptor: GenerationDescriptor
    target_bindings: Mapping[str, HarnessBinding]
    approvals: Mapping[str, str]

    @property
    def target_generation_id(self) -> str:
        return self.target_descriptor.generation_id

    @property
    def plan_id(self) -> str:
        return record_id(_PLAN_DOMAIN, encode_plan(self))

    @property
    def is_noop(self) -> bool:
        return self.before_generation_id == self.target_generation_id and dict(
            self.before_bindings
        ) == dict(self.target_bindings)


@dataclass(frozen=True, slots=True)
class PlanSummary:
    """
    Human-friendly delta summary derived from a Plan.
    """

    added_skills: tuple[str, ...]
    removed_skills: tuple[str, ...]
    changed_skills: tuple[str, ...]
    bindings_changed: bool
    is_noop: bool
    loadout_changed: bool = False


def encode_plan(plan: Plan) -> bytes:
    """
    Encode a Plan into canonical JSON bytes.
    """
    raw_gen = decode_json(encode_generation(plan.target_descriptor))
    assert not isinstance(raw_gen, LoadoutError)

    doc = Record[_PlanDoc]()
    doc[_PlanDoc.schema_version] = _PLAN_VERSION
    doc[_PlanDoc.intent] = plan.intent
    doc[_PlanDoc.before_publication_id] = plan.before_publication_id
    doc[_PlanDoc.before_generation_id] = plan.before_generation_id
    doc[_PlanDoc.before_bindings] = encode_bindings_map(plan.before_bindings)
    doc[_PlanDoc.target_generation] = raw_gen
    doc[_PlanDoc.target_bindings] = encode_bindings_map(plan.target_bindings)
    doc[_PlanDoc.approvals] = dict(plan.approvals)
    return encode_canonical_json(doc.value)


def parse_plan(data: bytes | str) -> Plan | LoadoutError:
    """
    Decode and validate a saved Plan JSON document.
    """
    decoded = decode_json(data)
    if isinstance(decoded, LoadoutError):
        return decoded

    record = check_fields(decoded, _PLAN_ROOT, spec=_PLAN_SPEC)
    if isinstance(record, LoadoutError):
        return record

    version = check_schema_version(
        record[_PlanDoc.schema_version],
        _PLAN_ROOT[_PlanDoc.schema_version],
        expected=_PLAN_VERSION,
    )
    if isinstance(version, LoadoutError):
        return version

    raw_intent = record[_PlanDoc.intent]
    if raw_intent not in ("publish", "rollback"):
        return LoadoutError.at(
            ErrorCode.INVALID_RECORD, _PLAN_ROOT[_PlanDoc.intent], _INVALID_INTENT
        )
    intent: PlanIntent = "publish" if raw_intent == "publish" else "rollback"

    before_pub = check_optional_hex(
        record[_PlanDoc.before_publication_id], _PLAN_ROOT[_PlanDoc.before_publication_id]
    )
    if isinstance(before_pub, LoadoutError):
        return before_pub

    before_gen = check_optional_hex(
        record[_PlanDoc.before_generation_id], _PLAN_ROOT[_PlanDoc.before_generation_id]
    )
    if isinstance(before_gen, LoadoutError):
        return before_gen

    before_bindings = parse_bindings_map(
        record[_PlanDoc.before_bindings], _PLAN_ROOT[_PlanDoc.before_bindings]
    )
    if isinstance(before_bindings, LoadoutError):
        return before_bindings

    target_gen = parse_generation(encode_canonical_json(record[_PlanDoc.target_generation]))
    if isinstance(target_gen, LoadoutError):
        return target_gen

    target_bindings = parse_bindings_map(
        record[_PlanDoc.target_bindings],
        _PLAN_ROOT[_PlanDoc.target_bindings],
        loadout=target_gen.loadout,
    )
    if isinstance(target_bindings, LoadoutError):
        return target_bindings

    approvals = parse_approvals_map(record[_PlanDoc.approvals], _PLAN_ROOT[_PlanDoc.approvals])
    if isinstance(approvals, LoadoutError):
        return approvals

    return Plan(
        intent=intent,
        before_publication_id=before_pub,
        before_generation_id=before_gen,
        before_bindings=before_bindings,
        target_descriptor=target_gen,
        target_bindings=target_bindings,
        approvals=approvals,
    )


def save_plan(guard: LockGuard, plan: Plan) -> Path | LoadoutError:
    """
    Persist a Plan under plans/<plan-id>.json.
    """
    try:
        ensure_directory(guard.paths.plans_dir, mode=0o700)
        plan_path = guard.paths.plans_dir / f"{plan.plan_id}.json"
        if not plan_path.exists():
            write_bytes_atomic(plan_path, encode_plan(plan), mode=0o600)
        return plan_path
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(guard.paths.plans_dir), _PLAN_IO_ERROR.format(cause=exc)
        )


def load_plan(paths: ResolvedPaths, plan_id: str) -> Plan | LoadoutError:
    """
    Read and verify a saved Plan by its exact ID.
    """
    plan_path = paths.plans_dir / f"{plan_id}.json"
    try:
        raw = read_bytes_no_follow(plan_path)
    except FileNotFoundError:
        return LoadoutError(
            ErrorCode.NOT_FOUND, str(plan_path), _PLAN_NOT_FOUND.format(plan_id=plan_id)
        )
    except OSError as exc:
        return LoadoutError(ErrorCode.IO_FAILURE, str(plan_path), _PLAN_IO_ERROR.format(cause=exc))

    plan = parse_plan(raw)
    if isinstance(plan, LoadoutError):
        return plan

    if plan.plan_id != plan_id:
        return LoadoutError(ErrorCode.INVALID_RECORD, str(plan_path), _PLAN_ID_MISMATCH)

    return plan


def build_publish_plan(
    paths: ResolvedPaths, desired: DesiredPolicy, locations: MachineBindings
) -> Plan | LoadoutError:
    """
    Compute a complete Publish Plan from desired policy, locations, and current state.
    """
    pairing_error = check_installation_pairing(paths)
    if pairing_error is not None:
        return pairing_error

    baseline = _checked_baseline(paths)
    if isinstance(baseline, LoadoutError):
        return baseline
    latest_pub, before_gen_id, before_bindings = baseline

    descriptor = measure_generation(desired, locations, paths=paths)
    if isinstance(descriptor, LoadoutError):
        return descriptor

    authority = load_reviews(paths.reviews_path, allow_absent=latest_pub is None)
    if isinstance(authority, LoadoutError):
        return authority

    approvals = authority.authorise(descriptor.subjects)
    if isinstance(approvals, LoadoutError):
        return approvals

    before_links = lower_bindings(before_bindings, paths)
    if isinstance(before_links, LoadoutError):
        return before_links

    target_links = lower_bindings(locations.harness_bindings, paths)
    if isinstance(target_links, LoadoutError):
        return target_links

    readiness = check_link_readiness(target_links, owned_links=before_links)
    if readiness is not None:
        return readiness

    return Plan(
        intent="publish",
        before_publication_id=None if latest_pub is None else latest_pub.publication_id,
        before_generation_id=before_gen_id,
        before_bindings=before_bindings,
        target_descriptor=descriptor,
        target_bindings=locations.harness_bindings,
        approvals=approvals,
    )


def build_rollback_plan(
    paths: ResolvedPaths, *, target_publication_id: str | None = None
) -> Plan | LoadoutError:
    """
    Compute an offline Rollback Plan to the immediate predecessor or a named Publication.
    """
    pairing_error = check_installation_pairing(paths)
    if pairing_error is not None:
        return pairing_error

    history = load_publication_history(paths)
    if isinstance(history, LoadoutError):
        return history
    records = history.records

    baseline = _checked_baseline(paths, history=history)
    if isinstance(baseline, LoadoutError):
        return baseline
    latest_pub, before_gen_id, before_bindings = baseline
    if latest_pub is None or history.is_detached or len(records) < 2:
        return LoadoutError(ErrorCode.NOT_FOUND, str(paths.publications_path), _NO_PREDECESSOR)

    if target_publication_id is None:
        chosen = records[-2]
    else:
        matches = [item for item in records[:-1] if item.publication_id == target_publication_id]
        if not matches:
            return LoadoutError(
                ErrorCode.NOT_FOUND,
                str(paths.publications_path),
                _PUBLICATION_NOT_FOUND.format(pub_id=target_publication_id),
            )
        chosen = matches[-1]

    descriptor = verify_generation(paths.generations_dir / chosen.generation_id)
    if isinstance(descriptor, LoadoutError):
        return descriptor

    authority = load_reviews(paths.reviews_path)
    if isinstance(authority, LoadoutError):
        return authority

    approvals = authority.authorise(descriptor.subjects, saved_witnesses=chosen.approvals)
    if isinstance(approvals, LoadoutError):
        return approvals

    before_links = lower_bindings(before_bindings, paths)
    if isinstance(before_links, LoadoutError):
        return before_links

    target_links = lower_bindings(chosen.bindings, paths)
    if isinstance(target_links, LoadoutError):
        return target_links

    readiness = check_link_readiness(target_links, owned_links=before_links)
    if readiness is not None:
        return readiness

    return Plan(
        intent="rollback",
        before_publication_id=latest_pub.publication_id,
        before_generation_id=before_gen_id,
        before_bindings=before_bindings,
        target_descriptor=descriptor,
        target_bindings=chosen.bindings,
        approvals=approvals,
    )


def summarise_plan(paths: ResolvedPaths, plan: Plan) -> PlanSummary:
    """
    Summarise added, removed, and changed Skills plus binding changes.
    """
    before_library: Mapping[str, object] = {}
    before_loadout: Loadout | None = None
    if plan.before_generation_id is not None:
        before_desc = verify_generation(paths.generations_dir / plan.before_generation_id)
        if isinstance(before_desc, GenerationDescriptor):
            before_library = before_desc.library
            before_loadout = before_desc.loadout

    after_library = plan.target_descriptor.library
    added = tuple(sorted(after_library.keys() - before_library.keys()))
    removed = tuple(sorted(before_library.keys() - after_library.keys()))
    changed = tuple(
        sorted(
            name
            for name in before_library.keys() & after_library.keys()
            if before_library[name] != after_library[name]
        )
    )
    return PlanSummary(
        added_skills=added,
        removed_skills=removed,
        changed_skills=changed,
        bindings_changed=dict(plan.before_bindings) != dict(plan.target_bindings),
        loadout_changed=before_loadout is not None
        and before_loadout != plan.target_descriptor.loadout,
        is_noop=plan.is_noop,
    )


def new_publication_record(plan: Plan, *, now: datetime | None = None) -> PublicationRecord:
    """
    Construct the PublicationRecord for an executed Plan.
    """
    recorded_at = format_utc(datetime.now(UTC) if now is None else now)
    pub_id = derive_publication_id(
        plan.target_generation_id,
        plan.target_bindings,
        plan.approvals,
        recorded_at,
        before_publication_id=plan.before_publication_id,
    )
    return PublicationRecord(
        publication_id=pub_id,
        generation_id=plan.target_generation_id,
        bindings=plan.target_bindings,
        approvals=plan.approvals,
        recorded_at=recorded_at,
    )


def _checked_baseline(
    paths: ResolvedPaths, *, history: PublicationHistory | None = None
) -> tuple[PublicationRecord | None, str | None, Mapping[str, HarnessBinding]] | LoadoutError:
    loaded = load_publication_history(paths) if history is None else history
    if isinstance(loaded, LoadoutError):
        return loaded

    observed = observed_current(paths)
    if isinstance(observed, LoadoutError):
        return observed

    latest = loaded.latest
    if latest is None:
        if observed is not None:
            return LoadoutError(ErrorCode.UNMANAGED_STATE, str(paths.current_path), _CURRENT_DRIFT)
        return None, None, MappingProxyType({})

    if loaded.is_detached:
        if observed is not None:
            return LoadoutError(ErrorCode.UNMANAGED_STATE, str(paths.current_path), _CURRENT_DRIFT)
        return latest, None, MappingProxyType({})

    if observed is None or observed.generation_id != latest.generation_id:
        return LoadoutError(ErrorCode.UNMANAGED_STATE, str(paths.current_path), _CURRENT_DRIFT)
    if observed.publication_id is not None and observed.publication_id != latest.publication_id:
        return LoadoutError(ErrorCode.UNMANAGED_STATE, str(paths.current_path), _CURRENT_DRIFT)

    return latest, observed.generation_id, latest.bindings
