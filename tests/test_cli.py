from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_loadout import cli
from tests.test_application import _write_foundation


class FoundationCliTests(unittest.TestCase):
    def test_validate_reports_foundation_status_as_json(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = _write_foundation(root)
            environment = {
                "HOME": str(paths.home),
                "XDG_CONFIG_HOME": str(paths.config_home),
                "XDG_STATE_HOME": str(paths.state_home),
                "XDG_CACHE_HOME": str(paths.cache_home),
            }
            stdout = io.StringIO()
            with patch.dict("os.environ", environment, clear=True), patch("sys.stdout", stdout):
                result = cli.main(["validate", "--format", "json"])

        self.assertEqual(result, 0)
        report = json.loads(stdout.getvalue())
        self.assertEqual(report["library"], 1)
        self.assertEqual(report["approvals"], 1)

    def test_no_subcommand_defaults_to_text_validation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = _write_foundation(Path(directory))
            environment = {
                "HOME": str(paths.home),
                "XDG_CONFIG_HOME": str(paths.config_home),
                "XDG_STATE_HOME": str(paths.state_home),
                "XDG_CACHE_HOME": str(paths.cache_home),
            }
            stdout = io.StringIO()
            with patch.dict("os.environ", environment, clear=True), patch("sys.stdout", stdout):
                result = cli.main([])

        self.assertEqual(result, 0)
        self.assertIn("valid desired state", stdout.getvalue())

    def test_packaged_schemas_are_readable(self) -> None:
        for kind in ("desired", "reviews", "observations"):
            with self.subTest(kind=kind):
                schema = json.loads(cli.schema_bytes(kind))
                self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")


if __name__ == "__main__":
    unittest.main()
