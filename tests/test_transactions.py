from __future__ import annotations

import unittest

from agent_loadout.runtime import LiveSnapshot
from agent_loadout.transactions import possible_partial_states


class TransactionTests(unittest.TestCase):
    def test_possible_partial_states_cover_each_publication_prefix(self) -> None:
        before = LiveSnapshot("b0", "s0", "a0", "c0", "j0", None, "o0", ("omp",))
        target = LiveSnapshot("b1", "s1", "a1", "c1", "j1", "e1", "o0", ("omp",))

        states = possible_partial_states(before, target)

        self.assertEqual(len(states), 7)
        self.assertIn(before, states)
        self.assertIn(target, states)
        self.assertIn(
            LiveSnapshot("b1", "s1", "a0", "c0", "j0", None, "o0", ("omp",)),
            states,
        )
        self.assertNotIn(
            LiveSnapshot("b0", "s1", "a0", "c0", "j0", None, "o0", ("omp",)),
            states,
        )


if __name__ == "__main__":
    unittest.main()
