from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .errors import LoadoutError
from .filesystem import (
    entry_hash,
    read_bytes,
    reject_tree_symlinks,
    require_directory,
    stat_entry,
    tree_hash,
)
from .integrity import TREE_HASH_VERSION
from .legacy import legacy_entry_hash, legacy_tree_hash
from .model import LAYOUT_VERSION, NAME_PATTERN, Catalog, PublicationDocuments, publication_id
from .paths import LoadoutPaths

OMP_KEY = "skills.customDirectories"


def adapter_members(
    catalog: Catalog,
    *,
    layout_version: int = LAYOUT_VERSION,
) -> Mapping[str, frozenset[str]]:
    members: dict[str, set[str]] = {
        "omp": set(catalog.activation.omp),
        "claude": set(catalog.activation.claude),
    }
    if layout_version == LAYOUT_VERSION:
        members["claude"].update(catalog.activation.shared)
    return {name: frozenset(values) for name, values in members.items()}


@dataclass(frozen=True, slots=True)
class LiveSnapshot:
    bundle_tree_sha256: str
    shared_tree_sha256: str
    adapter_tree_sha256: str
    claude_tree_sha256: str
    catalog_sha256: str
    evidence_sha256: str | None
    omp_config_sha256: str
    omp_config: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "bundleTreeSha256": self.bundle_tree_sha256,
            "sharedTreeSha256": self.shared_tree_sha256,
            "adapterTreeSha256": self.adapter_tree_sha256,
            "claudeTreeSha256": self.claude_tree_sha256,
            "catalogSha256": self.catalog_sha256,
            "ompConfigSha256": self.omp_config_sha256,
            "ompConfig": list(self.omp_config),
            "liveEvidence": self.evidence_sha256 is not None,
        }
        if self.evidence_sha256 is not None:
            result["evidenceSha256"] = self.evidence_sha256
        return result

    @classmethod
    def from_dict(cls, value: Mapping[str, object]) -> LiveSnapshot:
        try:
            config = value["ompConfig"]
            if type(config) is not list or any(type(item) is not str for item in config):
                raise TypeError("ompConfig")
            live_evidence = value["liveEvidence"]
            if type(live_evidence) is not bool:
                raise TypeError("liveEvidence")
            evidence = value.get("evidenceSha256")
            if live_evidence and type(evidence) is not str:
                raise TypeError("evidenceSha256")
            if not live_evidence:
                evidence = None
            return cls(
                bundle_tree_sha256=_string(value, "bundleTreeSha256"),
                shared_tree_sha256=_string(value, "sharedTreeSha256"),
                adapter_tree_sha256=_string(value, "adapterTreeSha256"),
                claude_tree_sha256=_string(value, "claudeTreeSha256"),
                catalog_sha256=_string(value, "catalogSha256"),
                evidence_sha256=evidence if isinstance(evidence, str) else None,
                omp_config_sha256=_string(value, "ompConfigSha256"),
                omp_config=tuple(config),
            )
        except (KeyError, TypeError) as exc:
            raise LoadoutError("transaction snapshot is malformed") from exc


@dataclass(frozen=True, slots=True)
class Verification:
    publication_id: str
    catalog_sha256: str
    evidence_sha256: str
    bundle_tree_sha256: str
    skill_tree_sha256: Mapping[str, str]
    shared_tree_sha256: str
    adapter_tree_sha256: str
    claude_tree_sha256: str
    omp_config_sha256: str
    omp_config: tuple[str, ...]
    layout_version: int = LAYOUT_VERSION
    tree_hash_version: int = TREE_HASH_VERSION

    def to_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "publicationId": self.publication_id,
            "catalogSha256": self.catalog_sha256,
            "evidenceSha256": self.evidence_sha256,
            "bundleTreeSha256": self.bundle_tree_sha256,
            "skillTreeSha256": dict(self.skill_tree_sha256),
            "sharedTreeSha256": self.shared_tree_sha256,
            "adapterTreeSha256": self.adapter_tree_sha256,
            "claudeTreeSha256": self.claude_tree_sha256,
            "ompConfigSha256": self.omp_config_sha256,
            "ompConfig": list(self.omp_config),
        }
        if self.layout_version != 1:
            result = {"layoutVersion": self.layout_version, **result}
        if self.tree_hash_version != 1:
            result = {"treeHashVersion": self.tree_hash_version, **result}
        return result


