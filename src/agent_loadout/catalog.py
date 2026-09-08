#!/usr/bin/env python3
"""Validate, publish, verify, and roll back agent skill loadouts."""
from __future__ import annotations

import argparse
import ctypes
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid
from importlib.resources import files
from dataclasses import dataclass
from pathlib import Path
from typing import Any

NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
REVISION = re.compile(r"^[0-9a-f]{40}$")
OMP_KEY = "skills.customDirectories"
LAYOUT_VERSION = 2


class CatalogError(Exception):
    pass


@dataclass(frozen=True)
class Paths:
    home: Path
    config_home: Path
    state_home: Path
    cache_home: Path

    @property
    def agents(self) -> Path:
        return self.home / ".agents"

    @property
    def config(self) -> Path:
        return self.config_home / "agent-loadout"

    @property
    def state(self) -> Path:
        return self.state_home / "agent-loadout"

    @property
    def cache(self) -> Path:
        return self.cache_home / "agent-loadout"

    @property
    def catalog(self) -> Path:
        return self.config / "skill-catalog.json"

    @property
    def evidence(self) -> Path:
        return self.config / "skill-evidence.json"

    @property
    def owned(self) -> Path:
        return self.agents / "skill-sources" / "william" / "skills"

    @property
    def bundles(self) -> Path:
        return self.agents / "skill-bundles"

    @property
    def shared(self) -> Path:
        return self.agents / "skills"

    @property
    def adapters(self) -> Path:
        return self.agents / "skill-adapters"

    @property
    def sources(self) -> Path:
        return self.cache / "sources"

    @property
    def live_catalog(self) -> Path:
        return self.agents / "skill-catalog.json"

    @property
    def live_evidence(self) -> Path:
        return self.agents / "skill-evidence.json"

    @property
    def claude(self) -> Path:
        return self.home / ".claude" / "skills"

    @property
    def omp_config(self) -> Path:
        return self.home / ".omp" / "agent" / "config.yml"

    @property
    def backups(self) -> Path:
        return self.state / "publications"

    @property
    def lock(self) -> Path:
        return self.state / "catalog.lock"


def xdg_path(variable: str, default: Path) -> Path:
    value = os.environ.get(variable)
    if not value:
        return default
    candidate = Path(value)
    return candidate.resolve() if candidate.is_absolute() else default


HOME = Path(os.environ.get("HOME", str(Path.home()))).expanduser().resolve()
DEFAULT = Paths(
    HOME,
    xdg_path("XDG_CONFIG_HOME", HOME / ".config"),
    xdg_path("XDG_STATE_HOME", HOME / ".local" / "state"),
    xdg_path("XDG_CACHE_HOME", HOME / ".cache"),
)


def fail(message: str) -> None:
    raise CatalogError(message)


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def publication_id(
    catalog: dict[str, Any],
    evidence: dict[str, Any],
    *,
    layout_version: int = LAYOUT_VERSION,
) -> str:
    if type(layout_version) is not int or layout_version not in (1, LAYOUT_VERSION):
        fail(f"unsupported publication layout: {layout_version}")
    payload: dict[str, Any] = {"catalog": catalog, "evidence": evidence}
    if layout_version != 1:
        payload["layoutVersion"] = layout_version
    return digest(payload)


def schema_bytes(kind: str) -> bytes:
    resource = files("agent_loadout").joinpath(
        "schemas",
        f"skill-{kind}.schema.json",
    )
    return resource.read_bytes()


def lstat(path: Path, description: str) -> os.stat_result:
    try:
        return os.lstat(path)
    except OSError as exc:
        fail(f"{description} is unavailable: {exc}")


def real_directory(path: Path, description: str) -> None:
    if not stat.S_ISDIR(lstat(path, description).st_mode):
        fail(f"{description} must be a real directory")


def absent(path: Path, description: str) -> None:
    if os.path.lexists(path):
        fail(f"{description} must be absent: {path}")


def fsync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            fail("short write while recording catalog state")
        view = view[written:]


