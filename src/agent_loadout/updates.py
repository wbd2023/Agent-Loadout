"""Pure first-observation state transitions for Git update soaking."""

from __future__ import annotations

from datetime import UTC, datetime

from .errors import ErrorCode, LoadoutError
from .model import Observation, ObservationState
from .records import (
    canonical_json_bytes,
    canonical_utc_timestamp,
    normalize_https_repository,
    observation_id,
    parse_utc_timestamp,
    require_array,
    require_git_revision,
    require_integer,
    require_nonnegative_integer,
    require_object,
    require_string,
    strict_json_loads,
)

_SCHEMA_VERSION = 1


def _invalid(path: str, expected: str) -> LoadoutError:
    return LoadoutError(ErrorCode.invalid_value, {"path": path, "expected": expected})


def _canonical_timestamp(value: object, *, path: str) -> datetime:
    timestamp = parse_utc_timestamp(value, path=path)
    if canonical_utc_timestamp(timestamp) != value:
        raise _invalid(path, "canonical UTC timestamp")
    return timestamp


def _normalize_repository(value: object, *, path: str) -> str:
    return normalize_https_repository(value, path=path)


def _require_repository(value: object, *, path: str) -> str:
    repository = require_string(value, path=path)
    normalized = _normalize_repository(repository, path=path)
    if repository != normalized:
        raise _invalid(path, "canonical credential-free HTTPS repository URL")
    return normalized


def _normalize_now(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise _invalid("now", "aware UTC-compatible datetime")
    return value.astimezone(UTC)


def _require_clock(state: ObservationState, now: datetime) -> datetime:
    normalized_now = _normalize_now(now)
    if normalized_now < state.clock_floor:
        raise LoadoutError(
            ErrorCode.invalid_value,
            {
                "path": "now",
                "expected": "time at or after observation clock_floor",
                "clock_floor": canonical_utc_timestamp(state.clock_floor),
            },
        )
    return normalized_now


def observation_to_json(observation: Observation) -> dict[str, object]:
    """Return an observation's canonical, ID-bearing JSON body."""
    return {
        "repository": _normalize_repository(observation.repository, path="repository"),
        "revision": require_git_revision(observation.revision, path="revision"),
        "first_observed_at": canonical_utc_timestamp(observation.first_observed_at),
    }


def observation_from_json(value: object, *, path: str = "$") -> Observation:
    """Parse one immutable repository-and-commit observation."""
    observation = require_object(
        value,
        required=frozenset({"repository", "revision", "first_observed_at"}),
        path=path,
    )
    return Observation(
        repository=_require_repository(observation["repository"], path=f"{path}.repository"),
        revision=require_git_revision(observation["revision"], path=f"{path}.revision"),
        first_observed_at=_canonical_timestamp(
            observation["first_observed_at"], path=f"{path}.first_observed_at"
        ),
    )


def _require_unique_observations(observations: tuple[Observation, ...]) -> None:
    identities: set[tuple[str, str]] = set()
    identifiers: set[str] = set()
    for observation in observations:
        body = observation_to_json(observation)
        identity = (
            require_string(body["repository"], path="repository"),
            require_git_revision(body["revision"], path="revision"),
        )
        identifier = observation_id(body)
        if identity in identities or identifier in identifiers:
            raise _invalid("observations", "unique repository-and-revision observations")
        identities.add(identity)
        identifiers.add(identifier)


def parse_observation_state(data: bytes | str) -> ObservationState:
    """Strictly parse the complete version-1 observation state document."""
    document = require_object(
        strict_json_loads(data),
        required=frozenset({"schema_version", "clock_floor", "observations"}),
    )
    schema_version = require_integer(document["schema_version"], path="$.schema_version")
    if schema_version != _SCHEMA_VERSION:
        raise LoadoutError(
            ErrorCode.unsupported_version, {"path": "$.schema_version", "version": schema_version}
        )
    clock_floor = _canonical_timestamp(document["clock_floor"], path="$.clock_floor")
    observations = tuple(
        observation_from_json(value, path=f"$.observations[{index}]")
        for index, value in enumerate(
            require_array(document["observations"], path="$.observations")
        )
    )
    _require_unique_observations(observations)
    if any(observation.first_observed_at > clock_floor for observation in observations):
        raise _invalid("$.clock_floor", "time at or after every first_observed_at")
    return ObservationState(
        schema_version=schema_version,
        clock_floor=clock_floor,
        observations=observations,
    )


def observation_state_to_json(state: ObservationState) -> dict[str, object]:
    """Return the canonical JSON value for complete observation state."""
    schema_version = require_integer(state.schema_version, path="schema_version")
    if schema_version != _SCHEMA_VERSION:
        raise LoadoutError(
            ErrorCode.unsupported_version, {"path": "schema_version", "version": schema_version}
        )
    _require_unique_observations(state.observations)
    if any(observation.first_observed_at > state.clock_floor for observation in state.observations):
        raise _invalid("clock_floor", "time at or after every first_observed_at")
    return {
        "schema_version": _SCHEMA_VERSION,
        "clock_floor": canonical_utc_timestamp(state.clock_floor),
        "observations": [observation_to_json(observation) for observation in state.observations],
    }


def serialize_observation_state(state: ObservationState) -> bytes:
    """Serialize observation state as canonical JSON with its required trailing newline."""
    return canonical_json_bytes(observation_state_to_json(state))


def observation_for(
    state: ObservationState, *, repository: str, revision: str
) -> Observation | None:
    """Return the immutable observation for exactly one normalized origin and commit."""
    normalized_repository = _normalize_repository(repository, path="repository")
    normalized_revision = require_git_revision(revision, path="revision")
    for observation in state.observations:
        if (
            observation.repository == normalized_repository
            and observation.revision == normalized_revision
        ):
            return observation
    return None


def observe(
    state: ObservationState,
    *,
    repository: str,
    revision: str,
    now: datetime,
) -> ObservationState:
    """Record one first-seen commit or retain its original time on a retry.

    The transition refuses a backward clock before either a new record or an idempotent retry.
    """
    normalized_now = _require_clock(state, now)
    normalized_repository = _normalize_repository(repository, path="repository")
    normalized_revision = require_git_revision(revision, path="revision")
    existing = observation_for(
        state, repository=normalized_repository, revision=normalized_revision
    )
    clock_floor = max(state.clock_floor, normalized_now)
    if existing is not None:
        if clock_floor == state.clock_floor:
            return state
        return ObservationState(state.schema_version, clock_floor, state.observations)
    observation = Observation(
        repository=normalized_repository,
        revision=normalized_revision,
        first_observed_at=normalized_now,
    )
    return ObservationState(
        schema_version=state.schema_version,
        clock_floor=clock_floor,
        observations=(*state.observations, observation),
    )


def soak_eligible(
    state: ObservationState,
    *,
    repository: str,
    revision: str,
    minimum_soak_seconds: int,
    now: datetime,
) -> bool:
    """Return whether current policy permits review of this commit.

    Observation identity excludes Provider, Skill name, Source path, and cache location.
    """
    normalized_now = _require_clock(state, now)
    minimum = require_nonnegative_integer(minimum_soak_seconds, path="minimum_soak_seconds")
    observation = observation_for(state, repository=repository, revision=revision)
    return (
        observation is not None
        and (normalized_now - observation.first_observed_at).total_seconds() >= minimum
    )
