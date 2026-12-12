"""
Append-only Publication history, detachment markers, and live current-target observation.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, cast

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
from ..core.model import HarnessBinding, Loadout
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
    record_id,
)
from ..core.schema import Binding
from ..storage.filesystem import (
    ObservedCurrent,
    read_bytes_no_follow,
    read_current_target,
    write_bytes_atomic,
)
from ..storage.locks import LockGuard

_PUBS_VERSION: Final = 1
_PUB_DOMAIN = b"agent-loadout-publication-v1"
_ID_WIDTH = 64

_ARRAY_REQUIRED = "expected array"
_PUBS_IO_ERROR = "cannot access publications.json: {cause}"
_UNEXPECTED_CURRENT_TARGET = "unexpected current symlink target: {target!a}"
_CURRENT_DRIFT = "live current symlink does not match the latest Publication"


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
_PUBS_ROOT: Final[Address[_PublicationsDoc]] = Address(context="publications")
_BINDING_SPEC: Final[RecordSpec[Binding]] = RecordSpec(required=(Binding.path, Binding.view))


@dataclass(frozen=True, slots=True)
class PublicationRecord:
    """
    One committed Publication entry in append-only publications.json.
    """

    publication_id: str
    generation_id: str
    bindings: Mapping[str, HarnessBinding]
    approvals: Mapping[str, str]
    recorded_at: str


@dataclass(frozen=True, slots=True)
class PublicationHistory:
    """
    Append-only Publication log plus optional revoked-recovery detachment marker.
    """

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
    """
    Derive a unique canonical Publication ID.
    """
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
    """
    Decode and validate publications.json including any detached_after marker.
    """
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

    detached_after = check_optional_hex(
        record.get(_PublicationsDoc.detached_after),
        _PUBS_ROOT[_PublicationsDoc.detached_after],
    )
    if isinstance(detached_after, LoadoutError):
        return detached_after

    return PublicationHistory(records=tuple(items), detached_after=detached_after)


def encode_publications(
    records: tuple[PublicationRecord, ...], *, detached_after: str | None = None
) -> bytes:
    """
    Encode publications.json in canonical form.
    """
    doc = Record[_PublicationsDoc]()
    doc[_PublicationsDoc.schema_version] = _PUBS_VERSION
    doc[_PublicationsDoc.publications] = [_encode_publication(item) for item in records]
    if detached_after is not None:
        doc[_PublicationsDoc.detached_after] = detached_after
    return encode_canonical_json(doc.value)


def load_publication_history(paths: ResolvedPaths) -> PublicationHistory | LoadoutError:
    """
    Read publications.json; returns an empty history before the first Publication.
    """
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


def append_publication(
    guard: LockGuard, record: PublicationRecord
) -> tuple[PublicationRecord, ...] | LoadoutError:
    """
    Append a committed PublicationRecord to publications.json idempotently.
    """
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
    """
    Record explicit detachment after abandoning recovery of a revoked predecessor.
    """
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


def observed_current(paths: ResolvedPaths) -> ObservedCurrent | None | LoadoutError:
    """
    Read the Publication and Generation targeted by current, or None when absent.
    """
    try:
        return read_current_target(paths.current_path, paths.publications_dir)
    except ValueError as exc:
        bad_path, bad_target = exc.args
        return LoadoutError(
            ErrorCode.UNMANAGED_STATE,
            str(bad_path),
            _UNEXPECTED_CURRENT_TARGET.format(target=bad_target),
        )
    except OSError as exc:
        return LoadoutError(ErrorCode.UNMANAGED_STATE, str(paths.current_path), str(exc))


def publication_baseline(
    paths: ResolvedPaths, *, history: PublicationHistory | None = None
) -> tuple[PublicationRecord | None, str | None, Mapping[str, HarnessBinding]] | LoadoutError:
    """
    Resolve the history anchor, installed Generation and owned links as one consistent snapshot.
    """
    loaded = load_publication_history(paths) if history is None else history
    if isinstance(loaded, LoadoutError):
        return loaded

    observed = observed_current(paths)
    if isinstance(observed, LoadoutError):
        return observed

    latest = loaded.latest
    if latest is None or loaded.is_detached:
        if observed is not None:
            return LoadoutError(ErrorCode.UNMANAGED_STATE, str(paths.current_path), _CURRENT_DRIFT)
        return latest, None, MappingProxyType({})

    if (
        observed is None
        or observed.generation_id != latest.generation_id
        or observed.publication_id not in (None, latest.publication_id)
    ):
        return LoadoutError(ErrorCode.UNMANAGED_STATE, str(paths.current_path), _CURRENT_DRIFT)

    return latest, observed.generation_id, latest.bindings


def parse_bindings_map(
    value: object,
    address: Address[MapNode[Binding]],
    *,
    loadout: Loadout | None = None,
) -> Mapping[str, HarnessBinding] | LoadoutError:
    """
    Decode a HarnessBinding map (used in publications, plans, and journals).
    """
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
    """
    Encode a HarnessBinding map into canonical wire dicts.
    """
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
    """
    Decode a Skill-name -> approval-ID map.
    """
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


def check_optional_hex(value: object, address: Address[ValueNode]) -> str | None | LoadoutError:
    """
    Check an optional 64-hex identifier field.
    """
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
