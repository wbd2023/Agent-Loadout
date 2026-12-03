"""End-to-end tests for both interactive and saved-ID CLI workflows."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast

from agent_loadout.cli import main


class CliWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        (self.home / ".agents").mkdir(parents=True)
        (self.home / ".claude").mkdir(parents=True)
        self.source = self.root / "source"
        (self.source / "alpha").mkdir(parents=True)
        (self.source / "alpha" / "SKILL.md").write_bytes(b"---\nname: alpha\n---\nVersion 1\n")

        self.cfg = self.root / "cfg" / "agent-loadout"
        self.cfg.mkdir(parents=True)
        self.env = {
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.root / "cfg"),
            "XDG_STATE_HOME": str(self.root / "state"),
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "XDG_DATA_HOME": str(self.root / "data"),
        }
        (self.cfg / "desired.json").write_bytes(
            json.dumps(
                {
                    "schema_version": 2,
                    "sources": {"local": {"kind": "directory"}},
                    "library": {},
                    "loadout": {"shared": [], "additions": {"claude": []}},
                }
            ).encode("utf-8")
        )
        (self.cfg / "locations.json").write_bytes(
            json.dumps(
                {
                    "schema_version": 2,
                    "directory_roots": {"local": str(self.source)},
                    "harness_bindings": {
                        "shared": {
                            "path": str(self.home / ".agents" / "skills"),
                            "view": {"kind": "shared"},
                        },
                        "claude": {
                            "path": str(self.home / ".claude" / "skills"),
                            "view": {"kind": "effective", "addition_set": "claude"},
                        },
                    },
                }
            ).encode("utf-8")
        )

    def _run(
        self, *argv: str, answer: str = "y"
    ) -> tuple[int, dict[str, object], str]:
        out = io.StringIO()
        err = io.StringIO()
        code = main(
            ["--json", *argv], env=self.env, stdout=out, stderr=err, prompt=lambda _: answer
        )
        payload = cast(dict[str, object], json.loads(out.getvalue()))
        return code, payload, err.getvalue()

    def test_saved_id_and_interactive_end_to_end_lifecycle(self) -> None:
        # 1. Saved-ID workflow: prepare -> review --approve --write-desired -> plan -> apply.
        code, prepared, _ = self._run("prepare", "local")
        self.assertEqual(code, 0, prepared)
        result = cast(dict[str, object], prepared["result"])
        prep_id = str(result["preparation_id"])

        code, approved, _ = self._run(
            "review",
            prep_id,
            "--approve",
            "alpha",
            "--confirm",
            prep_id,
            "--write-desired",
        )
        self.assertEqual(code, 0, approved)

        # Expose alpha in shared loadout.
        desired = json.loads((self.cfg / "desired.json").read_bytes())
        desired["loadout"]["shared"] = ["alpha"]
        (self.cfg / "desired.json").write_bytes(json.dumps(desired).encode("utf-8"))

        code, planned, _ = self._run("plan")
        self.assertEqual(code, 0, planned)
        plan_id = str(cast(dict[str, object], planned["result"])["plan_id"])

        code, applied, _ = self._run("apply", "--plan", plan_id, "--confirm", plan_id)
        self.assertEqual(code, 0, applied)
        self.assertIn(
            b"Version 1",
            (self.home / ".agents" / "skills" / "alpha" / "SKILL.md").read_bytes(),
        )

        # 2. Interactive workflow for an edit: review local --write-desired -> apply -> rollback.
        (self.source / "alpha" / "SKILL.md").write_bytes(b"---\nname: alpha\n---\nVersion 2\n")
        code, reviewed, _ = self._run("review", "local", "--write-desired", answer="y")
        self.assertEqual(code, 0, reviewed)

        code, applied2, _ = self._run("apply", answer="y")
        self.assertEqual(code, 0, applied2)
        self.assertIn(
            b"Version 2",
            (self.home / ".claude" / "skills" / "alpha" / "SKILL.md").read_bytes(),
        )

        code, verified, _ = self._run("verify")
        self.assertEqual(code, 0, verified)

        code, rolled, _ = self._run("rollback", answer="y")
        self.assertEqual(code, 0, rolled)
        self.assertIn(
            b"Version 1",
            (self.home / ".agents" / "skills" / "alpha" / "SKILL.md").read_bytes(),
        )

        code, status, _ = self._run("status")
        self.assertEqual(code, 0, status)
        self.assertEqual(cast(dict[str, object], status["result"])["state"], "active")

        code, pruned, _ = self._run("prune", "--keep", "1", "--confirm")
        self.assertEqual(code, 0, pruned)

    def test_subprocess_json_interactive_prompt_stays_off_stdout(self) -> None:
        code, prepared, _ = self._run("prepare", "local")
        self.assertEqual(code, 0, prepared)
        prep_id = str(cast(dict[str, object], prepared["result"])["preparation_id"])
        code, approved, _ = self._run(
            "review", prep_id, "--approve", "alpha", "--confirm", prep_id, "--write-desired"
        )
        self.assertEqual(code, 0, approved)
        desired = json.loads((self.cfg / "desired.json").read_bytes())
        desired["loadout"]["shared"] = ["alpha"]
        (self.cfg / "desired.json").write_bytes(json.dumps(desired).encode("utf-8"))

        sub_env = {
            **self.env,
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        }
        proc = subprocess.run(
            [sys.executable, "-m", "agent_loadout", "--json", "apply"],
            env=sub_env,
            input="y\n",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        parsed = json.loads(proc.stdout)
        self.assertEqual(parsed["result"]["kind"], "published")
        self.assertIn("Apply this Plan?", proc.stderr)

    def test_human_output_version_and_changed_unchanged_summary(self) -> None:
        # Prepare while uninstalled -> alpha is "new".
        out = io.StringIO()
        err = io.StringIO()
        code = main(["prepare", "local"], env=self.env, stdout=out, stderr=err)
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("1 new/changed, 0 unchanged", out.getvalue())
        self.assertIn("[new    ] alpha", out.getvalue())

        # Approve and publish alpha.
        code, prepared, _ = self._run("prepare", "local")
        prep_id = str(cast(dict[str, object], prepared["result"])["preparation_id"])
        self._run("review", prep_id, "--approve", "alpha", "--confirm", prep_id, "--write-desired")
        desired = json.loads((self.cfg / "desired.json").read_bytes())
        desired["loadout"]["shared"] = ["alpha"]
        (self.cfg / "desired.json").write_bytes(json.dumps(desired).encode("utf-8"))
        self._run("apply", answer="y")

        # Re-prepare with no edits -> 0 new/changed, 1 unchanged.
        out = io.StringIO()
        code = main(["prepare", "local"], env=self.env, stdout=out, stderr=io.StringIO())
        self.assertEqual(code, 0)
        self.assertIn("0 new/changed, 1 unchanged", out.getvalue())

        # Human status and verify output are clean prose, not raw JSON.
        out_status = io.StringIO()
        self.assertEqual(main(["status"], env=self.env, stdout=out_status, stderr=io.StringIO()), 0)
        self.assertIn("Status: active", out_status.getvalue())

        out_verify = io.StringIO()
        self.assertEqual(main(["verify"], env=self.env, stdout=out_verify, stderr=io.StringIO()), 0)
        self.assertIn("Verified generation", out_verify.getvalue())

        # --version exits 0 and prints prog + version.
        sub_env = {
            **self.env,
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        }
        ver_proc = subprocess.run(
            [sys.executable, "-m", "agent_loadout", "--version"],
            env=sub_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(ver_proc.returncode, 0)
        self.assertTrue(ver_proc.stdout.startswith("agent-loadout "))
