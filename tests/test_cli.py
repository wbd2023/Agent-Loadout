"""
End-to-end tests for both interactive and saved-ID CLI workflows.
"""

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

    def _run(self, *argv: str, answer: str = "y") -> tuple[int, dict[str, object], str]:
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

    def test_json_review_requires_approval_and_displays_provenance_relocation(self) -> None:
        # --json must NEVER bypass human confirmation in interactive review.
        code, declined, err = self._run("review", "local", "--write-desired", answer="n")
        self.assertEqual(code, 0, declined)
        self.assertEqual(cast(dict[str, object], declined["result"])["kind"], "declined")
        self.assertIn("alpha", err)
        desired_after_decline = json.loads((self.cfg / "desired.json").read_bytes())
        self.assertEqual(desired_after_decline["library"], {})

        # Empty/EOF prompt also declines.
        code, declined_eof, _ = self._run("review", "local", "--write-desired", answer="")
        self.assertEqual(code, 0, declined_eof)
        self.assertEqual(cast(dict[str, object], declined_eof["result"])["kind"], "declined")

        # Approve, expose, and publish alpha from source/alpha.
        code, approved, _ = self._run("review", "local", "--write-desired", answer="y")
        self.assertEqual(code, 0, approved)
        desired = json.loads((self.cfg / "desired.json").read_bytes())
        desired["loadout"]["shared"] = ["alpha"]
        (self.cfg / "desired.json").write_bytes(json.dumps(desired).encode("utf-8"))
        code, applied, _ = self._run("apply", answer="y")
        self.assertEqual(code, 0, applied)

        # Relocate alpha to moved/alpha with identical bytes (provenance-only change).
        (self.source / "moved").mkdir()
        (self.source / "alpha").rename(self.source / "moved" / "alpha")

        out = io.StringIO()
        err_stream = io.StringIO()
        code = main(
            ["review", "local"],
            env=self.env,
            stdout=out,
            stderr=err_stream,
            prompt=lambda _: "n",
        )
        self.assertEqual(code, 0, err_stream.getvalue())
        self.assertIn("[relocated]", out.getvalue())
        self.assertIn(
            f"local:'{self.source}' / 'alpha' -> local:'{self.source}' / 'moved/alpha'",
            out.getvalue(),
        )

    def test_review_compares_installed_root_even_after_desired_changes(self) -> None:
        self.assertEqual(self._run("review", "local", "--write-desired")[0], 0)
        self.assertEqual(self._run("apply")[0], 0)
        moved = self.root / "moved"
        self.source.rename(moved)
        locations = self.cfg / "locations.json"
        config = json.loads(locations.read_bytes())
        config["directory_roots"]["local"] = str(moved)
        locations.write_text(json.dumps(config))

        code, prepared, _ = self._run("prepare", "local")
        self.assertEqual(code, 0, prepared)
        self.assertEqual(prepared["output_version"], 1)
        result = cast(dict[str, object], prepared["result"])
        item = cast(list[dict[str, object]], result["skills"])[0]
        self.assertEqual(item["status"], "relocated")
        self.assertEqual(item["changed_files"], [])
        self.assertEqual(item["previous_provenance"], f"local:'{self.source}' / 'alpha'")
        self.assertEqual(item["provenance"], f"local:'{moved}' / 'alpha'")
        desired = json.loads((self.cfg / "desired.json").read_bytes())
        self.assertEqual(item["tree_sha256"], desired["library"]["alpha"]["tree_sha256"])

        code, _, prompt = self._run("review", "local", "--write-desired")
        self.assertEqual(code, 0)
        self.assertIn("[relocated]", prompt)
        self.assertIn(f"local:'{self.source}' / 'alpha' -> local:'{moved}' / 'alpha'", prompt)
        self.assertIn("[relocated]", self._run("review", "local", answer="n")[2])
        self.assertEqual(self._run("apply")[0], 0)
        self.assertIn("[unchanged]", self._run("review", "local", answer="n")[2])

    def test_review_distinguishes_rebased_path_and_reports_executable_changes(self) -> None:
        nested = self.source / "skills"
        nested.mkdir()
        (self.source / "alpha").rename(nested / "alpha")
        script = nested / "alpha" / "run"
        script.write_text("before\n")
        script.chmod(0o644)
        self.assertEqual(self._run("review", "local", "--write-desired")[0], 0)
        self.assertEqual(self._run("apply")[0], 0)

        locations = self.cfg / "locations.json"
        config = json.loads(locations.read_bytes())
        config["directory_roots"]["local"] = str(nested)
        locations.write_text(json.dumps(config))
        script.chmod(0o755)
        for content in ("before\n", "after\n"):
            script.write_text(content)
            code, _, review = self._run("review", "local", answer="n")
            self.assertEqual(code, 0, review)
            self.assertIn(f"'{self.source}' / 'skills/alpha' -> local:'{nested}' / 'alpha'", review)
            self.assertIn("0444 -> 0555", review)
            if content == "after\n":
                self.assertIn("+after", review)

    def test_saved_review_inspects_exact_material_and_rejects_stale_or_missing_inputs(self) -> None:
        (self.source / "alpha" / "a\nb").write_text("example\n")
        _, prepared, _ = self._run("prepare", "local")
        prep_id = str(cast(dict[str, object], prepared["result"])["preparation_id"])
        state = self.root / "state" / "agent-loadout"
        desired = self.cfg / "desired.json"
        original = desired.read_bytes()
        (self.source / "alpha" / "SKILL.md").write_text("---\nname: alpha\n---\nLive edit\n")

        code, preview, _ = self._run("review", prep_id)
        self.assertEqual(code, 0, preview)
        skills = cast(dict[str, object], preview["result"])["skills"]
        diff = "".join(cast(list[dict[str, list[str]]], skills)[0]["diff"])
        self.assertIn("+Version 1", diff)
        self.assertNotIn("Live edit", diff)
        self.assertNotIn("a\nb", diff)
        self.assertFalse((state / "reviews.json").exists())

        locations = self.cfg / "locations.json"
        original_locations = locations.read_bytes()
        config = json.loads(original_locations)
        config["directory_roots"]["local"] = str(self.root / "elsewhere")
        locations.write_text(json.dumps(config))
        self.assertEqual(self._run("review", prep_id, "--propose")[0], 1)
        locations.write_bytes(original_locations)
        self.assertEqual(self._run("review", prep_id, "--propose")[0], 0)

        candidate = next((state / "preparations" / prep_id / "material").iterdir())
        args = ("review", prep_id, "--approve", "alpha", "--confirm", prep_id, "--write-desired")
        (candidate / "SKILL.md").write_text("---\nname: alpha\n---\nDifferent\n")
        self.assertEqual(self._run(*args)[0], 1)
        candidate.rename(candidate.with_name("missing"))
        self.assertEqual(self._run(*args)[0], 1)
        self.assertFalse((state / "reviews.json").exists())
        self.assertEqual(desired.read_bytes(), original)

    def test_review_excludes_archived_skills_and_refuses_former_name_collisions(self) -> None:
        self.assertEqual(self._run("review", "local", "--write-desired")[0], 0)
        desired = self.cfg / "desired.json"
        doc = json.loads(desired.read_bytes())
        doc["library"]["alpha"].update(
            state="archived", archive_reason="retired", former_names=["beta"]
        )
        desired.write_text(json.dumps(doc))
        code, approved, _ = self._run("review", "local", "--write-desired")
        self.assertEqual(code, 0, approved)
        self.assertNotIn("unexposed_skills", cast(dict[str, object], approved["result"]))

        (self.source / "beta").mkdir()
        (self.source / "beta" / "SKILL.md").write_text("---\nname: beta\n---\nNew\n")
        reviews = self.root / "state" / "agent-loadout" / "reviews.json"
        previous = reviews.read_bytes(), desired.read_bytes()
        for flag in ("--propose", "--write-desired"):
            code, refused, _ = self._run("review", "local", "--approve", "beta", flag)
            self.assertEqual(code, 1, refused)
            self.assertEqual(
                cast(dict[str, object], refused["error"])["path"], "library.alpha.former_names"
            )
        self.assertEqual((reviews.read_bytes(), desired.read_bytes()), previous)

    def test_shared_group_requires_explicit_exposure(self) -> None:
        path = self.cfg / "desired.json"
        doc = json.loads(path.read_bytes())
        doc["loadout"]["additions"]["shared"] = []
        path.write_text(json.dumps(doc))
        args = ("review", "local", "--write-desired", "--expose")
        self.assertEqual(self._run(*args, "shared")[0], 1)
        self.assertEqual(json.loads(path.read_bytes()), doc)

        self.assertEqual(self._run(*args, "additions/shared")[0], 0)
        group_only = json.loads(path.read_bytes())["loadout"]
        self.assertEqual(group_only["shared"], [])
        self.assertEqual(group_only["additions"]["shared"], ["alpha"])
        self.assertEqual(self._run(*args, "loadout.shared")[0], 0)
        global_view = json.loads(path.read_bytes())["loadout"]
        self.assertEqual(global_view["shared"], ["alpha"])
        self.assertEqual(global_view["additions"]["shared"], [])

    def test_saved_plan_rechecks_selected_policy_and_reports_exact_changes(self) -> None:
        review = self._run("review", "local", "--write-desired", "--expose", "shared")
        self.assertEqual(review[0], 0, review)
        code, planned, _ = self._run("plan")
        self.assertEqual(code, 0, planned)
        result = cast(dict[str, object], planned["result"])
        apply = ("apply", "--plan", str(result["plan_id"]), "--confirm", str(result["plan_id"]))
        self.assertEqual(
            cast(dict[str, object], result["exposure_changes"])["shared"],
            {"before": [], "after": ["alpha"]},
        )
        self.assertEqual(
            cast(dict[str, object], result["binding_changes"])["claude"],
            {
                "before": None,
                "after": {
                    "path": str(self.home / ".claude" / "skills"),
                    "view": "views/effective/claude",
                },
            },
        )
        for filename, key in (("desired.json", "loadout"), ("locations.json", "harness_bindings")):
            path = self.cfg / filename
            original = path.read_bytes()
            data = json.loads(original)
            if key == "loadout":
                data[key]["shared"] = []
            else:
                del data[key]["claude"]
            path.write_text(json.dumps(data))
            code, refused, _ = self._run(*apply)
            self.assertEqual(code, 1, refused)
            self.assertEqual(cast(dict[str, object], refused["error"])["code"], "stale-plan")
            self.assertFalse((self.home / ".agents" / "skills").is_symlink())
            path.write_text(json.dumps(json.loads(original), sort_keys=True))
        self.assertEqual(self._run(*apply)[0], 0)
        (self.home / ".agents" / "skills").unlink()
        _, status, _ = self._run("status")
        self.assertEqual(cast(dict[str, object], status["result"])["state"], "drifted")
        self.assertEqual(self._run("apply")[0], 1)

    def test_interactive_review_preserves_concurrent_desired_updates(self) -> None:
        # Prepare a second skill beta so we can simulate another Review writing desired.json
        # while the first Review is waiting at the confirmation prompt.
        (self.source / "beta").mkdir(parents=True)
        (self.source / "beta" / "SKILL.md").write_bytes(b"---\nname: beta\n---\nBeta skill\n")

        code, prep_beta, _ = self._run("prepare", "local", "--path", "beta")
        self.assertEqual(code, 0, prep_beta)
        beta_prep_id = str(cast(dict[str, object], prep_beta["result"])["preparation_id"])

        def concurrent_prompt(_message: str) -> str:
            # While review of alpha waits for confirmation, another review commits beta.
            c_code, c_res, _ = self._run(
                "review",
                beta_prep_id,
                "--approve",
                "beta",
                "--confirm",
                beta_prep_id,
                "--write-desired",
            )
            self.assertEqual(c_code, 0, c_res)
            return "y"

        out = io.StringIO()
        err = io.StringIO()
        code = main(
            ["--json", "review", "local", "--path", "alpha", "--write-desired"],
            env=self.env,
            stdout=out,
            stderr=err,
            prompt=concurrent_prompt,
        )
        self.assertEqual(code, 0, out.getvalue() + err.getvalue())

        final_desired = json.loads((self.cfg / "desired.json").read_bytes())
        self.assertIn("alpha", final_desired["library"])
        self.assertIn("beta", final_desired["library"])

    def test_interactive_review_handles_cross_matching_name_and_path_without_double_ambiguity(
        self,
    ) -> None:
        # Remove default alpha and create colliding name/path pair:
        #   nested/a -> name: alpha
        #   alpha    -> name: beta
        (self.source / "alpha" / "SKILL.md").unlink()
        (self.source / "alpha").rmdir()
        (self.source / "nested" / "a").mkdir(parents=True)
        (self.source / "nested" / "a" / "SKILL.md").write_bytes(b"---\nname: alpha\n---\nSkill A\n")
        (self.source / "alpha").mkdir(parents=True)
        (self.source / "alpha" / "SKILL.md").write_bytes(b"---\nname: beta\n---\nSkill B\n")

        # Selecting beta unambiguously works even though beta's path is "alpha".
        code, approved_beta, _ = self._run(
            "review", "local", "--approve", "beta", "--write-desired", answer="y"
        )
        self.assertEqual(code, 0, approved_beta)

        # Interactive review with no --approve selects all skills unambiguously.
        code, approved_all, _ = self._run("review", "local", "--write-desired", answer="y")
        self.assertEqual(code, 0, approved_all)
        final_desired = json.loads((self.cfg / "desired.json").read_bytes())
        self.assertEqual(sorted(final_desired["library"]), ["alpha", "beta"])

        # Mismatched state_root is refused even on read-only status.
        out = io.StringIO()
        err = io.StringIO()
        bad_env = {**self.env, "XDG_STATE_HOME": str(self.root / "rogue-state")}
        s_code = main(["--json", "status"], env=bad_env, stdout=out, stderr=err)
        self.assertEqual(s_code, 1)
        payload = cast(dict[str, object], json.loads(out.getvalue()))
        error_obj = cast(dict[str, object], payload["error"])
        self.assertEqual(error_obj["code"], "installation-conflict")

    def test_json_after_subcommand_and_review_expose_and_loadout_diff_ux(self) -> None:
        # 1. `--json` works after a subcommand (e.g. `status --json`).
        out = io.StringIO()
        err = io.StringIO()
        code = main(["status", "--json"], env=self.env, stdout=out, stderr=err)
        self.assertEqual(code, 0, err.getvalue())
        status_doc = cast(dict[str, object], json.loads(out.getvalue()))
        self.assertEqual(cast(dict[str, object], status_doc["result"])["state"], "uninitialised")

        # 2. `--expose` without `--write-desired` or `--propose` is refused cleanly.
        code, bad_expose, _ = self._run("review", "local", "--expose", "shared")
        self.assertEqual(code, 1)
        self.assertEqual(
            cast(dict[str, object], bad_expose["error"])["code"],
            "invalid-policy",
        )

        # 3. Approving with `--write-desired` without `--expose` prints an unexposed Note.
        out_approve = io.StringIO()
        err_approve = io.StringIO()
        code = main(
            ["review", "local", "--write-desired"],
            env=self.env,
            stdout=out_approve,
            stderr=err_approve,
            prompt=lambda _: "y",
        )
        self.assertEqual(code, 0, err_approve.getvalue())
        self.assertIn("Note: alpha not exposed in loadout yet", out_approve.getvalue())

        # Publish initial empty loadout so we can test `loadout_changed` on plan/apply.
        code, applied_empty, _ = self._run("apply", answer="y")
        self.assertEqual(code, 0, applied_empty)

        # 4. Re-review with `--expose shared --write-desired` writes human-ordered pretty JSON.
        code, exposed, _ = self._run(
            "review", "local", "--approve", "alpha", "--write-desired", "--expose", "shared"
        )
        self.assertEqual(code, 0, exposed)
        raw_desired = (self.cfg / "desired.json").read_bytes().decode("utf-8")
        self.assertTrue(raw_desired.endswith("\n"))
        self.assertGreater(raw_desired.count("\n"), 5)
        desired_after = json.loads(raw_desired)
        self.assertEqual(list(desired_after), ["schema_version", "sources", "loadout", "library"])
        self.assertEqual(desired_after["loadout"]["shared"], ["alpha"])
        self.assertEqual(
            list(desired_after["library"]["alpha"]),
            ["provider", "path", "state", "tree_sha256"],
        )

        # 5. `--propose` human output preserves the same human reading order.
        out_propose = io.StringIO()
        self.assertEqual(
            main(
                ["review", "local", "--propose"],
                env=self.env,
                stdout=out_propose,
                stderr=io.StringIO(),
            ),
            0,
        )
        proposed_obj = json.loads(out_propose.getvalue())
        self.assertEqual(list(proposed_obj), ["schema_version", "sources", "loadout", "library"])

        # 6. Plan reports `loadout_changed: True` and human summary prints `~ loadout exposure`.
        code, plan_json, _ = self._run("plan")
        self.assertEqual(code, 0, plan_json)
        self.assertTrue(cast(dict[str, object], plan_json["result"])["loadout_changed"])

        out_apply = io.StringIO()
        err_apply = io.StringIO()
        apply_code = main(
            ["apply"],
            env=self.env,
            stdout=out_apply,
            stderr=err_apply,
            prompt=lambda _: "n",
        )
        self.assertEqual(apply_code, 0, err_apply.getvalue())
        self.assertIn("~ loadout exposure updated", out_apply.getvalue())

        # 7. Check the Review hint and the stable JSON tree identity field.
        (self.source / "beta").mkdir(parents=True)
        (self.source / "beta" / "SKILL.md").write_bytes(b"---\nname: beta\n---\nBeta\n")
        out_prep = io.StringIO()
        self.assertEqual(
            main(["prepare", "local"], env=self.env, stdout=out_prep, stderr=io.StringIO()), 0
        )
        self.assertIn("Review with: agent-loadout review ", out_prep.getvalue())

        alpha_sha = desired_after["library"]["alpha"]["tree_sha256"]
        code, revoked, _ = self._run("revoke", alpha_sha, "--reason", "retired")
        self.assertEqual(code, 0, revoked)
        self.assertEqual(cast(dict[str, object], revoked["result"])["tree_sha256"], alpha_sha)

    def test_attach_detach_json_and_live_propagation(self) -> None:
        # 1. Configure addition group `golang`, approve alpha into it, and publish.
        desired_obj = json.loads((self.cfg / "desired.json").read_bytes())
        desired_obj["loadout"]["additions"]["golang"] = []
        (self.cfg / "desired.json").write_bytes(json.dumps(desired_obj).encode("utf-8"))

        code, approved, _ = self._run(
            "review",
            "local",
            "--approve",
            "alpha",
            "--write-desired",
            "--expose",
            "additions/golang",
        )
        self.assertEqual(code, 0, approved)
        code, applied, _ = self._run("apply", answer="y")
        self.assertEqual(code, 0, applied)

        # 2. Attach `golang` to a Git project via CLI `--json` and check envelope + discovery.
        project = self.root / "go-proj"
        project.mkdir()
        subprocess.run(["git", "-C", str(project), "init", "-q"], check=True)

        code, attached, _ = self._run("attach", "golang", str(project))
        self.assertEqual(code, 0, attached)
        self.assertEqual(attached["output_version"], 1)
        self.assertEqual(attached["command"], "attach")
        att_res = cast(dict[str, object], attached["result"])
        self.assertEqual(att_res["kind"], "attached")
        self.assertEqual(att_res["group"], "golang")
        self.assertTrue(att_res["changed"])
        self.assertTrue(att_res["git_exclude_updated"])
        self.assertEqual(sorted(os.listdir(project / ".agents" / "skills")), ["alpha"])

        # Global verify still passes cleanly without tracking project attachments.
        code, verified, _ = self._run("verify")
        self.assertEqual(code, 0, verified)

        # 3. Publishing a new skill `beta` into `golang` and rolling back propagate live.
        (self.source / "beta").mkdir(parents=True)
        (self.source / "beta" / "SKILL.md").write_bytes(b"---\nname: beta\n---\nBeta\n")
        code, approved_beta, _ = self._run(
            "review",
            "local",
            "--approve",
            "beta",
            "--write-desired",
            "--expose",
            "additions/golang",
        )
        self.assertEqual(code, 0, approved_beta)
        code, applied2, _ = self._run("apply", answer="y")
        self.assertEqual(code, 0, applied2)
        self.assertEqual(sorted(os.listdir(project / ".agents" / "skills")), ["alpha", "beta"])

        code, rolled, _ = self._run("rollback", answer="y")
        self.assertEqual(code, 0, rolled)
        self.assertEqual(sorted(os.listdir(project / ".agents" / "skills")), ["alpha"])

        # 4. Human-readable attach (already attached) and detach (`--json` + human).
        out_human = io.StringIO()
        code = main(
            ["attach", "golang", str(project)],
            env=self.env,
            stdout=out_human,
            stderr=io.StringIO(),
        )
        self.assertEqual(code, 0)
        self.assertIn("Already attached golang ->", out_human.getvalue())

        code, detached, _ = self._run("detach", str(project))
        self.assertEqual(code, 0, detached)
        self.assertEqual(detached["command"], "detach")
        det_res = cast(dict[str, object], detached["result"])
        self.assertEqual(det_res["kind"], "detached")
        self.assertEqual(det_res["group"], "golang")
        self.assertTrue(det_res["removed"])
        self.assertTrue(det_res["git_exclude_updated"])
        self.assertFalse((project / ".agents" / "skills").exists())