class OmpConfig:
    def __init__(self, paths: LoadoutPaths) -> None:
        self._paths = paths

    def read(self) -> tuple[bytes, tuple[str, ...]]:
        raw = read_bytes(self._paths.omp_config, "OMP config")
        completed = self._run(["get", OMP_KEY, "--json"])
        try:
            value = json.loads(completed.stdout)["value"]
        except (KeyError, TypeError, json.JSONDecodeError) as exc:
            raise LoadoutError(f"OMP config get did not return {OMP_KEY}: {exc}") from exc
        if type(value) is not list or any(type(item) is not str for item in value):
            raise LoadoutError(f"OMP config {OMP_KEY} must be a string array")
        return raw, tuple(value)

    def environment(self) -> dict[str, str]:
        environment = os.environ.copy()
        environment["HOME"] = str(self._paths.home)
        environment["PI_CODING_AGENT_DIR"] = str(self._paths.omp_config.parent)
        environment.pop("OMP_PROFILE", None)
        environment.pop("PI_PROFILE", None)
        return environment

    def _run(self, arguments: list[str]) -> subprocess.CompletedProcess[str]:
        try:
            completed = subprocess.run(
                ["omp", "config", *arguments],
                check=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                env=self.environment(),
            )
        except OSError as exc:
            raise LoadoutError(f"cannot run OMP config CLI: {exc}") from exc
        if completed.returncode:
            detail = completed.stderr.strip() or completed.stdout.strip()
            raise LoadoutError(f"OMP config CLI failed: {detail}")
        return completed