def write_bytes(path: Path, data: bytes, mode: int = 0o600) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        write_all(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    fsync_directory(path.parent)


def replace_bytes(path: Path, data: bytes, mode: int = 0o600) -> None:
    temporary = path.parent / f".{path.name}.stage-{uuid.uuid4().hex}"
    write_bytes(temporary, data, mode)
    os.replace(temporary, path)
    fsync_directory(path.parent)


def read_bytes(path: Path, description: str) -> bytes:
    state = lstat(path, description)
    if not stat.S_ISREG(state.st_mode):
        fail(f"{description} must be a regular file")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        chunks: list[bytes] = []
        while chunk := os.read(fd, 1024 * 1024):
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def load_json(path: Path, description: str) -> tuple[bytes, dict[str, Any]]:
    raw = read_bytes(path, description)
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        fail(f"{description} is malformed: {exc}")
    if type(value) is not dict:
        fail(f"{description} must be an object")
    return raw, value


def tree_hash(root: Path) -> str:
    real_directory(root, str(root))
    hasher = hashlib.sha256()

    def visit(path: Path, relative: str) -> None:
        mode = os.lstat(path).st_mode
        permissions = stat.S_IMODE(mode).to_bytes(4, "big")
        if stat.S_ISDIR(mode):
            hasher.update(b"D\0" + relative.encode() + b"\0" + permissions)
            with os.scandir(path) as entries:
                for entry in sorted(entries, key=lambda item: item.name):
                    child = f"{relative}/{entry.name}" if relative else entry.name
                    visit(Path(entry.path), child)
        elif stat.S_ISREG(mode):
            hasher.update(b"F\0" + relative.encode() + b"\0" + permissions + b"\0")
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    hasher.update(chunk)
        elif stat.S_ISLNK(mode):
            hasher.update(
                b"L\0"
                + relative.encode()
                + b"\0"
                + permissions
                + b"\0"
                + os.readlink(path).encode()
            )
        else:
            fail(f"unsupported entry in skill tree: {path}")

    visit(root, "")
    return hasher.hexdigest()


def frontmatter_name_bytes(data: bytes, description: str) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        fail(f"{description} is not UTF-8: {exc}")
    lines = text[:65536].splitlines()
    if not lines or lines[0] != "---":
        fail(f"{description} lacks frontmatter")
    try:
        stop = lines.index("---", 1)
    except ValueError:
        fail(f"{description} frontmatter is unterminated")
    found = [
        line[5:].strip()
        for line in lines[1:stop]
        if line.startswith("name:")
    ]
    if len(found) != 1 or not NAME.fullmatch(found[0]):
        fail(f"{description} has no single clean name")
    return found[0]


def frontmatter_name(root: Path) -> str:
    path = root / "SKILL.md"
    return frontmatter_name_bytes(read_bytes(path, str(path)), str(path))


def copy_regular(source: Path, destination: Path, mode: int) -> None:
    fd_in = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
    fd_out = -1
    try:
        fd_out = os.open(
            destination,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            stat.S_IMODE(mode),
        )
        while chunk := os.read(fd_in, 1024 * 1024):
            write_all(fd_out, chunk)
        os.fchmod(fd_out, stat.S_IMODE(mode))
        os.fsync(fd_out)
    finally:
        if fd_out >= 0:
            os.close(fd_out)
        os.close(fd_in)


def copy_tree(source: Path, destination: Path) -> None:
    real_directory(source, "copy source")
    absent(destination, "copy destination")
    source_mode = stat.S_IMODE(os.lstat(source).st_mode)
    destination.mkdir(mode=source_mode)
    with os.scandir(source) as entries:
        for entry in sorted(entries, key=lambda item: item.name):
            src = Path(entry.path)
            dst = destination / entry.name
            mode = os.lstat(src).st_mode
            if stat.S_ISDIR(mode):
                copy_tree(src, dst)
            elif stat.S_ISLNK(mode):
                os.symlink(os.readlink(src), dst)
            elif stat.S_ISREG(mode):
                copy_regular(src, dst, mode)
            else:
                fail(f"unsupported source entry: {src}")
    os.chmod(destination, source_mode)
    fsync_directory(destination)
    fsync_directory(destination.parent)


def copy_effective_tree(source: Path, destination: Path) -> None:
    copy_tree(Path(os.path.realpath(source)), destination)


def copy_entry(source: Path, destination: Path) -> None:
    mode = lstat(source, "copy source").st_mode
    if stat.S_ISLNK(mode):
        absent(destination, "copy destination")
        os.symlink(os.readlink(source), destination)
        fsync_directory(destination.parent)
    elif stat.S_ISDIR(mode):
        copy_tree(source, destination)
    elif stat.S_ISREG(mode):
        write_bytes(destination, read_bytes(source, str(source)), stat.S_IMODE(mode))
    else:
        fail(f"unsupported copy entry: {source}")


def entry_hash(path: Path) -> str:
    mode = lstat(path, "publication entry").st_mode
    if stat.S_ISLNK(mode):
        return digest({
            "kind": "symlink",
            "mode": stat.S_IMODE(mode),
            "target": os.readlink(path),
        })
    return tree_hash(path)


def claude_discovery_root(paths: Paths) -> Path:
    mode = lstat(paths.claude, "Claude skills root").st_mode
    if stat.S_ISDIR(mode):
        return paths.claude
    expected = os.path.relpath(paths.adapters / "claude", paths.claude.parent)
    if not stat.S_ISLNK(mode) or os.readlink(paths.claude) != expected:
        fail(f"Claude skills root must link exactly to {expected}")
    real_directory(paths.adapters, "adapter root")
    root = paths.adapters / "claude"
    real_directory(root, "Claude adapter")
    return root


def adapter_outputs(
    catalog: dict[str, Any],
    *,
    layout_version: int = LAYOUT_VERSION,
) -> dict[str, set[str]]:
    additions = {
        harness: set(members)
        for harness, members in catalog["activation"]["adapters"].items()
    }
    if layout_version == LAYOUT_VERSION:
        additions["claude"] |= set(catalog["activation"]["shared"])
    return additions


def remove_owned(path: Path) -> None:
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return
    if stat.S_ISDIR(mode):
        shutil.rmtree(path)
    else:
        os.unlink(path)


def relative_link(link: Path, target: Path) -> None:
    value = os.path.relpath(target, link.parent)
    if os.path.isabs(value):
        fail("internal error: absolute runtime link")
    os.symlink(value, link)


def renameat2(first: Path, second: Path, flags: int) -> None:
    if os.lstat(first).st_dev != os.stat(second.parent).st_dev:
        fail(f"refusing cross-filesystem rename: {first} and {second}")
    try:
        operation = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError:
        fail("renameat2 is required for safe publication")
    operation.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    operation.restype = ctypes.c_int
    result = operation(-100, os.fsencode(first), -100, os.fsencode(second), flags)
    if result:
        error = ctypes.get_errno()
        fail(f"cannot atomically publish {second}: {os.strerror(error)}")
    fsync_directory(first.parent)
    if second.parent != first.parent:
        fsync_directory(second.parent)


def preserve_displaced(source: Path, destination: Path) -> None:
    absent(destination, "displaced publication")
    if os.lstat(source).st_dev == os.stat(destination.parent).st_dev:
        renameat2(source, destination, 1)
        return
    copy_entry(source, destination)
    remove_owned(source)
    fsync_directory(source.parent)


def atomic_publish(staged: Path, live: Path, displaced: Path) -> None:
    absent(displaced, "displaced publication")
    if os.path.lexists(live):
        renameat2(staged, live, 2)
        preserve_displaced(staged, displaced)
    else:
        renameat2(staged, live, 1)


def restore_publication(backup: Path, live: Path, displaced: Path) -> None:
    staged = live.parent / f".{live.name}.rollback-{uuid.uuid4().hex}"
    copy_entry(backup, staged)
    atomic_publish(staged, live, displaced)


def acquire_lock(paths: Paths) -> int:
    paths.state.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = paths.lock
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        fail(f"another catalog lifecycle operation owns {lock}")
    token = f"pid={os.getpid()} started={int(time.time())}\n".encode()
    os.ftruncate(fd, 0)
    write_all(fd, token)
    os.fsync(fd)
    fsync_directory(paths.state)
    return fd


def release_lock(fd: int) -> None:
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)


def obj(value: Any, where: str, required: set[str], optional: set[str] | None = None) -> dict:
    if type(value) is not dict:
        fail(f"{where} must be an object")
    allowed = required | (optional or set())
    if set(value) != required | (set(value) & (optional or set())) or set(value) - allowed:
        fail(f"{where} keys are invalid")
    if not required <= set(value):
        fail(f"{where} lacks required keys")
    return value


def name(value: Any, where: str) -> str:
    if type(value) is not str or not NAME.fullmatch(value):
        fail(f"{where} is not a clean name")
    return value


def names(value: Any, where: str) -> list[str]:
    if type(value) is not list or any(type(item) is not str for item in value):
        fail(f"{where} must be a string array")
    if len(value) != len(set(value)) or any(not NAME.fullmatch(item) for item in value):
        fail(f"{where} contains duplicate or invalid names")
    return value


