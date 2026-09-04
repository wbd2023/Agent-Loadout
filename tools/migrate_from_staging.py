#!/usr/bin/env python3
"""Copy the verified v3 installation into Agent Loadout's permanent paths."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import stat
import subprocess
import sys
import uuid
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPOSITORY / "src"))

from agent_loadout import catalog  # noqa: E402

PUBLICATION = "e82685096b1caa3a5bbac05b70d6b04ab5c539a29f2c07c30f00ec623229412f"
TRANSACTION = f"{PUBLICATION}-3c3c177d0b2a419886aed201079076e1"
HOME = Path.home().resolve()
STAGING = HOME / "personal" / "wbd2023" / "Agent-Policy-Staging"
OLD_CATALOG = STAGING / "shared-skill-catalog"
OLD_SOURCES = HOME / ".agents" / "skill-sources"
OLD_PUBLICATIONS = HOME / ".agents" / "skill-backups" / "catalog-publications"
OLD_LOCK = HOME / ".agents" / ".skill-catalog.lock"
OLD_RESEARCH = HOME / ".agents" / "research" / "cross-harness-instruction-loading.md"
OLD_TOOL = OLD_CATALOG / "tools" / "skill_catalog.py"


def fail(message: str) -> None:
    raise RuntimeError(message)


def run(arguments: list[str], *, cwd: Path | None = None) -> str:
    completed = subprocess.run(
        arguments,
        cwd=cwd,
        check=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if completed.returncode:
        detail = completed.stderr.strip() or completed.stdout.strip()
        fail(f"command failed ({' '.join(arguments)}): {detail}")
    return completed.stdout.strip()


def lock(path: Path) -> int:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        fail(f"another lifecycle operation owns {path}")
    return fd


def unlock(fd: int) -> None:
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)


def verify_old() -> None:
    output = run(
        [sys.executable, str(OLD_TOOL), "verify", "--format", "json"],
        cwd=OLD_CATALOG,
    )
    try:
        observed = json.loads(output)["publicationId"]
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        fail(f"old verifier returned malformed output: {exc}")
    if observed != PUBLICATION:
        fail(f"old live publication is {observed}, expected {PUBLICATION}")


def compare_tree(source: Path, destination: Path, description: str) -> None:
    if catalog.tree_hash(source) != catalog.tree_hash(destination):
        fail(f"copied {description} differs from its source")


def stage_directory(parent: Path, name: str) -> Path:
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = parent / f".{name}.stage-{uuid.uuid4().hex}"
    catalog.absent(path, f"staged {name}")
    path.mkdir(mode=0o700)
    catalog.fsync_directory(parent)
    return path


def no_changes(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    for change in value.values():
        if isinstance(change, dict):
            if change.get("add") or change.get("remove"):
                return False
        elif change:
            return False
    return True


def preflight(paths: catalog.Paths) -> None:
    required_files = (
        OLD_CATALOG / "skill-catalog.json",
        OLD_CATALOG / "skill-evidence.json",
        OLD_RESEARCH,
        OLD_TOOL,
        REPOSITORY / "docs" / "agents-layout.md",
    )
    for path in required_files:
        if not path.is_file():
            fail(f"required migration source is unavailable: {path}")
    required_directories = (
        OLD_CATALOG / "owned-skills",
        OLD_PUBLICATIONS / TRANSACTION,
        *(OLD_SOURCES / name for name in (
            "matt-pocock",
            "cc-skills-golang",
            "cursor-plugins",
            "dmmulroy-anti-slop",
        )),
    )
    for path in required_directories:
        if not path.is_dir():
            fail(f"required migration source is unavailable: {path}")
    targets = (
        paths.config,
        paths.cache,
        paths.state,
        paths.agents / "skill-sources" / "william",
        paths.agents / "README.md",
        paths.agents / "principles" / "research",
    )
    for path in targets:
        catalog.absent(path, f"migration target {path}")
    if not shutil.which("uv"):
        fail("uv is not installed on PATH")
    executable_directory = Path(run(["uv", "tool", "dir", "--bin"]))
    if os.path.lexists(executable_directory / "agent-loadout"):
        fail("agent-loadout is already installed")


def migrate(paths: catalog.Paths) -> dict[str, str]:
    old_lock = lock(OLD_LOCK)
    migration_lock_path = paths.state_home / ".agent-loadout-migration.lock"
    migration_lock = lock(migration_lock_path)
    new_lock: int | None = None
    stages: list[Path] = []
    published: list[Path] = []
    uv_attempted = False
    retired_tool: Path | None = None
    try:
        preflight(paths)
        verify_old()

        config_stage = stage_directory(paths.config_home, "agent-loadout-config")
        stages.append(config_stage)
        for name in ("skill-catalog.json", "skill-evidence.json"):
            source = OLD_CATALOG / name
            catalog.write_bytes(
                config_stage / name,
                source.read_bytes(),
                stat.S_IMODE(os.lstat(source).st_mode),
            )
        if (config_stage / "skill-catalog.json").read_bytes() != (
            OLD_CATALOG / "skill-catalog.json"
        ).read_bytes():
            fail("copied catalog bytes differ")
        if (config_stage / "skill-evidence.json").read_bytes() != (
            OLD_CATALOG / "skill-evidence.json"
        ).read_bytes():
            fail("copied evidence bytes differ")

        cache_stage = stage_directory(paths.cache_home, "agent-loadout-cache")
        stages.append(cache_stage)
        sources_stage = cache_stage / "sources"
        sources_stage.mkdir(mode=0o700)
        for name in (
            "matt-pocock",
            "cc-skills-golang",
            "cursor-plugins",
            "dmmulroy-anti-slop",
        ):
            catalog.copy_tree(OLD_SOURCES / name, sources_stage / name)
            compare_tree(OLD_SOURCES / name, sources_stage / name, name)

        state_stage = stage_directory(paths.state_home, "agent-loadout-state")
        stages.append(state_stage)
        (state_stage / "publications").mkdir(mode=0o700)
        catalog.copy_tree(
            OLD_PUBLICATIONS / TRANSACTION,
            state_stage / "publications" / TRANSACTION,
        )
        compare_tree(
            OLD_PUBLICATIONS / TRANSACTION,
            state_stage / "publications" / TRANSACTION,
            "rollback transaction",
        )
        lock_file = state_stage / "catalog.lock"
        lock_file.touch(mode=0o600)
        catalog.fsync_directory(state_stage)

        owned_parent = paths.agents / "skill-sources"
        owned_stage = stage_directory(owned_parent, "william")
        stages.append(owned_stage)
        catalog.copy_tree(
            OLD_CATALOG / "owned-skills",
            owned_stage / "skills",
        )
        compare_tree(
            OLD_CATALOG / "owned-skills",
            owned_stage / "skills",
            "William sources",
        )

        readme_stage = paths.agents / f".README.stage-{uuid.uuid4().hex}"
        stages.append(readme_stage)
        catalog.write_bytes(
            readme_stage,
            (REPOSITORY / "docs" / "agents-layout.md").read_bytes(),
            0o644,
        )

        research_parent = paths.agents / "principles"
        research_stage = research_parent / f".research.stage-{uuid.uuid4().hex}"
        stages.append(research_stage)
        research_stage.mkdir(mode=0o755)
        catalog.write_bytes(
            research_stage / OLD_RESEARCH.name,
            OLD_RESEARCH.read_bytes(),
            stat.S_IMODE(os.lstat(OLD_RESEARCH).st_mode),
        )
        catalog.fsync_directory(research_stage)
        catalog.fsync_directory(research_parent)

        publications = (
            (config_stage, paths.config),
            (cache_stage, paths.cache),
            (state_stage, paths.state),
            (owned_stage, paths.agents / "skill-sources" / "william"),
            (readme_stage, paths.agents / "README.md"),
            (research_stage, paths.agents / "principles" / "research"),
        )
        for stage, destination in publications:
            catalog.renameat2(stage, destination, 1)
            stages.remove(stage)
            published.append(destination)

        new_lock = lock(paths.lock)
        uv_attempted = True
        run(["uv", "tool", "install", "--editable", "."], cwd=REPOSITORY)
        executable_directory = Path(run(["uv", "tool", "dir", "--bin"]))
        executable = executable_directory / "agent-loadout"
        if not executable.is_file() and not executable.is_symlink():
            fail(f"uv did not expose agent-loadout at {executable}")
        verified = run([str(executable), "verify", "--format", "json"])
        if json.loads(verified).get("publicationId") != PUBLICATION:
            fail("installed agent-loadout verified the wrong publication")
        plan = run([str(executable), "plan", "--format", "json"])
        changes = json.loads(plan).get("changes")
        if not no_changes(changes):
            fail("installed agent-loadout plan is not a no-op")
        result = {
            "executable": str(executable),
            "publication": PUBLICATION,
            "config": str(paths.config),
            "state": str(paths.state),
            "cache": str(paths.cache),
        }
        retired_tool = OLD_TOOL.parent / (
            f".skill_catalog.py.retired-{uuid.uuid4().hex}"
        )
        catalog.renameat2(OLD_TOOL, retired_tool, 1)
        result["retiredPublisher"] = str(retired_tool)
        return result
    except Exception as exc:
        if retired_tool is not None and os.path.lexists(retired_tool):
            try:
                catalog.renameat2(retired_tool, OLD_TOOL, 1)
                retired_tool = None
            except Exception as restore_error:
                raise RuntimeError(
                    "old publisher retirement could not be reversed; "
                    "new installation and copied targets were retained"
                ) from restore_error
        if uv_attempted:
            subprocess.run(
                ["uv", "tool", "uninstall", "agent-loadout"],
                cwd=REPOSITORY,
                check=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        for destination in reversed(published):
            catalog.remove_owned(destination)
            catalog.fsync_directory(destination.parent)
        for stage in reversed(stages):
            catalog.remove_owned(stage)
        raise RuntimeError(
            f"migration failed and copied targets were removed: {exc}"
        ) from exc
    finally:
        if new_lock is not None:
            unlock(new_lock)
        unlock(migration_lock)
        unlock(old_lock)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm", required=True)
    args = parser.parse_args(argv)
    if args.confirm != PUBLICATION:
        print("error: exact publication identity required", file=sys.stderr)
        return 2
    try:
        print(json.dumps(migrate(catalog.DEFAULT), indent=2, sort_keys=True))
        return 0
    except (OSError, RuntimeError, catalog.CatalogError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