class LoadoutRuntime:
    def __init__(self, paths: LoadoutPaths) -> None:
        self.paths = paths
        self.omp = OmpConfig(paths)

    def claude_root(self) -> Path:
        mode = stat_entry(self.paths.claude, "Claude skills root").st_mode
        if stat.S_ISDIR(mode):
            return self.paths.claude

        expected = os.path.relpath(self.paths.adapters / "claude", self.paths.claude.parent)
        if not stat.S_ISLNK(mode) or os.readlink(self.paths.claude) != expected:
            raise LoadoutError(f"Claude skills root must link exactly to {expected}")

        require_directory(self.paths.adapters, "adapter root")
        root = self.paths.adapters / "claude"
        require_directory(root, "Claude adapter")
        return root

    def names(self, root: Path, description: str) -> frozenset[str]:
        require_directory(root, description)
        names: set[str] = set()
        with os.scandir(root) as entries:
            for entry in entries:
                if not NAME_PATTERN.fullmatch(entry.name):
                    raise LoadoutError(f"invalid runtime entry in {description}: {entry.name}")
                if not stat.S_ISLNK(os.lstat(entry.path).st_mode):
                    raise LoadoutError(f"runtime entry is not a symlink: {entry.path}")
                names.add(entry.name)
        return frozenset(names)

    def snapshot(self) -> LiveSnapshot:
        self.claude_root()
        config_raw, configured = self.omp.read()
        evidence_hash = None
        if os.path.lexists(self.paths.live_evidence):
            evidence_hash = hashlib.sha256(
                read_bytes(self.paths.live_evidence, "live evidence")
            ).hexdigest()

        return LiveSnapshot(
            bundle_tree_sha256=tree_hash(self.paths.bundles),
            shared_tree_sha256=tree_hash(self.paths.shared),
            adapter_tree_sha256=tree_hash(self.paths.adapters),
            claude_tree_sha256=entry_hash(self.paths.claude),
            catalog_sha256=hashlib.sha256(
                read_bytes(self.paths.live_catalog, "live catalog")
            ).hexdigest(),
            evidence_sha256=evidence_hash,
            omp_config_sha256=hashlib.sha256(config_raw).hexdigest(),
            omp_config=configured,
        )

    def verify(
        self,
        documents: PublicationDocuments,
        *,
        catalog_bytes: bytes | None = None,
        evidence_bytes: bytes | None = None,
        layout_version: int = LAYOUT_VERSION,
        tree_hash_version: int = TREE_HASH_VERSION,
    ) -> Verification:
        identity = publication_id(
            documents.catalog_value,
            documents.evidence_value,
            layout_version=layout_version,
            tree_hash_version=tree_hash_version,
        )
        hash_tree = legacy_tree_hash if tree_hash_version == 1 else tree_hash
        hash_entry = legacy_entry_hash if tree_hash_version == 1 else entry_hash
        catalog_raw = catalog_bytes if catalog_bytes is not None else documents.catalog_bytes
        evidence_raw = evidence_bytes if evidence_bytes is not None else documents.evidence_bytes
        catalog = documents.catalog

        if read_bytes(self.paths.live_catalog, "live catalog") != catalog_raw:
            raise LoadoutError("live catalog differs from desired catalog")
        if read_bytes(self.paths.live_evidence, "live evidence") != evidence_raw:
            raise LoadoutError("live evidence differs from desired evidence")

        require_directory(self.paths.bundles, "live bundle root")
        providers = {skill.provider for skill in catalog.skills.values()}
        if set(os.listdir(self.paths.bundles)) != providers:
            raise LoadoutError("live bundle providers differ from catalog")

        expected_by_provider = {
            provider: {
                skill.name for skill in catalog.skills.values() if skill.provider == provider
            }
            for provider in providers
        }
        for provider, expected in expected_by_provider.items():
            root = self.paths.bundles / provider
            require_directory(root, f"live provider {provider}")
            skills = root / "skills"
            require_directory(skills, f"live provider skills {provider}")
            if set(os.listdir(root)) != {"skills"}:
                raise LoadoutError(f"live bundle structure differs for {provider}")
            if set(os.listdir(skills)) != expected:
                raise LoadoutError(f"live bundle skills differ for {provider}")

        hashes: dict[str, str] = {}
        for skill in catalog.skills.values():
            root = self.paths.bundles / skill.provider / "skills" / skill.name
            reject_tree_symlinks(root, f"installed skill {skill.name}")
            from .sources import frontmatter_name

            if frontmatter_name(root) != skill.name:
                raise LoadoutError(f"installed frontmatter mismatch for {skill.name}")
            hashes[skill.name] = hash_tree(root)
            if hashes[skill.name] != skill.tree_sha256:
                raise LoadoutError(f"installed digest mismatch for {skill.name}")

        shared = frozenset(catalog.activation.shared)
        adapters = adapter_members(catalog, layout_version=layout_version)
        if self.names(self.paths.shared, "shared catalog") != shared:
            raise LoadoutError("live shared catalog differs from desired activation")
        require_directory(self.paths.adapters, "adapter root")
        if set(os.listdir(self.paths.adapters)) != set(adapters):
            raise LoadoutError("live adapter directories differ from desired activation")

        for harness, members in adapters.items():
            root = self.paths.adapters / harness
            if self.names(root, f"{harness} adapter") != members:
                raise LoadoutError(f"live {harness} adapter differs from desired activation")
            for skill_name in members:
                self._validate_link(root / skill_name, skill_name, catalog)

        for skill_name in shared:
            self._validate_link(self.paths.shared / skill_name, skill_name, catalog)

        if layout_version == 1:
            require_directory(self.paths.claude, "legacy Claude skills")
            claude = shared | adapters["claude"]
            if self.names(self.paths.claude, "Claude skills") != claude:
                raise LoadoutError("live Claude skills differ from universal plus Claude adapter")
            for skill_name in claude:
                self._validate_link(self.paths.claude / skill_name, skill_name, catalog)
        else:
            if not self.paths.claude.is_symlink():
                raise LoadoutError("Claude skills root must be a symlink to its managed adapter")
            self.claude_root()

        config_raw, configured = self.omp.read()
        expected_config = (str(self.paths.adapters / "omp"),)
        if configured != expected_config:
            raise LoadoutError(f"OMP {OMP_KEY} differs from {list(expected_config)}")

        return Verification(
            publication_id=identity,
            catalog_sha256=hashlib.sha256(catalog_raw).hexdigest(),
            evidence_sha256=hashlib.sha256(evidence_raw).hexdigest(),
            bundle_tree_sha256=hash_tree(self.paths.bundles),
            skill_tree_sha256=hashes,
            shared_tree_sha256=hash_tree(self.paths.shared),
            adapter_tree_sha256=hash_tree(self.paths.adapters),
            claude_tree_sha256=hash_entry(self.paths.claude),
            omp_config_sha256=hashlib.sha256(config_raw).hexdigest(),
            omp_config=configured,
            layout_version=layout_version,
            tree_hash_version=tree_hash_version,
        )

    def _validate_link(self, link: Path, skill_name: str, catalog: Catalog) -> None:
        raw = os.readlink(link)
        if os.path.isabs(raw):
            raise LoadoutError(f"runtime link is absolute: {link}")

        lexical = Path(os.path.abspath(link.parent / raw))
        skill = catalog.skills[skill_name]
        expected = self.paths.bundles / skill.provider / "skills" / skill_name
        if lexical != expected or not lexical.is_relative_to(self.paths.bundles):
            raise LoadoutError(f"runtime link selects the wrong provider for {skill_name}")
        if not Path(os.path.realpath(link)).is_dir():
            raise LoadoutError(f"runtime link is dangling for {skill_name}")


def _string(value: Mapping[str, object], key: str) -> str:
    item = value[key]
    if type(item) is not str:
        raise TypeError(key)
    return item
