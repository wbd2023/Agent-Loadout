import unittest
from datetime import UTC, datetime, timedelta

from agent_loadout.errors import LoadoutError
from agent_loadout.model import Observation, ObservationState
from agent_loadout.updates import (
    observation_for,
    observe,
    serialize_observation_state,
    soak_eligible,
)

REPOSITORY = "https://github.com/example/skills.git"
OTHER_REPOSITORY = "https://github.com/other/skills.git"
REVISION = "a" * 40
START = datetime(2026, 9, 16, 12, tzinfo=UTC)


class ObservationStateTests(unittest.TestCase):
    def test_retry_and_cache_reobservation_are_idempotent_and_preserve_first_seen_time(self):
        empty = ObservationState(1, START, ())
        observed = observe(empty, repository=REPOSITORY, revision=REVISION, now=START)
        self.assertEqual(
            observed, observe(observed, repository=REPOSITORY, revision=REVISION, now=START)
        )

        later = START + timedelta(hours=1)
        retried = observe(observed, repository=REPOSITORY, revision=REVISION, now=later)
        self.assertEqual(
            START,
            observation_for(retried, repository=REPOSITORY, revision=REVISION).first_observed_at,
        )
        self.assertEqual(later, retried.clock_floor)

    def test_repository_origin_is_part_of_identity(self):
        state = observe(
            ObservationState(1, START, ()), repository=REPOSITORY, revision=REVISION, now=START
        )
        state = observe(state, repository=OTHER_REPOSITORY, revision=REVISION, now=START)
        self.assertEqual(2, len(state.observations))

    def test_equivalent_repository_spellings_cannot_duplicate_one_identity(self):
        later = START + timedelta(seconds=1)
        state = ObservationState(
            1,
            later,
            (
                Observation(REPOSITORY, REVISION, START),
                Observation("HTTPS://GITHUB.COM:443/example/skills.git/", REVISION, later),
            ),
        )

        with self.assertRaises(LoadoutError):
            serialize_observation_state(state)

    def test_soak_uses_current_policy_and_includes_the_boundary(self):
        state = observe(
            ObservationState(1, START, ()), repository=REPOSITORY, revision=REVISION, now=START
        )
        boundary = START + timedelta(seconds=60)
        self.assertFalse(
            soak_eligible(
                state,
                repository=REPOSITORY,
                revision=REVISION,
                minimum_soak_seconds=60,
                now=boundary - timedelta(microseconds=1),
            )
        )
        self.assertTrue(
            soak_eligible(
                state,
                repository=REPOSITORY,
                revision=REVISION,
                minimum_soak_seconds=60,
                now=boundary,
            )
        )
        self.assertFalse(
            soak_eligible(
                state,
                repository=REPOSITORY,
                revision=REVISION,
                minimum_soak_seconds=61,
                now=boundary,
            )
        )

    def test_backward_clock_is_refused_for_observation_and_soak_checks(self):
        state = ObservationState(1, START, ())
        earlier = START - timedelta(seconds=1)
        with self.assertRaises(LoadoutError):
            observe(state, repository=REPOSITORY, revision=REVISION, now=earlier)
        with self.assertRaises(LoadoutError):
            soak_eligible(
                state, repository=REPOSITORY, revision=REVISION, minimum_soak_seconds=0, now=earlier
            )


if __name__ == "__main__":
    unittest.main()
