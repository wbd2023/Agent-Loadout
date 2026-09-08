from __future__ import annotations

import os
import subprocess
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .errors import LoadoutError
from .filesystem import (
    copy_tree,
    fsync_directory,
    make_directory,
    read_bytes,
    reject_tree_symlinks,
    require_absent,
    require_directory,
    tree_hash,
    write_bytes,
)
from .integrity import TREE_HASH_VERSION, directory_digest, file_digest, hex_digest
from .model import (
    NAME_PATTERN,
    Catalog,
    Evidence,
    GitProvider,
    OwnedProvider,
    Skill,
    SkillReview,
)
from .paths import LoadoutPaths


@dataclass(frozen=True, slots=True)
class SkillHashReport:
    tree_hash_version: int
    skills: Mapping[str, str]

    def to_dict(self) -> dict[str, object]:
        return {
            "treeHashVersion": self.tree_hash_version,
            "skills": dict(self.skills),
        }


@dataclass(frozen=True, slots=True)
class GitDirectory:
    mode: int


@dataclass(frozen=True, slots=True)
class GitFile:
    mode: int
    data: bytes


GitEntry = GitDirectory | GitFile


@dataclass(frozen=True, slots=True)
class GitTree:
    entries: Mapping[str, GitEntry]

    @property
    def sha256(self) -> str:
        children: dict[str, list[str]] = {}
        for path in self.entries:
            if not path:
                continue
            parent = PurePosixPath(path).parent.as_posix()
            children.setdefault("" if parent == "." else parent, []).append(path)

        def visit(path: str) -> bytes:
            entry = self.entries[path]
            if isinstance(entry, GitFile):
                return file_digest(entry.mode, entry.data)

            nodes = [(PurePosixPath(child).name, visit(child)) for child in children.get(path, [])]
            return directory_digest(entry.mode, nodes)

        return hex_digest(visit(""))

    def write(self, destination: Path) -> None:
        require_absent(destination, "staged Git skill")
        make_directory(destination, 0o700)

        directories = sorted(
            (
                path
                for path, entry in self.entries.items()
                if path and isinstance(entry, GitDirectory)
            ),
            key=lambda path: (len(PurePosixPath(path).parts), path),
        )
        for path in directories:
            make_directory(destination / path, 0o700)

        for path, entry in sorted(self.entries.items()):
            if isinstance(entry, GitDirectory):
                continue
            write_bytes(destination / path, entry.data, entry.mode)

        for path in reversed(directories):
            directory = destination / path
            os.chmod(directory, self.entries[path].mode)
            fsync_directory(directory)

        os.chmod(destination, self.entries[""].mode)
        fsync_directory(destination)
        fsync_directory(destination.parent)


class SkillSource(ABC):
    @abstractmethod
    def tree_sha256(self, skill: Skill, review: SkillReview) -> str:
        pass

    @abstractmethod
    def validate(self, skill: Skill, review: SkillReview) -> None:
        pass

    @abstractmethod
    def stage(self, skill: Skill, review: SkillReview, destination: Path) -> None:
        pass


@dataclass(slots=True)
class OwnedSource(SkillSource):
    root: Path

    def tree_sha256(self, skill: Skill, review: SkillReview) -> str:
        source = self.root / skill.name
        reject_tree_symlinks(source, f"owned source {skill.name}")
        if frontmatter_name(source) != skill.name:
            raise LoadoutError(f"owned source frontmatter mismatch for {skill.name}")
        return tree_hash(source)

    def validate(self, skill: Skill, review: SkillReview) -> None:
        if self.tree_sha256(skill, review) != skill.tree_sha256:
            raise LoadoutError(f"owned source digest mismatch for {skill.name}")

    def stage(self, skill: Skill, review: SkillReview, destination: Path) -> None:
        source = self.root / skill.name
        self.validate(skill, review)
        copy_tree(source, destination)


