from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent_loadout.paths import LoadoutPaths


class LoadoutPathsTests(unittest.TestCase):
    def test_defaults_follow_home(self) -> None:
        paths = LoadoutPaths.from_environment({"HOME": "/home/test"})

        self.assertEqual(paths.config, Path("/home/test/.config/agent-loadout"))
        self.assertEqual(paths.state, Path("/home/test/.local/state/agent-loadout"))
        self.assertEqual(paths.cache, Path("/home/test/.cache/agent-loadout"))
        self.assertEqual(paths.runtime, Path("/home/test/.agents/agent-loadout"))

    def test_absolute_xdg_paths_are_used(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = LoadoutPaths.from_environment(
                {
                    "HOME": "/home/test",
                    "XDG_CONFIG_HOME": str(root / "config"),
                    "XDG_STATE_HOME": str(root / "state"),
                    "XDG_CACHE_HOME": str(root / "cache"),
                }
            )

        self.assertEqual(paths.config_home, (root / "config").resolve())
        self.assertEqual(paths.state_home, (root / "state").resolve())
        self.assertEqual(paths.cache_home, (root / "cache").resolve())

    def test_relative_xdg_paths_fall_back_to_home_defaults(self) -> None:
        paths = LoadoutPaths.from_environment(
            {
                "HOME": "/home/test",
                "XDG_CONFIG_HOME": "relative/config",
                "XDG_STATE_HOME": "relative/state",
                "XDG_CACHE_HOME": "relative/cache",
            }
        )

        self.assertEqual(paths.config_home, Path("/home/test/.config"))
        self.assertEqual(paths.state_home, Path("/home/test/.local/state"))
        self.assertEqual(paths.cache_home, Path("/home/test/.cache"))

    def test_managed_paths_have_one_canonical_owner(self) -> None:
        paths = LoadoutPaths.from_environment({"HOME": "/home/test"})

        self.assertEqual(paths.desired, paths.config / "desired.json")
        self.assertEqual(paths.reviews, paths.state / "reviews.json")
        self.assertEqual(paths.observations, paths.state / "observations.json")
        self.assertEqual(paths.generations, paths.runtime / "generations")
        self.assertEqual(paths.publications, paths.runtime / "publications")
        self.assertEqual(paths.current, paths.runtime / "current")


if __name__ == "__main__":
    unittest.main()