def validate_values(
    catalog: dict[str, Any],
    evidence: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    obj(catalog, "catalog", {"schemaVersion", "skills", "activation"})
    if catalog["schemaVersion"] != 3 or type(catalog["schemaVersion"]) is not int:
        fail("catalog schemaVersion must be 3")
    skills = catalog["skills"]
    if type(skills) is not dict or not skills:
        fail("catalog.skills must be a nonempty object")
    for skill_name, skill in skills.items():
        name(skill_name, "skill name")
        obj(skill, f"skill {skill_name}", {"provider", "treeSha256", "state"})
        name(skill["provider"], f"skill {skill_name} provider")
        if type(skill["treeSha256"]) is not str or not SHA256.fullmatch(skill["treeSha256"]):
            fail(f"skill {skill_name} treeSha256 is invalid")
        if skill["state"] not in ("active", "archived"):
            fail(f"skill {skill_name} state is invalid")
    activation = obj(catalog["activation"], "activation", {"shared", "adapters"})
    shared = set(names(activation["shared"], "activation.shared"))
    adapters = activation["adapters"]
    if type(adapters) is not dict or set(adapters) != {"omp", "claude"}:
        fail("activation.adapters must contain exactly omp and claude")
    adapter_sets: dict[str, set[str]] = {}
    for harness, members in adapters.items():
        name(harness, "adapter name")
        adapter_sets[harness] = set(names(members, f"adapter {harness}"))
        if shared & adapter_sets[harness]:
            fail(f"shared and {harness} adapter membership overlap")
    membership = shared | set().union(*adapter_sets.values())
    unknown = membership - set(skills)
    if unknown:
        fail(f"activation references unknown skills: {sorted(unknown)}")
    for skill_name, skill in skills.items():
        active = skill_name in membership
        if (skill["state"] == "active") != active:
            fail(f"skill {skill_name} state and activation disagree")
    obj(evidence, "evidence", {"schemaVersion", "providers", "skills", "candidates"})
    if evidence["schemaVersion"] != 1 or type(evidence["schemaVersion"]) is not int:
        fail("evidence schemaVersion must be 1")
    providers = evidence["providers"]
    if type(providers) is not dict or not providers:
        fail("evidence.providers must be a nonempty object")
    for provider_name, provider in providers.items():
        name(provider_name, "provider name")
        if type(provider) is not dict or provider.get("kind") not in ("owned", "git"):
            fail(f"provider {provider_name} is malformed")
        if provider["kind"] == "owned":
            obj(provider, f"provider {provider_name}", {"kind"})
        else:
            obj(
                provider,
                f"provider {provider_name}",
                {"kind", "repository", "revision", "checkout"},
            )
            if type(provider["repository"]) is not str or not provider["repository"]:
                fail(f"provider {provider_name} repository is invalid")
            if (
                type(provider["revision"]) is not str
                or not REVISION.fullmatch(provider["revision"])
            ):
                fail(f"provider {provider_name} revision is invalid")
            name(provider["checkout"], f"provider {provider_name} checkout")
    skill_evidence = evidence["skills"]
    if type(skill_evidence) is not dict or set(skill_evidence) != set(skills):
        fail("evidence.skills must match catalog.skills exactly")
    former: set[str] = set()
    for skill_name, record in skill_evidence.items():
        optional = {"sourcePath", "formerNames", "archiveReason"}
        obj(
            record,
            f"evidence for {skill_name}",
            {"reviewStatus", "reviewedTreeSha256"},
            optional,
        )
        if record["reviewStatus"] not in (
            "owned-reviewed",
            "upstream-exact",
            "archived-incompatible",
        ):
            fail(f"evidence for {skill_name} has invalid reviewStatus")
        if record["reviewedTreeSha256"] != skills[skill_name]["treeSha256"]:
            fail(f"review evidence digest differs for {skill_name}")
        provider = providers.get(skills[skill_name]["provider"])
        if provider is None:
            fail(f"skill {skill_name} references unknown provider")
        if provider["kind"] == "git":
            source_path = record.get("sourcePath")
            if (
                type(source_path) is not str
                or not source_path
                or Path(source_path).is_absolute()
            ):
                fail(f"upstream skill {skill_name} lacks a relative sourcePath")
            if ".." in Path(source_path).parts:
                fail(f"upstream skill {skill_name} sourcePath escapes checkout")
            if record["reviewStatus"] != "upstream-exact":
                fail(f"upstream skill {skill_name} lacks exact review evidence")
        previous = names(
            record.get("formerNames", []),
            f"former names for {skill_name}",
        )
        if any(item in skills or item in former for item in previous):
            fail(f"former name collision for {skill_name}")
        former.update(previous)
        if (
            skills[skill_name]["state"] == "archived"
            and not record.get("archiveReason")
        ):
            fail(f"archived skill {skill_name} lacks an archive reason")
    candidates = evidence["candidates"]
    if type(candidates) is not dict:
        fail("evidence.candidates must be an object")
    for candidate_name, records in candidates.items():
        name(candidate_name, "candidate collision name")
        if (
            candidate_name not in skills
            or type(records) is not list
            or len(records) < 2
        ):
            fail(f"candidate collision {candidate_name} is malformed")
        for record in records:
            obj(
                record,
                f"candidate {candidate_name}",
                {"provider", "treeSha256"},
            )
            if (
                record["provider"] not in providers
                or type(record["treeSha256"]) is not str
                or not SHA256.fullmatch(record["treeSha256"])
            ):
                fail(f"candidate {candidate_name} is invalid")
    return catalog, evidence


def reject_tree_symlinks(root: Path, description: str) -> None:
    real_directory(root, description)
    for current, directories, files in os.walk(root, followlinks=False):
        for entry in [*directories, *files]:
            path = Path(current) / entry
            if stat.S_ISLNK(os.lstat(path).st_mode):
                fail(f"{description} contains a symlink: {path}")


def owned_source(
    paths: Paths,
    catalog: dict[str, Any],
    skill_name: str,
) -> Path:
    candidate = paths.owned / skill_name
    reject_tree_symlinks(candidate, f"owned source {skill_name}")
    if frontmatter_name(candidate) != skill_name:
        fail(f"owned source frontmatter mismatch for {skill_name}")
    if tree_hash(candidate) != catalog["skills"][skill_name]["treeSha256"]:
        fail(f"owned source digest mismatch for {skill_name}")
    return candidate


def git_bytes(arguments: list[str], cwd: Path) -> bytes:
    try:
        completed = subprocess.run(
            ["git", "--no-replace-objects", *arguments],
            cwd=cwd,
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as exc:
        fail(f"cannot inspect source repository {cwd}: {exc}")
    if completed.returncode:
        detail = completed.stderr.decode(errors="replace").strip()
        fail(f"cannot inspect source repository {cwd}: {detail}")
    return completed.stdout


def git_tree_entries(
    root: Path,
    revision: str,
    source_path: str,
) -> dict[str, tuple[str, int, bytes | None]]:
    source_path = source_path.rstrip("/")
    if git_bytes(
        ["cat-file", "-t", f"{revision}:{source_path}"],
        root,
    ) != b"tree\n":
        fail(f"Git source root is not a tree: {source_path}")
    raw_entries = git_bytes(
        ["ls-tree", "-rz", "--full-tree", revision, "--", source_path],
        root,
    )
    entries: dict[str, tuple[str, int, bytes | None]] = {
        "": ("directory", 0o755, None)
    }
    prefix = source_path + "/"
    for raw_record in raw_entries.split(b"\0"):
        if not raw_record:
            continue
        try:
            metadata, raw_path = raw_record.split(b"\t", 1)
            raw_mode, raw_type, raw_object = metadata.split(b" ", 2)
            full_path = raw_path.decode("utf-8")
        except (UnicodeDecodeError, ValueError) as exc:
            fail(f"Git tree record is malformed for {source_path}: {exc}")
        if not full_path.startswith(prefix):
            fail(f"Git tree path escapes source root: {full_path}")
        relative = full_path[len(prefix) :]
        if (
            not relative
            or Path(relative).is_absolute()
            or ".." in Path(relative).parts
        ):
            fail(f"Git tree path is invalid: {full_path}")
        if raw_type != b"blob" or raw_mode not in (b"100644", b"100755"):
            fail(f"Git skill contains a link or unsupported entry: {full_path}")
        if relative in entries:
            fail(f"Git tree contains duplicate path: {full_path}")
        mode = 0o755 if raw_mode == b"100755" else 0o644
        entries[relative] = (
            "file",
            mode,
            git_bytes(
                ["cat-file", "blob", raw_object.decode("ascii")],
                root,
            ),
        )
    if len(entries) == 1:
        fail(f"Git source path is empty: {source_path}")
    for relative in list(entries):
        parent = Path(relative).parent
        while str(parent) not in ("", "."):
            key = parent.as_posix()
            existing = entries.get(key)
            if existing is not None and existing[0] != "directory":
                fail(f"Git tree parent is not a directory: {key}")
            entries.setdefault(key, ("directory", 0o755, None))
            parent = parent.parent
    return entries


def entries_hash(entries: dict[str, tuple[str, int, bytes | None]]) -> str:
    children: dict[str, list[str]] = {}
    for relative in entries:
        if not relative:
            continue
        parent = Path(relative).parent.as_posix()
        if parent == ".":
            parent = ""
        children.setdefault(parent, []).append(relative)
    hasher = hashlib.sha256()

    def visit(relative: str) -> None:
        kind, mode, data = entries[relative]
        permissions = mode.to_bytes(4, "big")
        if kind == "directory":
            hasher.update(b"D\0" + relative.encode() + b"\0" + permissions)
            for child in sorted(
                children.get(relative, []),
                key=lambda item: Path(item).name,
            ):
                visit(child)
        else:
            assert data is not None
            hasher.update(
                b"F\0"
                + relative.encode()
                + b"\0"
                + permissions
                + b"\0"
                + data
            )

    visit("")
    return hasher.hexdigest()


def write_entries(
    entries: dict[str, tuple[str, int, bytes | None]],
    destination: Path,
) -> None:
    absent(destination, "staged Git skill")
    destination.mkdir(mode=entries[""][1])
    directories = sorted(
        (
            relative
            for relative, (kind, _, _) in entries.items()
            if relative and kind == "directory"
        ),
        key=lambda item: (len(Path(item).parts), item),
    )
    for relative in directories:
        (destination / relative).mkdir(mode=entries[relative][1])
    for relative, (kind, mode, data) in sorted(entries.items()):
        if kind != "file":
            continue
        assert data is not None
        write_bytes(destination / relative, data, mode)
    for relative in reversed(directories):
        directory = destination / relative
        os.chmod(directory, entries[relative][1])
        fsync_directory(directory)
    os.chmod(destination, entries[""][1])
    fsync_directory(destination)
    fsync_directory(destination.parent)

def desired_documents(
    paths: Paths = DEFAULT,
) -> tuple[bytes, bytes, dict[str, Any], dict[str, Any]]:
    catalog_raw, catalog = load_json(paths.catalog, "desired catalog")
    evidence_raw, evidence = load_json(paths.evidence, "catalog evidence")
    validate_values(catalog, evidence)
    return catalog_raw, evidence_raw, catalog, evidence


def validate_documents(
    paths: Paths = DEFAULT,
) -> tuple[dict[str, Any], dict[str, Any]]:
    _, _, catalog, evidence = desired_documents(paths)
    return catalog, evidence



def git_output(arguments: list[str], cwd: Path) -> str:
    try:
        completed = subprocess.run(
            ["git", "--no-replace-objects", *arguments],
            cwd=cwd,
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError as exc:
        fail(f"cannot inspect source repository {cwd}: {exc}")
    if completed.returncode:
        detail = completed.stderr.strip() or completed.stdout.strip()
        fail(f"cannot inspect source repository {cwd}: {detail}")
    return completed.stdout.strip()




def validate_sources(
    paths: Paths,
    catalog: dict[str, Any],
    evidence: dict[str, Any],
) -> None:
    for provider_name, provider in evidence["providers"].items():
        if provider["kind"] != "git":
            continue
        root = paths.sources / provider["checkout"]
        real_directory(root, f"source checkout {provider_name}")
        if git_output(
            ["for-each-ref", "--format=%(refname)", "refs/replace"],
            root,
        ):
            fail(f"source checkout contains replacement refs for {provider_name}")
        if git_output(["remote", "get-url", "origin"], root) != provider["repository"]:
            fail(f"source checkout remote drift for {provider_name}")
        resolved = git_output(
            ["rev-parse", "--verify", f"{provider['revision']}^{{commit}}"],
            root,
        )
        if resolved != provider["revision"]:
            fail(f"source revision is unavailable for {provider_name}")
    for skill_name, skill in catalog["skills"].items():
        provider = evidence["providers"][skill["provider"]]
        if provider["kind"] == "owned":
            owned_source(paths, catalog, skill_name)
            continue
        entries = git_tree_entries(
            paths.sources / provider["checkout"],
            provider["revision"],
            evidence["skills"][skill_name]["sourcePath"],
        )
        skill_file = entries.get("SKILL.md")
        if skill_file is None or skill_file[0] != "file":
            fail(f"Git source lacks SKILL.md for {skill_name}")
        assert skill_file[2] is not None
        if (
            frontmatter_name_bytes(
                skill_file[2],
                f"Git SKILL.md for {skill_name}",
            )
            != skill_name
        ):
            fail(f"Git source frontmatter mismatch for {skill_name}")
        if entries_hash(entries) != skill["treeSha256"]:
            fail(f"pinned Git tree digest mismatch for {skill_name}")


def build_links(root: Path, members: list[str], catalog: dict[str, Any], bundles: Path) -> None:
    root.mkdir(mode=0o755, parents=True)
    for skill_name in sorted(members):
        skill = catalog["skills"][skill_name]
        target = bundles / skill["provider"] / "skills" / skill_name
        relative_link(root / skill_name, target)
    fsync_directory(root)


def stage_paths(paths: Paths, token: str) -> dict[str, Path]:
    return {
        "bundles": paths.agents / f".skill-bundles.stage-{token}",
        "shared": paths.agents / f".skills.stage-{token}",
        "adapters": paths.agents / f".skill-adapters.stage-{token}",
        "claude": paths.claude.parent / f".skills.catalog-stage-{token}",
        "catalog": paths.agents / f".skill-catalog.stage-{token}.json",
        "evidence": paths.agents / f".skill-evidence.stage-{token}.json",
    }


def build_staged(
    paths: Paths,
    catalog: dict[str, Any],
    evidence: dict[str, Any],
    staged: dict[str, Path],
    catalog_raw: bytes,
    evidence_raw: bytes,
) -> None:
    staged["bundles"].mkdir(mode=0o755)
    providers = sorted({skill["provider"] for skill in catalog["skills"].values()})
    for provider in providers:
        (staged["bundles"] / provider).mkdir(mode=0o755)
        (staged["bundles"] / provider / "skills").mkdir(mode=0o755)
    for skill_name in sorted(catalog["skills"]):
        skill = catalog["skills"][skill_name]
        destination = (
            staged["bundles"]
            / skill["provider"]
            / "skills"
            / skill_name
        )
        provider = evidence["providers"][skill["provider"]]
        if provider["kind"] == "owned":
            copy_tree(
                owned_source(paths, catalog, skill_name),
                destination,
            )
        else:
            entries = git_tree_entries(
                paths.sources / provider["checkout"],
                provider["revision"],
                evidence["skills"][skill_name]["sourcePath"],
            )
            write_entries(entries, destination)
        if tree_hash(destination) != skill["treeSha256"]:
            fail(f"staged bundle digest mismatch for {skill_name}")
    for provider in providers:
        fsync_directory(staged["bundles"] / provider / "skills")
        fsync_directory(staged["bundles"] / provider)
    fsync_directory(staged["bundles"])
    shared = catalog["activation"]["shared"]
    build_links(staged["shared"], shared, catalog, paths.bundles)
    for harness, members in adapter_outputs(catalog).items():
        build_links(staged["adapters"] / harness, sorted(members), catalog, paths.bundles)
    relative_link(staged["claude"], paths.adapters / "claude")
    fsync_directory(staged["adapters"])
    write_bytes(staged["catalog"], catalog_raw)
    write_bytes(staged["evidence"], evidence_raw)
    fsync_directory(paths.agents)
    fsync_directory(paths.claude.parent)


def runtime_names(root: Path, description: str) -> set[str]:
    real_directory(root, description)
    result: set[str] = set()
    with os.scandir(root) as entries:
        for entry in entries:
            if not NAME.fullmatch(entry.name):
                fail(f"invalid runtime entry in {description}: {entry.name}")
            mode = os.lstat(entry.path).st_mode
            if not stat.S_ISLNK(mode):
                fail(f"runtime entry is not a symlink: {entry.path}")
            result.add(entry.name)
    return result


def validate_runtime_link(
    link: Path,
    skill_name: str,
    catalog: dict[str, Any],
    bundles: Path,
) -> None:
    raw = os.readlink(link)
    if os.path.isabs(raw):
        fail(f"runtime link is absolute: {link}")
    lexical = Path(os.path.abspath(link.parent / raw))
    skill = catalog["skills"][skill_name]
    expected = bundles / skill["provider"] / "skills" / skill_name
    if lexical != expected or not lexical.is_relative_to(bundles):
        fail(f"runtime link selects the wrong provider for {skill_name}")
    if not Path(os.path.realpath(link)).is_dir():
        fail(f"runtime link is dangling for {skill_name}")


def omp_environment(paths: Paths) -> dict[str, str]:
    environment = os.environ.copy()
    environment["HOME"] = str(paths.home)
    environment["PI_CODING_AGENT_DIR"] = str(paths.omp_config.parent)
    environment.pop("OMP_PROFILE", None)
    environment.pop("PI_PROFILE", None)
    return environment


def omp_command(paths: Paths, arguments: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        completed = subprocess.run(
            ["omp", "config", *arguments],
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=omp_environment(paths),
        )
    except OSError as exc:
        fail(f"cannot run OMP config CLI: {exc}")
    if completed.returncode:
        detail = completed.stderr.strip() or completed.stdout.strip()
        fail(f"OMP config CLI failed: {detail}")
    return completed


def omp_config(paths: Paths) -> tuple[bytes, list[str]]:
    raw = read_bytes(paths.omp_config, "OMP config")
    completed = omp_command(paths, ["get", OMP_KEY, "--json"])
    try:
        value = json.loads(completed.stdout)["value"]
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        fail(f"OMP config get did not return {OMP_KEY}: {exc}")
    if type(value) is not list or any(type(item) is not str for item in value):
        fail(f"OMP config {OMP_KEY} must be a string array")
    return raw, value


def validate_live(
    paths: Paths,
    catalog: dict[str, Any],
    evidence: dict[str, Any],
    catalog_raw: bytes | None = None,
    evidence_raw: bytes | None = None,
    *,
    layout_version: int = LAYOUT_VERSION,
) -> dict[str, Any]:
    desired_catalog = catalog_raw or read_bytes(paths.catalog, "desired catalog")
    desired_evidence = evidence_raw or read_bytes(paths.evidence, "catalog evidence")
    if read_bytes(paths.live_catalog, "live catalog") != desired_catalog:
        fail("live catalog differs from desired catalog")
    if read_bytes(paths.live_evidence, "live evidence") != desired_evidence:
        fail("live evidence differs from desired evidence")
    real_directory(paths.bundles, "live bundle root")
    providers = {skill["provider"] for skill in catalog["skills"].values()}
    if set(os.listdir(paths.bundles)) != providers:
        fail("live bundle providers differ from catalog")
    by_provider = {
        provider: {
            skill_name
            for skill_name, skill in catalog["skills"].items()
            if skill["provider"] == provider
        }
        for provider in providers
    }
    for provider, expected in by_provider.items():
        provider_root = paths.bundles / provider
        real_directory(provider_root, f"live provider {provider}")
        real_directory(
            provider_root / "skills",
            f"live provider skills {provider}",
        )
        if set(os.listdir(provider_root)) != {"skills"}:
            fail(f"live bundle structure differs for {provider}")
        if set(os.listdir(provider_root / "skills")) != expected:
            fail(f"live bundle skills differ for {provider}")
    hashes: dict[str, str] = {}
    for skill_name, skill in catalog["skills"].items():
        root = paths.bundles / skill["provider"] / "skills" / skill_name
        reject_tree_symlinks(root, f"installed skill {skill_name}")
        if frontmatter_name(root) != skill_name:
            fail(f"installed frontmatter mismatch for {skill_name}")
        hashes[skill_name] = tree_hash(root)
        if hashes[skill_name] != skill["treeSha256"]:
            fail(f"installed digest mismatch for {skill_name}")
    shared = set(catalog["activation"]["shared"])
    adapters = adapter_outputs(catalog, layout_version=layout_version)
    if runtime_names(paths.shared, "shared catalog") != shared:
        fail("live shared catalog differs from desired activation")
    if set(os.listdir(paths.adapters)) != set(adapters):
        fail("live adapter directories differ from desired activation")
    for harness, members in adapters.items():
        root = paths.adapters / harness
        if runtime_names(root, f"{harness} adapter") != members:
            fail(f"live {harness} adapter differs from desired activation")
        for skill_name in members:
            validate_runtime_link(root / skill_name, skill_name, catalog, paths.bundles)
    for skill_name in shared:
        validate_runtime_link(paths.shared / skill_name, skill_name, catalog, paths.bundles)
    if layout_version == 1:
        real_directory(paths.claude, "legacy Claude skills")
        claude = shared | adapters["claude"]
        if runtime_names(paths.claude, "Claude skills") != claude:
            fail("live Claude skills differ from universal plus Claude adapter")
        for skill_name in claude:
            validate_runtime_link(paths.claude / skill_name, skill_name, catalog, paths.bundles)
    else:
        if not paths.claude.is_symlink():
            fail("Claude skills root must be a symlink to its managed adapter")
        claude_discovery_root(paths)
    config_raw, configured = omp_config(paths)
    expected_config = [str(paths.adapters / "omp")]
    if configured != expected_config:
        fail(f"OMP {OMP_KEY} differs from {expected_config}")
    return {
        **({"layoutVersion": layout_version} if layout_version != 1 else {}),
        "publicationId": publication_id(catalog, evidence, layout_version=layout_version),
        "catalogSha256": hashlib.sha256(desired_catalog).hexdigest(),
        "evidenceSha256": hashlib.sha256(desired_evidence).hexdigest(),
        "bundleTreeSha256": tree_hash(paths.bundles),
        "skillTreeSha256": hashes,
        "sharedTreeSha256": tree_hash(paths.shared),
        "adapterTreeSha256": tree_hash(paths.adapters),
        "claudeTreeSha256": entry_hash(paths.claude),
        "ompConfigSha256": hashlib.sha256(config_raw).hexdigest(),
        "ompConfig": configured,
    }


def preimage(paths: Paths) -> dict[str, Any]:
    claude_discovery_root(paths)
    config_raw, configured = omp_config(paths)
    state = {
        "bundleTreeSha256": tree_hash(paths.bundles),
        "sharedTreeSha256": tree_hash(paths.shared),
        "adapterTreeSha256": tree_hash(paths.adapters),
        "claudeTreeSha256": entry_hash(paths.claude),
        "catalogSha256": hashlib.sha256(read_bytes(paths.live_catalog, "live catalog")).hexdigest(),
        "ompConfigSha256": hashlib.sha256(config_raw).hexdigest(),
        "ompConfig": configured,
        "liveEvidence": os.path.lexists(paths.live_evidence),
    }
    if state["liveEvidence"]:
        state["evidenceSha256"] = hashlib.sha256(
            read_bytes(paths.live_evidence, "live evidence")
        ).hexdigest()
    return state


def transaction_manifest(path: Path) -> dict[str, Any]:
    _, value = load_json(path / "manifest.json", "transaction manifest")
    return value


def record(path: Path, manifest: dict[str, Any], phase: str, **changes: Any) -> None:
    manifest["phase"] = phase
    manifest.setdefault("history", []).append({"phase": phase, "at": int(time.time())})
    manifest.update(changes)
    replace_bytes(path / "manifest.json", canonical(manifest) + b"\n")


def backup(paths: Paths, before: dict[str, Any], transaction: Path) -> dict[str, Any]:
    paths.backups.mkdir(mode=0o700, parents=True, exist_ok=True)
    absent(transaction, "catalog publication transaction")
    transaction.mkdir(mode=0o700)
    fsync_directory(paths.backups)
    manifest = {
        "transaction": transaction.name,
        "createdAt": int(time.time()),
        "createdAtNs": time.time_ns(),
        "state": "in-progress",
        "phase": "backup-created",
        "history": [{"phase": "backup-created", "at": int(time.time())}],
        "before": before,
    }
    replace_bytes(transaction / "manifest.json", canonical(manifest) + b"\n")
    copy_tree(paths.bundles, transaction / "skill-bundles")
    copy_tree(paths.shared, transaction / "skills")
    copy_tree(paths.adapters, transaction / "skill-adapters")
    copy_entry(paths.claude, transaction / "claude-skills")
    write_bytes(transaction / "skill-catalog.json", read_bytes(paths.live_catalog, "live catalog"))
    if os.path.lexists(paths.live_evidence):
        write_bytes(
            transaction / "skill-evidence.json",
            read_bytes(paths.live_evidence, "live evidence"),
        )
    write_bytes(transaction / "omp-config.yml", read_bytes(paths.omp_config, "OMP config"))
    record(transaction, manifest, "backup-complete")
    return manifest


def provider_summary(provider: dict[str, Any]) -> dict[str, Any]:
    if "kind" in provider:
        return {
            key: provider[key]
            for key in ("kind", "repository", "revision", "checkout")
            if key in provider
        }
    if provider.get("ownership") == "owned":
        return {"kind": "owned"}
    if provider.get("sourceUrl") and provider.get("sourceRevision"):
        return {
            "kind": "git",
            "repository": provider["sourceUrl"],
            "revision": provider["sourceRevision"],
        }
    return {"kind": "unknown"}


def plan(paths: Paths = DEFAULT) -> dict[str, Any]:
    catalog, evidence = validate_documents(paths)
    validate_sources(paths, catalog, evidence)
    desired_id = publication_id(catalog, evidence)
    current_shared = runtime_names(paths.shared, "shared catalog")
    current_omp = runtime_names(paths.adapters / "omp", "OMP adapter")
    current_claude = runtime_names(claude_discovery_root(paths), "Claude skills")
    current_active = current_shared | current_omp | current_claude
    desired_shared = set(catalog["activation"]["shared"])
    desired_omp = set(catalog["activation"]["adapters"]["omp"])
    desired_claude = desired_shared | set(
        catalog["activation"]["adapters"]["claude"]
    )
    _, live_catalog = load_json(paths.live_catalog, "live catalog")
    live_skills = live_catalog.get("skills", {})
    if type(live_skills) is not dict:
        live_skills = {}
    desired_skills = catalog["skills"]
    content_updates: list[str] = []
    state_updates: list[str] = []
    for skill_name, skill in desired_skills.items():
        current = live_skills.get(skill_name, {})
        installed = (
            paths.bundles
            / skill["provider"]
            / "skills"
            / skill_name
        )
        installed_path = Path(os.path.realpath(installed))
        installed_hash = (
            tree_hash(installed_path)
            if os.path.lexists(installed) and installed_path.is_dir()
            else None
        )
        if (
            current.get("provider") != skill["provider"]
            or current.get("treeSha256") != skill["treeSha256"]
            or installed_hash != skill["treeSha256"]
        ):
            content_updates.append(skill_name)
        current_state = current.get(
            "state",
            "active" if skill_name in current_active else "archived",
        )
        if current_state != skill["state"]:
            state_updates.append(
                f"{skill_name}: {current_state} -> {skill['state']}"
            )
    installed_names: set[str] = set()
    real_directory(paths.bundles, "live bundle root")
    with os.scandir(paths.bundles) as provider_entries:
        for provider_entry in provider_entries:
            provider_root = Path(provider_entry.path)
            real_directory(
                provider_root,
                f"live provider {provider_entry.name}",
            )
            skills_root = provider_root / "skills"
            real_directory(
                skills_root,
                f"live provider skills {provider_entry.name}",
            )
            installed_names.update(os.listdir(skills_root))
    bundle_removals = sorted(installed_names - set(desired_skills))
    current_providers = live_catalog.get("providers", {})
    if os.path.lexists(paths.live_evidence):
        _, live_evidence = load_json(paths.live_evidence, "live evidence")
        current_providers = live_evidence.get("providers", {})
        current_skill_evidence = live_evidence.get("skills", {})
        if type(current_skill_evidence) is not dict:
            current_skill_evidence = {}
        evidence_updates = sorted(
            skill_name
            for skill_name in (
                set(evidence["skills"]) | set(current_skill_evidence)
            )
            if current_skill_evidence.get(skill_name)
            != evidence["skills"].get(skill_name)
        )
        evidence_document = (
            ["update skill-evidence.json"] if evidence_updates else []
        )
    else:
        current_skill_evidence = {}
        evidence_updates = []
        evidence_document = ["create skill-evidence.json"]
    if type(current_providers) is not dict:
        current_providers = {}
    provider_updates = sorted(
        provider_name
        for provider_name in (
            set(evidence["providers"]) | set(current_providers)
        )
        if provider_summary(current_providers.get(provider_name, {}))
        != provider_summary(evidence["providers"].get(provider_name, {}))
    )
    schema_before = live_catalog.get("schemaVersion", "unknown")
    document_updates = (
        [f"skill-catalog schema {schema_before} -> 3"]
        if schema_before != 3
        else []
    ) + evidence_document
    immutable_conversions: list[str] = []
    for skill_name, skill in desired_skills.items():
        installed = (
            paths.bundles
            / skill["provider"]
            / "skills"
            / skill_name
        )
        if os.path.lexists(installed) and stat.S_ISLNK(os.lstat(installed).st_mode):
            immutable_conversions.append(skill_name)
    return {
        "publicationId": desired_id,
        "changes": {
            "documents": document_updates,
            "runtimeLayout": (
                ["Claude: native directory -> managed adapter root symlink"]
                if not paths.claude.is_symlink()
                else []
            ),
            "bundleContent": sorted(content_updates),
            "bundleRemove": bundle_removals,
            "bundleLayout": sorted(immutable_conversions),
            "skillState": sorted(state_updates),
            "providerProvenance": provider_updates,
            "reviewEvidence": evidence_updates,
            "shared": {
                "add": sorted(desired_shared - current_shared),
                "remove": sorted(current_shared - desired_shared),
            },
            "omp": {
                "add": sorted(desired_omp - current_omp),
                "remove": sorted(current_omp - desired_omp),
            },
            "claude": {
                "add": sorted(desired_claude - current_claude),
                "remove": sorted(current_claude - desired_claude),
            },
        },
        "expected": {
            "installed": len(catalog["skills"]),
            "archived": sum(
                skill["state"] == "archived"
                for skill in catalog["skills"].values()
            ),
            "shared": len(desired_shared),
            "ompEffective": len(desired_shared | desired_omp),
            "claudeEffective": len(desired_claude),
        },
        "backup": str(paths.backups / f"{desired_id}-<transaction-id>"),
        "handoff": (
            "Reload OMP and restart Claude after successful publication."
        ),
    }


def _apply_locked(
    paths: Paths,
    fail_phase: str | None,
    catalog_raw: bytes,
    evidence_raw: bytes,
    catalog: dict[str, Any],
    evidence: dict[str, Any],
    desired_id: str,
) -> dict[str, Any]:
    before = preimage(paths)
    expected_config = [str(paths.adapters / "omp")]
    if before["ompConfig"] != expected_config:
        fail(f"OMP {OMP_KEY} must equal {expected_config} before publication")
    token = uuid.uuid4().hex
    staged = stage_paths(paths, token)
    transaction = paths.backups / f"{desired_id}-{token}"
    manifest: dict[str, Any] | None = None
    phase = "preparation"
    try:
        manifest = backup(paths, before, transaction)
        write_bytes(transaction / "published-skill-catalog.json", catalog_raw)
        write_bytes(transaction / "published-skill-evidence.json", evidence_raw)
        phase = "staging"
        record(transaction, manifest, phase)
        if preimage(paths) != before:
            fail("live preimage drifted before staging")
        build_staged(
            paths,
            catalog,
            evidence,
            staged,
            catalog_raw,
            evidence_raw,
        )
        phase = "staged"
        record(transaction, manifest, phase)
        if preimage(paths) != before:
            fail("live preimage drifted before publication")
        if (
            read_bytes(paths.catalog, "desired catalog") != catalog_raw
            or read_bytes(paths.evidence, "catalog evidence") != evidence_raw
        ):
            fail("desired publication changed after confirmation")
        publications = (
            ("bundles", paths.bundles, "displaced-skill-bundles"),
            ("shared", paths.shared, "displaced-skills"),
            ("adapters", paths.adapters, "displaced-skill-adapters"),
            ("claude", paths.claude, "displaced-claude-skills"),
            ("catalog", paths.live_catalog, "displaced-skill-catalog.json"),
            ("evidence", paths.live_evidence, "displaced-skill-evidence.json"),
        )
        for key, live, displaced_name in publications:
            atomic_publish(staged[key], live, transaction / displaced_name)
            phase = f"{key}-published"
            record(transaction, manifest, phase)
            if fail_phase == key:
                fail(f"injected failure after {key} publication")
        after = validate_live(
            paths,
            catalog,
            evidence,
            catalog_raw,
            evidence_raw,
        )
        write_bytes(
            transaction / "after.json",
            canonical({"after": after}) + b"\n",
        )
        record(transaction, manifest, "complete", state="complete")
        return {
            "transaction": transaction.name,
            "publicationId": desired_id,
            "after": after,
            "handoff": (
                "/reload-plugins, then restart Claude for runtime verification"
            ),
        }
    except Exception as exc:
        detail = str(exc)
        if manifest is not None:
            try:
                record(transaction, manifest, phase, state="failed", error=detail)
            except Exception as metadata_error:
                detail = (
                    f"{detail}; transaction metadata update failed: "
                    f"{metadata_error}"
                )
        if transaction.exists():
            raise CatalogError(
                f"publication failed during {phase}: {detail}; "
                f"recovery retained in {transaction}"
            ) from exc
        if isinstance(exc, CatalogError):
            raise
        raise CatalogError(f"publication failed: {exc}") from exc


def apply(
    confirm: str,
    paths: Paths = DEFAULT,
    fail_phase: str | None = None,
) -> dict[str, Any]:
    catalog_raw, evidence_raw, catalog, evidence = desired_documents(paths)
    validate_sources(paths, catalog, evidence)
    desired_id = publication_id(catalog, evidence)
    if confirm != desired_id:
        fail("apply requires --confirm with the exact publication identity")
    lock = acquire_lock(paths)
    try:
        locked = desired_documents(paths)
        if locked[:2] != (catalog_raw, evidence_raw):
            fail("desired publication changed before lifecycle lock")
        _, _, catalog, evidence = locked
        validate_sources(paths, catalog, evidence)
        return _apply_locked(
            paths,
            fail_phase,
            catalog_raw,
            evidence_raw,
            catalog,
            evidence,
            desired_id,
        )
    finally:
        release_lock(lock)


def verify(paths: Paths = DEFAULT) -> dict[str, Any]:
    catalog, evidence = validate_documents(paths)
    validate_sources(paths, catalog, evidence)
    return validate_live(paths, catalog, evidence)


def latest_complete(paths: Paths) -> Path:
    real_directory(paths.backups, "catalog publication backups")
    candidates: list[tuple[int, Path]] = []
    for entry in paths.backups.iterdir():
        if not entry.is_dir():
            continue
        manifest = transaction_manifest(entry)
        if manifest.get("state") == "complete":
            candidates.append(
                (int(manifest.get("createdAtNs", 0)), entry)
            )
    if not candidates:
        fail("no complete catalog publication is available")
    return max(candidates, key=lambda item: (item[0], item[1].name))[1]


def _rollback_last_locked(transaction: Path, paths: Paths) -> dict[str, Any]:
    manifest = transaction_manifest(transaction)
    _, after_document = load_json(transaction / "after.json", "after manifest")
    expected_after = after_document.get("after")
    if type(expected_after) is not dict:
        fail("after manifest is malformed")
    catalog_raw, catalog = load_json(
        transaction / "published-skill-catalog.json",
        "published catalog",
    )
    evidence_raw, evidence = load_json(
        transaction / "published-skill-evidence.json",
        "published evidence",
    )
    validate_values(catalog, evidence)
    if (
        validate_live(
            paths,
            catalog,
            evidence,
            catalog_raw,
            evidence_raw,
            layout_version=expected_after.get("layoutVersion", 1),
        )
        != expected_after
    ):
        fail("rollback refused: live post-state changed")
    token = uuid.uuid4().hex
    post = transaction / f"rolled-back-post-state-{token}"
    post.mkdir(mode=0o700)
    fsync_directory(transaction)
    try:
        restores = (
            (
                transaction / "skill-bundles",
                paths.bundles,
                post / "skill-bundles",
            ),
            (transaction / "skills", paths.shared, post / "skills"),
            (
                transaction / "skill-adapters",
                paths.adapters,
                post / "skill-adapters",
            ),
            (
                transaction / "claude-skills",
                paths.claude,
                post / "claude-skills",
            ),
            (
                transaction / "skill-catalog.json",
                paths.live_catalog,
                post / "skill-catalog.json",
            ),
        )
        for backup_path, live, displaced in restores:
            restore_publication(backup_path, live, displaced)
        backup_evidence = transaction / "skill-evidence.json"
        if os.path.lexists(backup_evidence):
            restore_publication(
                backup_evidence,
                paths.live_evidence,
                post / "skill-evidence.json",
            )
        else:
            preserve_displaced(
                paths.live_evidence,
                post / "skill-evidence.json",
            )
        config_backup = transaction / "omp-config.yml"
        config_stage = (
            paths.omp_config.parent / f".config.catalog-rollback-{token}.yml"
        )
        write_bytes(
            config_stage,
            read_bytes(config_backup, "backup OMP config"),
            stat.S_IMODE(os.lstat(paths.omp_config).st_mode),
        )
        atomic_publish(
            config_stage,
            paths.omp_config,
            post / "omp-config.yml",
        )
        if preimage(paths) != manifest["before"]:
            fail("rollback failed to restore the exact preimage")
        retained = [str(transaction), str(post)]
        record(
            transaction,
            manifest,
            "rolled-back",
            state="rolled-back",
            retained=retained,
        )
        return {
            "transaction": transaction.name,
            "state": "rolled-back",
            "retained": retained,
        }
    except Exception as exc:
        detail = str(exc)
        try:
            record(
                transaction,
                manifest,
                "rollback-failed",
                state="rollback-failed",
                error=detail,
            )
        except Exception as metadata_error:
            detail = (
                f"{detail}; transaction metadata update failed: "
                f"{metadata_error}"
            )
        raise CatalogError(
            f"rollback failed: {detail}; recovery retained in {transaction}"
        ) from exc


def rollback_last(confirm: str, paths: Paths = DEFAULT) -> dict[str, Any]:
    lock = acquire_lock(paths)
    try:
        transaction = latest_complete(paths)
        if confirm != transaction.name:
            fail(
                "rollback requires --confirm with the latest transaction name"
            )
        return _rollback_last_locked(transaction, paths)
    finally:
        release_lock(lock)


def print_plan(result: dict[str, Any]) -> None:
    print(f"Publication: {result['publicationId']}")
    for target, changes in result["changes"].items():
        if isinstance(changes, dict):
            print(
                f"- {target}: "
                f"+{len(changes['add'])} -{len(changes['remove'])}"
            )
            for skill_name in changes["add"]:
                print(f"  + {skill_name}")
            for skill_name in changes["remove"]:
                print(f"  - {skill_name}")
        else:
            value = ", ".join(changes) if changes else "none"
            print(f"- {target}: {value}")
    print(f"Rollback: {result['backup']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.set_defaults(format="text")
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("validate")
    plan_parser = subparsers.add_parser("plan")
    plan_parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
    )
    apply_parser = subparsers.add_parser("apply")
    apply_parser.add_argument("--confirm", required=True)
    schema_parser = subparsers.add_parser("schema")
    schema_parser.add_argument("kind", choices=("catalog", "evidence"))
    verify_parser = subparsers.add_parser("verify")
    verify_parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
    )
    rollback_parser = subparsers.add_parser("rollback")
    rollback_parser.add_argument("--confirm", required=True)
    args = parser.parse_args(argv)
    try:
        command = args.command or "plan"
        if command == "validate":
            catalog, evidence = validate_documents()
            validate_sources(DEFAULT, catalog, evidence)
            print(
                f"valid publication {publication_id(catalog, evidence)}"
            )
        elif command == "plan":
            result = plan()
            if args.format == "json":
                print(json.dumps(result, sort_keys=True, indent=2))
            else:
                print_plan(result)
        elif command == "apply":
            print(
                json.dumps(
                    apply(args.confirm),
                    sort_keys=True,
                    indent=2,
                )
            )
        elif command == "schema":
            sys.stdout.buffer.write(schema_bytes(args.kind))
            sys.stdout.buffer.write(b"\n")
        elif command == "verify":
            result = verify()
            if args.format == "json":
                print(json.dumps(result, sort_keys=True, indent=2))
            else:
                print(f"verified publication {result['publicationId']}")
        else:
            print(
                json.dumps(
                    rollback_last(args.confirm),
                    sort_keys=True,
                    indent=2,
                )
            )
        return 0
    except CatalogError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