@dataclass(slots=True)
class GitSource(SkillSource):
    provider: GitProvider
    root: Path

    def validate_provider(self) -> None:
        require_directory(self.root, f"source checkout {self.provider.name}")
        if self._text(["for-each-ref", "--format=%(refname)", "refs/replace"]):
            raise LoadoutError(
                f"source checkout contains replacement refs for {self.provider.name}"
            )
        if self._text(["remote", "get-url", "origin"]) != self.provider.repository:
            raise LoadoutError(f"source checkout remote drift for {self.provider.name}")
        resolved = self._text(["rev-parse", "--verify", f"{self.provider.revision}^{{commit}}"])
        if resolved != self.provider.revision:
            raise LoadoutError(f"source revision is unavailable for {self.provider.name}")

    def tree_sha256(self, skill: Skill, review: SkillReview) -> str:
        return self._reviewed_tree(skill, review).sha256

    def validate(self, skill: Skill, review: SkillReview) -> None:
        if self.tree_sha256(skill, review) != skill.tree_sha256:
            raise LoadoutError(f"pinned Git tree digest mismatch for {skill.name}")

    def stage(self, skill: Skill, review: SkillReview, destination: Path) -> None:
        tree = self._reviewed_tree(skill, review)
        if tree.sha256 != skill.tree_sha256:
            raise LoadoutError(f"pinned Git tree digest mismatch for {skill.name}")
        tree.write(destination)

    def _reviewed_tree(self, skill: Skill, review: SkillReview) -> GitTree:
        tree = self._skill_tree(skill, review)
        skill_file = tree.entries.get("SKILL.md")
        if not isinstance(skill_file, GitFile):
            raise LoadoutError(f"Git source lacks SKILL.md for {skill.name}")
        if _frontmatter_name_bytes(skill_file.data, f"Git SKILL.md for {skill.name}") != skill.name:
            raise LoadoutError(f"Git source frontmatter mismatch for {skill.name}")
        return tree

    def _skill_tree(self, skill: Skill, review: SkillReview) -> GitTree:
        if review.source_path is None:
            raise LoadoutError(f"upstream skill {skill.name} lacks a relative sourcePath")
        return self._tree(self.provider.revision, review.source_path)

    def _tree(self, revision: str, source_path: str) -> GitTree:
        source_path = source_path.rstrip("/")
        if self._bytes(["cat-file", "-t", f"{revision}:{source_path}"]) != b"tree\n":
            raise LoadoutError(f"Git source root is not a tree: {source_path}")

        raw = self._bytes(["ls-tree", "-rz", "--full-tree", revision, "--", source_path])
        entries: dict[str, GitEntry] = {"": GitDirectory(mode=0o755)}
        prefix = source_path + "/"

        for record in raw.split(b"\0"):
            if not record:
                continue
            try:
                metadata, raw_path = record.split(b"\t", 1)
                raw_mode, raw_type, raw_object = metadata.split(b" ", 2)
                full_path = raw_path.decode("utf-8")
            except (UnicodeDecodeError, ValueError) as exc:
                raise LoadoutError(
                    f"Git tree record is malformed for {source_path}: {exc}"
                ) from exc

            if not full_path.startswith(prefix):
                raise LoadoutError(f"Git tree path escapes source root: {full_path}")
            relative = full_path[len(prefix) :]
            path = PurePosixPath(relative)
            if not relative or path.is_absolute() or ".." in path.parts:
                raise LoadoutError(f"Git tree path is invalid: {full_path}")
            if raw_type != b"blob" or raw_mode not in (b"100644", b"100755"):
                raise LoadoutError(f"Git skill contains a link or unsupported entry: {full_path}")
            if relative in entries:
                raise LoadoutError(f"Git tree contains duplicate path: {full_path}")

            mode = 0o755 if raw_mode == b"100755" else 0o644
            entries[relative] = GitFile(
                mode=mode,
                data=self._bytes(["cat-file", "blob", raw_object.decode("ascii")]),
            )

        if len(entries) == 1:
            raise LoadoutError(f"Git source path is empty: {source_path}")

        for relative in tuple(entries):
            parent = PurePosixPath(relative).parent
            while parent.as_posix() not in ("", "."):
                key = parent.as_posix()
                existing = entries.get(key)
                if existing is not None and not isinstance(existing, GitDirectory):
                    raise LoadoutError(f"Git tree parent is not a directory: {key}")
                entries.setdefault(key, GitDirectory(mode=0o755))
                parent = parent.parent

        return GitTree(entries)

    def _bytes(self, arguments: list[str]) -> bytes:
        try:
            completed = subprocess.run(
                ["git", "--no-replace-objects", *arguments],
                cwd=self.root,
                check=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
            )
        except OSError as exc:
            raise LoadoutError(f"cannot inspect source repository {self.root}: {exc}") from exc

        if completed.returncode:
            detail = completed.stderr.decode(errors="replace").strip()
            raise LoadoutError(f"cannot inspect source repository {self.root}: {detail}")
        return completed.stdout

    def _text(self, arguments: list[str]) -> str:
        return self._bytes(arguments).decode(errors="replace").strip()


class SkillSources:
    def __init__(self, paths: LoadoutPaths, catalog: Catalog, evidence: Evidence) -> None:
        self._catalog = catalog
        self._evidence = evidence
        self._providers: dict[str, SkillSource] = {}

        for name, provider in evidence.providers.items():
            if isinstance(provider, OwnedProvider):
                self._providers[name] = OwnedSource(paths.owned)
            elif isinstance(provider, GitProvider):
                self._providers[name] = GitSource(provider, paths.sources / provider.checkout)
            else:
                raise AssertionError(f"unsupported provider type: {type(provider)!r}")

    def validate(self) -> None:
        self._validate_providers()
        for skill in self._catalog.skills.values():
            source = self._source(skill)
            source.validate(skill, self._evidence.skills[skill.name])

    def hashes(self) -> SkillHashReport:
        self._validate_providers()
        hashes = {
            skill.name: self._source(skill).tree_sha256(skill, self._evidence.skills[skill.name])
            for skill in self._catalog.skills.values()
        }
        return SkillHashReport(TREE_HASH_VERSION, hashes)

    def stage(self, skill: Skill, destination: Path) -> None:
        source = self._source(skill)
        source.stage(skill, self._evidence.skills[skill.name], destination)

    def _validate_providers(self) -> None:
        for source in self._providers.values():
            if isinstance(source, GitSource):
                source.validate_provider()

    def _source(self, skill: Skill) -> SkillSource:
        try:
            return self._providers[skill.provider]
        except KeyError as exc:
            raise LoadoutError(f"skill {skill.name} references unknown provider") from exc


def frontmatter_name(root: Path) -> str:
    path = root / "SKILL.md"
    return _frontmatter_name_bytes(read_bytes(path, str(path)), str(path))


def _frontmatter_name_bytes(data: bytes, description: str) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise LoadoutError(f"{description} is not UTF-8: {exc}") from exc

    lines = text[:65536].splitlines()
    if not lines or lines[0] != "---":
        raise LoadoutError(f"{description} lacks frontmatter")
    try:
        stop = lines.index("---", 1)
    except ValueError as exc:
        raise LoadoutError(f"{description} frontmatter is unterminated") from exc

    names = [line[5:].strip() for line in lines[1:stop] if line.startswith("name:")]
    if len(names) != 1:
        raise LoadoutError(f"{description} has no single clean name")

    if not NAME_PATTERN.fullmatch(names[0]):
        raise LoadoutError(f"{description} has no single clean name")
    return names[0]
