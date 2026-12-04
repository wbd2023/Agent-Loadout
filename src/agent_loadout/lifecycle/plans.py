"""Publication history, pure Plan construction, saved Plans, and offline Rollback selection."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Final, Literal, cast

from ..core.config import encode_view, parse_view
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
from ..core.model import DesiredPolicy, HarnessBinding, Loadout, MachineBindings
from ..core.paths import ResolvedPaths
from ..core.records import (
    check_absolute_path,
    check_fields,
    check_hex,
    check_name,
    check_object,
    check_schema_version,
    check_utc,
    decode_json,
    encode_canonical_json,
    format_utc,
    record_id,
)
from ..core.schema import Binding
from ..review.reviews import load_reviews
from ..storage.filesystem import ensure_directory, read_bytes_no_follow, write_bytes_atomic
from ..storage.locks import LockGuard
from .generations import (
    GenerationDescriptor,
    encode_generation,
    measure_generation,
    parse_generation,
    verify_generation,
)
from .harnesses import check_link_readiness, lower_bindings

_PUBS_VERSION: Final = 1
_PLAN_VERSION: Final = 1
_PUB_DOMAIN = b"agent-loadout-publication-v1"
_PLAN_DOMAIN = b"agent-loadout-plan-v1"
_ID_WIDTH = 64

type PlanIntent = Literal["publish", "rollback"]

_ARRAY_REQUIRED = "expected array"
_INVALID_INTENT = "expected publish or rollback intent"
_PUBS_IO_ERROR = "cannot access publications.json: {cause}"
_PLAN_NOT_FOUND = "Plan {plan_id!a} does not exist"
_PLAN_IO_ERROR = "cannot access Plan: {cause}"
_PLAN_ID_MISMATCH = "Plan record does not match its filename ID"
_UNEXPECTED_CURRENT_TARGET = "unexpected current symlink target: {target!a}"
_CURRENT_DRIFT = "live current symlink does not match the latest Publication"
_NO_PREDECESSOR = "no earlier Publication is available for Rollback"
_PUBLICATION_NOT_FOUND = "Publication {pub_id!a} does not exist in history"


class _PublicationItem(RecordNode):
    publication_id: Final[Field[_PublicationItem, ValueNode]] = Field("publication_id")
    generation_id: Final[Field[_PublicationItem, ValueNode]] = Field("generation_id")
    bindings: Final[Field[_PublicationItem, MapNode[Binding]]] = Field("bindings")
    approvals: Final[Field[_PublicationItem, MapNode[ValueNode]]] = Field("approvals")
    recorded_at: Final[Field[_PublicationItem, ValueNode]] = Field("recorded_at")


class _PublicationsDoc(RecordNode):
    schema_version: Final[Field[_PublicationsDoc, ValueNode]] = Field("schema_version")
    publications: Final[Field[_PublicationsDoc, SequenceNode[_PublicationItem]]] = Field(
        "publications"
    )
    detached_after: Final[Field[_PublicationsDoc, ValueNode]] = Field("detached_after")


class _PlanDoc(RecordNode):
    schema_version: Final[Field[_PlanDoc, ValueNode]] = Field("schema_version")
    intent: Final[Field[_PlanDoc, ValueNode]] = Field("intent")
    before_publication_id: Final[Field[_PlanDoc, ValueNode]] = Field("before_publication_id")
    before_generation_id: Final[Field[_PlanDoc, ValueNode]] = Field("before_generation_id")
    before_bindings: Final[Field[_PlanDoc, MapNode[Binding]]] = Field("before_bindings")
    target_generation: Final[Field[_PlanDoc, ValueNode]] = Field("target_generation")
    target_bindings: Final[Field[_PlanDoc, MapNode[Binding]]] = Field("target_bindings")
    approvals: Final[Field[_PlanDoc, MapNode[ValueNode]]] = Field("approvals")


_PUB_ITEM_SPEC: Final[RecordSpec[_PublicationItem]] = RecordSpec(
    required=(
        _PublicationItem.publication_id,
        _PublicationItem.generation_id,
        _PublicationItem.bindings,
        _PublicationItem.approvals,
        _PublicationItem.recorded_at,
    ),
)
_PUBS_SPEC: Final[RecordSpec[_PublicationsDoc]] = RecordSpec(
    required=(_PublicationsDoc.schema_version, _PublicationsDoc.publications),
    optional=(_PublicationsDoc.detached_after,),
)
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
_PUBS_ROOT: Final[Address[_PublicationsDoc]] = Address(context="publications")
_PLAN_ROOT: Final[Address[_PlanDoc]] = Address(context="plan")
_BINDING_SPEC: Final[RecordSpec[Binding]] = RecordSpec(required=(Binding.path, Binding.view))


@dataclass(frozen=True, slots=True)
class PublicationRecord:
    """One committed Publication entry in append-only publications.json."""

    publication_id: str
    generation_id: str
    bindings: Mapping[str, HarnessBinding]
    approvals: Mapping[str, str]
    recorded_at: str


@dataclass(frozen=True, slots=True)
class Plan:
    """Exact transition from observed state to a verified target Generation and bindings."""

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
    """Human-friendly delta summary derived from a Plan."""

    added_skills: tuple[str, ...]
    removed_skills: tuple[str, ...]
    changed_skills: tuple[str, ...]
    bindings_changed: bool
    is_noop: bool


@dataclass(frozen=True, slots=True)
class ObservedCurrent:
    """Live Publication and Generation targeted by data_root/current."""

    publication_id: str | None
    generation_id: str


@dataclass(frozen=True, slots=True)
class PublicationHistory:
    """Append-only Publication log plus optional revoked-recovery detachment marker."""

    records: tuple[PublicationRecord, ...]
    detached_after: str | None = None

    @property
    def latest(self) -> PublicationRecord | None:
        return self.records[-1] if self.records else None

    @property
    def is_detached(self) -> bool:
        return self.latest is not None and self.detached_after == self.latest.publication_id


def derive_publication_id(
    generation_id: str,
    bindings: Mapping[str, HarnessBinding],
    approvals: Mapping[str, str],
    recorded_at: str,
    *,
    before_publication_id: str | None = None,
) -> str:
    """Derive a unique canonical Publication ID."""
    payload: dict[str, object] = {
        "generation_id": generation_id,
        "bindings": encode_bindings_map(bindings),
        "approvals": dict(approvals),
        "recorded_at": recorded_at,
    }
    if before_publication_id is not None:
        payload["before_publication_id"] = before_publication_id
    return record_id(_PUB_DOMAIN, encode_canonical_json(payload))


def parse_publication_history(
    data: bytes | str, *, loadouts_by_gen: Mapping[str, Loadout] | None = None
) -> PublicationHistory | LoadoutError:
    """Decode and validate publications.json including any detached_after marker."""
    decoded = decode_json(data)
    if isinstance(decoded, LoadoutError):
        return decoded

    record = check_fields(decoded, _PUBS_ROOT, spec=_PUBS_SPEC)
    if isinstance(record, LoadoutError):
        return record

    version = check_schema_version(
        record[_PublicationsDoc.schema_version],
        _PUBS_ROOT[_PublicationsDoc.schema_version],
        expected=_PUBS_VERSION,
    )
    if isinstance(version, LoadoutError):
        return version

    raw_items = record[_PublicationsDoc.publications]
    if not isinstance(raw_items, list):
        return LoadoutError.at(
            ErrorCode.INVALID_RECORD, _PUBS_ROOT[_PublicationsDoc.publications], _ARRAY_REQUIRED
        )

    items: list[PublicationRecord] = []
    list_addr = _PUBS_ROOT[_PublicationsDoc.publications]
    for index, raw in enumerate(cast(list[object], raw_items)):
        item_addr = list_addr[index]
        item_rec = check_fields(raw, item_addr, spec=_PUB_ITEM_SPEC)
        if isinstance(item_rec, LoadoutError):
            return item_rec

        pub_id = check_hex(
            item_rec[_PublicationItem.publication_id],
            item_addr[_PublicationItem.publication_id],
            width=_ID_WIDTH,
        )
        if isinstance(pub_id, LoadoutError):
            return pub_id

        gen_id = check_hex(
            item_rec[_PublicationItem.generation_id],
            item_addr[_PublicationItem.generation_id],
            width=_ID_WIDTH,
        )
        if isinstance(gen_id, LoadoutError):
            return gen_id

        loadout = None if loadouts_by_gen is None else loadouts_by_gen.get(gen_id)
        bindings = parse_bindings_map(
            item_rec[_PublicationItem.bindings],
            item_addr[_PublicationItem.bindings],
            loadout=loadout,
        )
        if isinstance(bindings, LoadoutError):
            return bindings

        approvals = parse_approvals_map(
            item_rec[_PublicationItem.approvals], item_addr[_PublicationItem.approvals]
        )
        if isinstance(approvals, LoadoutError):
            return approvals

        recorded_at = check_utc(
            item_rec[_PublicationItem.recorded_at], item_addr[_PublicationItem.recorded_at]
        )
        if isinstance(recorded_at, LoadoutError):
            return recorded_at

        items.append(
            PublicationRecord(
                publication_id=pub_id,
                generation_id=gen_id,
                bindings=bindings,
                approvals=approvals,
                recorded_at=recorded_at,
            )
        )

    detached_after = _check_optional_hex(
        record.get(_PublicationsDoc.detached_after),
        _PUBS_ROOT[_PublicationsDoc.detached_after],
    )
    if isinstance(detached_after, LoadoutError):
        return detached_after

    return PublicationHistory(records=tuple(items), detached_after=detached_after)


def parse_publications(
    data: bytes | str, *, loadouts_by_gen: Mapping[str, Loadout] | None = None
) -> tuple[PublicationRecord, ...] | LoadoutError:
    """Decode and validate publications.json records."""
    history = parse_publication_history(data, loadouts_by_gen=loadouts_by_gen)
    if isinstance(history, LoadoutError):
        return history
    return history.records


def encode_publications(
    records: tuple[PublicationRecord, ...], *, detached_after: str | None = None
) -> bytes:
    """Encode publications.json in canonical form."""
    doc = Record[_PublicationsDoc]()
    doc[_PublicationsDoc.schema_version] = _PUBS_VERSION
    doc[_PublicationsDoc.publications] = [_encode_publication(item) for item in records]
    if detached_after is not None:
        doc[_PublicationsDoc.detached_after] = detached_after
    return encode_canonical_json(doc.value)


def load_publication_history(paths: ResolvedPaths) -> PublicationHistory | LoadoutError:
    """Read publications.json; returns an empty history before the first Publication."""
    try:
        raw = read_bytes_no_follow(paths.publications_path)
    except FileNotFoundError:
        return PublicationHistory(records=())
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE,
            str(paths.publications_path),
            _PUBS_IO_ERROR.format(cause=exc),
        )

    return parse_publication_history(raw)


def load_publications(paths: ResolvedPaths) -> tuple[PublicationRecord, ...] | LoadoutError:
    """Read publications.json; returns an empty tuple before the first Publication."""
    history = load_publication_history(paths)
    if isinstance(history, LoadoutError):
        return history
    return history.records


def append_publication(
    guard: LockGuard, record: PublicationRecord
) -> tuple[PublicationRecord, ...] | LoadoutError:
    """Append a committed PublicationRecord to publications.json idempotently."""
    history = load_publication_history(guard.paths)
    if isinstance(history, LoadoutError):
        return history
    existing = history.records

    if (
        existing
        and existing[-1].publication_id == record.publication_id
        and history.detached_after is None
    ):
        return existing

    updated = (
        existing
        if existing and existing[-1].publication_id == record.publication_id
        else (*existing, record)
    )
    try:
        write_bytes_atomic(guard.paths.publications_path, encode_publications(updated), mode=0o600)
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE,
            str(guard.paths.publications_path),
            _PUBS_IO_ERROR.format(cause=exc),
        )

    return updated


def mark_publications_detached(
    guard: LockGuard, publication_id: str | None
) -> PublicationHistory | LoadoutError:
    """Record explicit detachment after abandoning recovery of a revoked predecessor."""
    history = load_publication_history(guard.paths)
    if isinstance(history, LoadoutError):
        return history
    next_history = PublicationHistory(records=history.records, detached_after=publication_id)
    try:
        write_bytes_atomic(
            guard.paths.publications_path,
            encode_publications(next_history.records, detached_after=next_history.detached_after),
            mode=0o600,
        )
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE,
            str(guard.paths.publications_path),
            _PUBS_IO_ERROR.format(cause=exc),
        )
    return next_history


def encode_plan(plan: Plan) -> bytes:
    """Encode a Plan into canonical JSON bytes."""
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
    """Decode and validate a saved Plan JSON document."""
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

    before_pub = _check_optional_hex(
        record[_PlanDoc.before_publication_id], _PLAN_ROOT[_PlanDoc.before_publication_id]
    )
    if isinstance(before_pub, LoadoutError):
        return before_pub

    before_gen = _check_optional_hex(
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
    """Persist a Plan under plans/<plan-id>.json."""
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
    """Read and verify a saved Plan by its exact ID."""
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


def observed_current(paths: ResolvedPaths) -> ObservedCurrent | None | LoadoutError:
    """Read the Publication and Generation targeted by current, or None when absent."""
    try:
        target = os.readlink(paths.current_path)
    except FileNotFoundError:
        return None
    except OSError as exc:
        return LoadoutError(ErrorCode.UNMANAGED_STATE, str(paths.current_path), str(exc))

    pub_prefix = "publications/"
    if target.startswith(pub_prefix):
        pub_id = target.removeprefix(pub_prefix)
        if not pub_id or "/" in pub_id:
            return LoadoutError(
                ErrorCode.UNMANAGED_STATE,
                str(paths.current_path),
                _UNEXPECTED_CURRENT_TARGET.format(target=target),
            )
        pub_link = paths.publications_dir / pub_id
        try:
            gen_target = os.readlink(pub_link)
        except OSError as exc:
            return LoadoutError(ErrorCode.UNMANAGED_STATE, str(pub_link), str(exc))
        gen_prefix = "../generations/"
        gen_id = gen_target.removeprefix(gen_prefix)
        if not gen_target.startswith(gen_prefix) or not gen_id or "/" in gen_id:
            return LoadoutError(
                ErrorCode.UNMANAGED_STATE,
                str(pub_link),
                _UNEXPECTED_CURRENT_TARGET.format(target=gen_target),
            )
        return ObservedCurrent(publication_id=pub_id, generation_id=gen_id)

    legacy_prefix = "generations/"
    if target.startswith(legacy_prefix):
        gen_id = target.removeprefix(legacy_prefix)
        if not gen_id or "/" in gen_id:
            return LoadoutError(
                ErrorCode.UNMANAGED_STATE,
                str(paths.current_path),
                _UNEXPECTED_CURRENT_TARGET.format(target=target),
            )
        return ObservedCurrent(publication_id=None, generation_id=gen_id)

    return LoadoutError(
        ErrorCode.UNMANAGED_STATE,
        str(paths.current_path),
        _UNEXPECTED_CURRENT_TARGET.format(target=target),
    )


def observed_current_generation(paths: ResolvedPaths) -> str | None | LoadoutError:
    """Read the generation ID targeted by current, or None when current is absent."""
    observed = observed_current(paths)
    if isinstance(observed, LoadoutError) or observed is None:
        return observed
    return observed.generation_id


def build_publish_plan(
    paths: ResolvedPaths, desired: DesiredPolicy, locations: MachineBindings
) -> Plan | LoadoutError:
    """Compute a complete Publish Plan from desired policy, locations, and current state."""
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
    """Compute an offline Rollback Plan to the immediate predecessor or a named Publication."""
    history = load_publication_history(paths)
    if isinstance(history, LoadoutError):
        return history
    records = history.records

    baseline = _checked_baseline(paths, history=history)
    if isinstance(baseline, LoadoutError):
        return baseline
    latest_pub, before_gen_id, before_bindings = baseline
    if latest_pub is None or len(records) < 2:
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
    """Summarise added, removed, and changed Skills plus binding changes."""
    before_library: Mapping[str, object] = {}
    if plan.before_generation_id is not None:
        before_desc = verify_generation(paths.generations_dir / plan.before_generation_id)
        if isinstance(before_desc, GenerationDescriptor):
            before_library = before_desc.library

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
        is_noop=plan.is_noop,
    )


def parse_bindings_map(
    value: object,
    address: Address[MapNode[Binding]],
    *,
    loadout: Loadout | None = None,
) -> Mapping[str, HarnessBinding] | LoadoutError:
    """Decode a HarnessBinding map (used in publications, plans, and journals)."""
    records = check_object(value, address)
    if isinstance(records, LoadoutError):
        return records

    result: dict[str, HarnessBinding] = {}
    for raw_name, raw_binding in records.items():
        item_addr = address[raw_name]
        name = check_name(raw_name, item_addr)
        if isinstance(name, LoadoutError):
            return name

        binding_rec = check_fields(raw_binding, item_addr, spec=_BINDING_SPEC)
        if isinstance(binding_rec, LoadoutError):
            return binding_rec

        path = check_absolute_path(binding_rec[Binding.path], item_addr[Binding.path])
        if isinstance(path, LoadoutError):
            return path

        view = parse_view(binding_rec[Binding.view], loadout, address=item_addr[Binding.view])
        if isinstance(view, LoadoutError):
            return view

        result[name] = HarnessBinding(path=path, view=view)

    return MappingProxyType(result)


def encode_bindings_map(bindings: Mapping[str, HarnessBinding]) -> dict[str, object]:
    """Encode a HarnessBinding map into canonical wire dicts."""
    encoded: dict[str, object] = {}
    for name, binding in bindings.items():
        rec = Record[Binding]()
        rec[Binding.path] = binding.path
        rec[Binding.view] = encode_view(binding.view)
        encoded[name] = rec.value
    return encoded


def parse_approvals_map(
    value: object, address: Address[MapNode[ValueNode]]
) -> Mapping[str, str] | LoadoutError:
    """Decode a Skill-name -> approval-ID map."""
    records = check_object(value, address)
    if isinstance(records, LoadoutError):
        return records

    result: dict[str, str] = {}
    for raw_name, raw_id in records.items():
        item_addr = address[raw_name]
        name = check_name(raw_name, item_addr)
        if isinstance(name, LoadoutError):
            return name

        approval_id = check_hex(raw_id, item_addr, width=_ID_WIDTH)
        if isinstance(approval_id, LoadoutError):
            return approval_id

        result[name] = approval_id

    return MappingProxyType(result)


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


def _check_optional_hex(value: object, address: Address[ValueNode]) -> str | None | LoadoutError:
    if value is None:
        return None
    return check_hex(value, address, width=_ID_WIDTH)


def _encode_publication(item: PublicationRecord) -> dict[str, object]:
    rec = Record[_PublicationItem]()
    rec[_PublicationItem.publication_id] = item.publication_id
    rec[_PublicationItem.generation_id] = item.generation_id
    rec[_PublicationItem.bindings] = encode_bindings_map(item.bindings)
    rec[_PublicationItem.approvals] = dict(item.approvals)
    rec[_PublicationItem.recorded_at] = item.recorded_at
    return rec.value


def new_publication_record(plan: Plan, *, now: datetime | None = None) -> PublicationRecord:
    """Construct the PublicationRecord for an executed Plan."""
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
