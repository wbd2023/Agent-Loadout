"""
Local Git commit observation ledger, monotonic clock_floor, and minimum soak enforcement.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Final, cast

from ..core.errors import ErrorCode, LoadoutError
from ..core.fields import Address, Field, Record, RecordNode, RecordSpec, SequenceNode, ValueNode
from ..core.records import (
    check_fields,
    check_hex,
    check_schema_version,
    check_string,
    check_utc,
    decode_json,
    encode_canonical_json,
    format_utc,
    parse_utc,
)
from ..storage.filesystem import read_bytes_no_follow, write_bytes_atomic
from ..storage.locks import LockGuard

_OBSERVATIONS_VERSION: Final = 1
_OBSERVATIONS_MODE = 0o600
_GIT_REVISION_WIDTH = 40

_ARRAY_REQUIRED = "expected array"
_DUPLICATE_OBSERVATION = "duplicate observation for repository and revision"
_OBSERVATIONS_IO_ERROR = "cannot access observations.json: {cause}"
_CLOCK_ROLLBACK = (
    "system clock ({now}) is earlier than recorded clock_floor ({floor}); "
    "refusing Git observation or soak approval"
)
_OBSERVATION_MISSING = "Git revision {revision} has not been observed locally yet"
_SOAK_REMAINING = (
    "Git revision {revision} requires {remaining} more soak time "
    "(first observed {first_observed_at})"
)


class _ObservationItem(RecordNode):
    repository: Final[Field[_ObservationItem, ValueNode]] = Field("repository")
    revision: Final[Field[_ObservationItem, ValueNode]] = Field("revision")
    first_observed_at: Final[Field[_ObservationItem, ValueNode]] = Field("first_observed_at")


class _ObservationsDocument(RecordNode):
    schema_version: Final[Field[_ObservationsDocument, ValueNode]] = Field("schema_version")
    clock_floor: Final[Field[_ObservationsDocument, ValueNode]] = Field("clock_floor")
    observations: Final[Field[_ObservationsDocument, SequenceNode[_ObservationItem]]] = Field(
        "observations"
    )


_ITEM_SPEC: Final[RecordSpec[_ObservationItem]] = RecordSpec(
    required=(
        _ObservationItem.repository,
        _ObservationItem.revision,
        _ObservationItem.first_observed_at,
    ),
)
_DOC_SPEC: Final[RecordSpec[_ObservationsDocument]] = RecordSpec(
    required=(
        _ObservationsDocument.schema_version,
        _ObservationsDocument.clock_floor,
        _ObservationsDocument.observations,
    ),
)
_OBS_ROOT: Final[Address[_ObservationsDocument]] = Address(context="observations")


@dataclass(frozen=True, slots=True)
class RevisionObservation:
    """
    Immutable first-observed timestamp for one (repository, revision) pair.
    """

    repository: str
    revision: str
    first_observed_at: str


@dataclass(frozen=True, slots=True)
class ObservationLedger:
    """
    Validated append-only local Git observation history and monotonic clock floor.
    """

    clock_floor: str | None
    observations: Mapping[tuple[str, str], RevisionObservation]

    def get(self, repository: str, revision: str) -> RevisionObservation | None:
        return self.observations.get((repository, revision))


EMPTY_LEDGER = ObservationLedger(clock_floor=None, observations=MappingProxyType({}))


def parse_observations(data: bytes | str) -> ObservationLedger | LoadoutError:
    """
    Decode and validate observations.json.
    """
    decoded = decode_json(data)
    if isinstance(decoded, LoadoutError):
        return decoded

    record = check_fields(decoded, _OBS_ROOT, spec=_DOC_SPEC)
    if isinstance(record, LoadoutError):
        return record

    version = check_schema_version(
        record[_ObservationsDocument.schema_version],
        _OBS_ROOT[_ObservationsDocument.schema_version],
        expected=_OBSERVATIONS_VERSION,
    )
    if isinstance(version, LoadoutError):
        return version

    raw_floor = record[_ObservationsDocument.clock_floor]
    clock_floor: str | None
    if raw_floor is None:
        clock_floor = None
    else:
        checked_floor = check_utc(raw_floor, _OBS_ROOT[_ObservationsDocument.clock_floor])
        if isinstance(checked_floor, LoadoutError):
            return checked_floor
        clock_floor = checked_floor

    items = _parse_items(
        record[_ObservationsDocument.observations],
        _OBS_ROOT[_ObservationsDocument.observations],
    )
    if isinstance(items, LoadoutError):
        return items

    return ObservationLedger(clock_floor=clock_floor, observations=MappingProxyType(items))


def encode_observations(ledger: ObservationLedger) -> bytes:
    """
    Encode ObservationLedger in canonical JSON form.
    """
    doc = Record[_ObservationsDocument]()
    doc[_ObservationsDocument.schema_version] = _OBSERVATIONS_VERSION
    doc[_ObservationsDocument.clock_floor] = ledger.clock_floor
    doc[_ObservationsDocument.observations] = [
        _encode_item(ledger.observations[key]) for key in sorted(ledger.observations)
    ]
    return encode_canonical_json(doc.value)


def load_observations(path: Path) -> ObservationLedger | LoadoutError:
    """
    Read and parse observations.json, returning EMPTY_LEDGER when absent.
    """
    try:
        raw = read_bytes_no_follow(path)
    except FileNotFoundError:
        return EMPTY_LEDGER
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(path), _OBSERVATIONS_IO_ERROR.format(cause=exc)
        )

    return parse_observations(raw)


def record_observation(
    guard: LockGuard,
    repository: str,
    revision: str,
    *,
    now: datetime | None = None,
) -> tuple[ObservationLedger, RevisionObservation] | LoadoutError:
    """
    Record first_observed_at for (repository, revision) under lock and advance clock_floor.

    Preserves the original first_observed_at when the revision was already seen, and fails closed if
    the current time is earlier than the recorded clock_floor.
    """
    path = guard.paths.observations_path
    ledger = load_observations(path)
    if isinstance(ledger, LoadoutError):
        return ledger

    instant = (datetime.now(UTC) if now is None else now).astimezone(UTC)
    clock_error = _check_clock_floor(ledger, instant, str(path))
    if clock_error is not None:
        return clock_error

    now_str = format_utc(instant)
    key = (repository, revision)
    observations = ledger.observations
    observation = observations.get(key)
    if observation is None:
        observation = RevisionObservation(
            repository=repository, revision=revision, first_observed_at=now_str
        )
        observations = MappingProxyType({**observations, key: observation})
    elif now_str == ledger.clock_floor:
        return ledger, observation

    next_ledger = ObservationLedger(clock_floor=now_str, observations=observations)
    write_error = _write_observations(path, next_ledger)
    if write_error is not None:
        return write_error

    return next_ledger, observation


def remaining_soak(
    ledger: ObservationLedger,
    repository: str,
    revision: str,
    minimum_soak: timedelta,
    *,
    now: datetime | None = None,
) -> timedelta | LoadoutError:
    """
    Compute remaining soak duration for (repository, revision).

    Returns timedelta(0) when soak is satisfied, a positive timedelta while still soaking, or a
    LoadoutError on clock rollback or missing observation.
    """
    instant = (datetime.now(UTC) if now is None else now).astimezone(UTC)
    clock_error = _check_clock_floor(ledger, instant, "observations")
    if clock_error is not None:
        return clock_error

    observation = ledger.get(repository, revision)
    if observation is None:
        return LoadoutError(
            ErrorCode.SOAK_NOT_MET,
            f"observations.{revision}",
            _OBSERVATION_MISSING.format(revision=revision),
        )

    observed_at = parse_utc(observation.first_observed_at)
    elapsed = instant - observed_at
    if elapsed < timedelta(0):
        return LoadoutError(
            ErrorCode.SOAK_NOT_MET,
            "observations.clock_floor",
            _CLOCK_ROLLBACK.format(now=format_utc(instant), floor=observation.first_observed_at),
        )

    remaining = minimum_soak - elapsed
    return remaining if remaining > timedelta(0) else timedelta(0)


def check_soak(
    ledger: ObservationLedger,
    repository: str,
    revision: str,
    minimum_soak: timedelta,
    *,
    now: datetime | None = None,
) -> RevisionObservation | LoadoutError:
    """
    Require that (repository, revision) was observed locally and satisfied minimum_soak.
    """
    remaining = remaining_soak(ledger, repository, revision, minimum_soak, now=now)
    if isinstance(remaining, LoadoutError):
        return remaining

    observation = ledger.get(repository, revision)
    assert observation is not None
    if remaining > timedelta(0):
        return LoadoutError(
            ErrorCode.SOAK_NOT_MET,
            f"observations.{revision}",
            _SOAK_REMAINING.format(
                revision=revision[:12],
                remaining=_format_duration(remaining),
                first_observed_at=observation.first_observed_at,
            ),
        )

    return observation


def record_soak_check(
    guard: LockGuard,
    repository: str,
    revision: str,
    minimum_soak: timedelta,
    *,
    now: datetime | None = None,
) -> LoadoutError | None:
    """
    Check soak under lock and persist the clock floor before recording Git approval.
    """
    path = guard.paths.observations_path
    ledger = load_observations(path)
    if isinstance(ledger, LoadoutError):
        return ledger

    instant = datetime.now(UTC) if now is None else now
    checked = check_soak(ledger, repository, revision, minimum_soak, now=instant)
    if isinstance(checked, LoadoutError):
        return checked

    clock_floor = format_utc(instant)
    if clock_floor == ledger.clock_floor:
        return None
    return _write_observations(path, ObservationLedger(clock_floor, ledger.observations))


def _write_observations(path: Path, ledger: ObservationLedger) -> LoadoutError | None:
    try:
        write_bytes_atomic(path, encode_observations(ledger), mode=_OBSERVATIONS_MODE)
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(path), _OBSERVATIONS_IO_ERROR.format(cause=exc)
        )

    return None


def _check_clock_floor(
    ledger: ObservationLedger, instant: datetime, path: str
) -> LoadoutError | None:
    if ledger.clock_floor is None:
        return None
    floor = parse_utc(ledger.clock_floor)
    if instant < floor:
        return LoadoutError(
            ErrorCode.SOAK_NOT_MET,
            path,
            _CLOCK_ROLLBACK.format(now=format_utc(instant), floor=ledger.clock_floor),
        )
    return None


def _parse_items(
    value: object, address: Address[SequenceNode[_ObservationItem]]
) -> dict[tuple[str, str], RevisionObservation] | LoadoutError:
    if not isinstance(value, list):
        return LoadoutError.at(ErrorCode.INVALID_RECORD, address, _ARRAY_REQUIRED)

    items: dict[tuple[str, str], RevisionObservation] = {}
    for index, raw in enumerate(cast(list[object], value)):
        item_addr = address[index]
        record = check_fields(raw, item_addr, spec=_ITEM_SPEC)
        if isinstance(record, LoadoutError):
            return record

        repo = check_string(
            record[_ObservationItem.repository],
            item_addr[_ObservationItem.repository],
            nonempty=True,
        )
        if isinstance(repo, LoadoutError):
            return repo

        revision = check_hex(
            record[_ObservationItem.revision],
            item_addr[_ObservationItem.revision],
            width=_GIT_REVISION_WIDTH,
        )
        if isinstance(revision, LoadoutError):
            return revision

        first_observed = check_utc(
            record[_ObservationItem.first_observed_at],
            item_addr[_ObservationItem.first_observed_at],
        )
        if isinstance(first_observed, LoadoutError):
            return first_observed

        key = (repo, revision)
        if key in items:
            return LoadoutError.at(ErrorCode.INVALID_RECORD, item_addr, _DUPLICATE_OBSERVATION)
        items[key] = RevisionObservation(
            repository=repo, revision=revision, first_observed_at=first_observed
        )

    return items


def _encode_item(item: RevisionObservation) -> dict[str, object]:
    record = Record[_ObservationItem]()
    record[_ObservationItem.repository] = item.repository
    record[_ObservationItem.revision] = item.revision
    record[_ObservationItem.first_observed_at] = item.first_observed_at
    return record.value


def _format_duration(duration: timedelta) -> str:
    total = int(duration.total_seconds())
    if duration.microseconds > 0:
        total += 1
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if seconds or not parts:
        parts.append(f"{seconds}s")
    return " ".join(parts)
