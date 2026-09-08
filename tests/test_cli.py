from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from agent_loadout import cli
from agent_loadout.paths import LoadoutPaths
from agent_loadout.planner import ActivationDelta, PlanChanges, PlanExpected, PublicationPlan


class PathsAndCliTests(unittest.TestCase):
    def test_relative_xdg_values_use_defaults_and_absolute_values_are_resolved(self) -> None:
        with patch.dict(
            os.environ,
            {"HOME": "/home/test", "XDG_CONFIG_HOME": "relative/config"},
            clear=True,
        ):
            self.assertEqual(
                LoadoutPaths.from_environment().config_home,
                Path("/home/test/.config"),
            )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.dict(
                os.environ,
                {"HOME": "/home/test", "XDG_CONFIG_HOME": str(root)},
                clear=True,
            ):
                self.assertEqual(LoadoutPaths.from_environment().config_home, root.resolve())

    def test_schemas_are_readable_package_resources(self) -> None:
        for kind in ("catalog", "evidence"):
            schema = json.loads(cli.schema_bytes(kind))
            self.assertEqual(
                schema["$schema"],
                "https://json-schema.org/draft/2020-12/schema",
            )

    def test_default_cli_prints_a_plan(self) -> None:
        plan = PublicationPlan(
            publication_id="test-publication",
            changes=PlanChanges(
                (),
                (),
                (),
                (),
                (),
                (),
                (),
                (),
                (),
                ActivationDelta((), ()),
                ActivationDelta((), ()),
                ActivationDelta((), ()),
            ),
            expected=PlanExpected(1, 0, 1, 1, 1),
            backup="/transaction",
            handoff="restart",
        )
        manager = MagicMock()
        manager.plan.return_value = plan
        output = io.StringIO()
        with patch.object(cli, "LoadoutManager", return_value=manager), patch("sys.stdout", output):
            result = cli.main([])

        self.assertEqual(result, 0)
        self.assertIn("Publication: test-publication", output.getvalue())
        self.assertIn("Rollback: /transaction", output.getvalue())


if __name__ == "__main__":
    unittest.main()
