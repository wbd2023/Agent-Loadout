"""
Hardened bare-mirror Git cache and commit-object Skill streaming without checkouts.
"""

import hashlib
import os
import subprocess
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import IO, Final

from ..core.errors import ErrorCode, LoadoutError
from ..core.integrity import TREE_HASH_VERSION, DirectoryHashConsumer, file_node_digest
from ..core.metadata import SkillMetadataConsumer
from ..core.model import GitPolicy, TreeIdentity, is_clean_name
from ..core.path_syntax import parse_relative
from ..core.paths import ResolvedPaths
from ..core.records import record_id
from ..storage.filesystem import ensure_directory

_REPO_CACHE_DOMAIN = b"agent-loadout-git-cache-v1"
_GIT_REVISION_WIDTH: Final = 40
_HEX_CHARS = frozenset("0123456789abcdef")
_STREAM_CHUNK_BYTES = 64 * 1024
_DIR_MODE = 0o755
_FILE_MODES: Final[dict[str, int]] = {"100644": 0o644, "100755": 0o755}
_WRITE_NEW_FLAGS = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC

_GIT_HARDENING_FLAGS: Final = (
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "protocol.file.allow=never",
    "-c",
    "protocol.ext.allow=never",
    "-c",
    "submodule.recurse=false",
    "-c",
    "core.symlinks=false",
)
_FORWARDED_ENV_KEYS: Final = (
    "PATH",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "HTTPS_PROXY",
    "https_proxy",
    "NO_PROXY",
    "no_proxy",
)

_INVALID_REVISION = "expected 40-character lowercase hex Git commit revision"
_INVALID_RELATIVE_PATH = "expected normalised relative Skill path"
_INVALID_NAME = "SKILL.md must declare a clean Skill name"
_INVALID_CACHE = "cannot inspect cached Git revision {revision}: {cause}"
_GIT_NOT_AVAILABLE = "git executable is not available: {cause}"
_GIT_CACHE_IO_ERROR = "cannot prepare Git cache directory: {cause}"
_GIT_FETCH_FAILED = "cannot fetch commit {revision} from {repository}: {cause}"
_GIT_LS_REMOTE_FAILED = "cannot query remote HEAD for {repository}: {cause}"
_GIT_HEAD_UNAVAILABLE = "remote repository {repository} did not advertise a HEAD commit"
_COMMIT_NOT_FOUND = "Git revision {revision} is not a commit in cache"
_TREE_NOT_FOUND = "Skill path {path!a} is not a directory in commit {revision}"
_GIT_LS_TREE_FAILED = "cannot read Git tree {spec!a}: {cause}"
_MALFORMED_LS_TREE = "malformed git ls-tree output"
_UNSAFE_GIT_ENTRY = "Git Skill tree contains an unsupported entry {path!a} (mode {mode}, {kind})"
_NON_UTF8_GIT_PATH = "Git Skill tree contains a non-UTF-8 entry path"
_DUPLICATE_GIT_PATH = "Git Skill tree contains duplicate path {path!a}"
_GIT_BATCH_FAILED = "cannot stream Git blob objects: {cause}"
_GIT_OBJECT_MISMATCH = "Git object {oid} did not stream as expected blob"
_SKILL_NOT_UTF8 = "SKILL.md is not UTF-8: {cause}"
_EXTRACT_IO_ERROR = "cannot extract Git Skill to destination: {cause}"


@dataclass(frozen=True, slots=True)
class GitSkill:
    """
    One verified candidate in an upstream snapshot. Names need not be unique within a Provider.
    """

    name: str
    path: str
    tree: TreeIdentity


@dataclass(frozen=True, slots=True)
class _BlobEntry:
    rel_path: str
    mode: int
    oid: str


type _TreeNode = dict[str, bytes | _TreeNode]


def repo_cache_path(paths: ResolvedPaths, repository: str) -> Path:
    """
    Return the stable bare-mirror cache directory path for one canonical HTTPS repository.
    """
    repo_hash = record_id(_REPO_CACHE_DOMAIN, repository.encode("utf-8"))
    return paths.git_cache_dir / f"{repo_hash}.git"


def path_within_skill_roots(relative_path: str, skill_roots: Sequence[str]) -> bool:
    """
    Check whether a normalised relative Skill path falls inside configured skill_roots.
    """
    return any(
        root == "." or relative_path == root or relative_path.startswith(root + "/")
        for root in skill_roots
    )


def build_hardened_git_env() -> dict[str, str]:
    """
    Build a minimal subprocess environment disabling hooks, global config, and non-HTTPS.
    """
    env = {key: os.environ[key] for key in _FORWARDED_ENV_KEYS if key in os.environ}
    env.setdefault("PATH", "/usr/bin:/bin")
    env["HOME"] = "/nonexistent"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ALLOW_PROTOCOL"] = "https"
    env["GIT_ASKPASS"] = ""
    env["GIT_NO_LAZY_FETCH"] = "1"
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    return env


def resolve_remote_head(repository: str, *, diagnostic_path: str = "git") -> str | LoadoutError:
    """
    Query the remote repository's HEAD over hardened HTTPS without discovering a local repo.
    """
    # Let Git change directory after executable lookup, without rewriting the caller's PATH.
    result = _run_git(
        ("-C", "/", "--git-dir=/dev/null", "ls-remote", repository, "HEAD"), diagnostic_path
    )
    if isinstance(result, LoadoutError):
        return result
    if result.returncode != 0:
        cause = result.stderr.decode("utf-8", "replace").strip() or f"exit {result.returncode}"
        return LoadoutError(
            ErrorCode.IO_FAILURE,
            diagnostic_path,
            _GIT_LS_REMOTE_FAILED.format(repository=repository, cause=cause),
        )

    for line in result.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split("\t")
        if len(parts) == 2 and parts[1] == "HEAD" and _is_commit_sha(parts[0]):
            return parts[0]

    return LoadoutError(
        ErrorCode.SOURCE_MISMATCH,
        diagnostic_path,
        _GIT_HEAD_UNAVAILABLE.format(repository=repository),
    )


def ensure_commit(
    paths: ResolvedPaths,
    repository: str,
    revision: str,
    *,
    diagnostic_path: str = "git",
) -> Path | LoadoutError:
    """
    Ensure revision exists as a commit object inside the bare mirror cache.

    Uses the existing local bare cache offline when revision is already present; otherwise
    initialises the bare cache and fetches strictly over HTTPS with hooks disabled.
    """
    if not _is_commit_sha(revision):
        return LoadoutError(ErrorCode.INVALID_POLICY, diagnostic_path, _INVALID_REVISION)

    cache_dir = repo_cache_path(paths, repository)
    if cache_dir.is_dir() and _has_commit(cache_dir, revision):
        return cache_dir

    try:
        ensure_directory(paths.git_cache_dir, mode=0o700)
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, str(paths.git_cache_dir), _GIT_CACHE_IO_ERROR.format(cause=exc)
        )

    return _acquire_commit(cache_dir, repository, revision, diagnostic_path)


def inspect_upstream(
    paths: ResolvedPaths,
    policy: GitPolicy,
    revision: str,
    *,
    fetch: bool,
    diagnostic_path: str,
) -> tuple[GitSkill, ...] | None | LoadoutError:
    """
    Inspect the advertised commit without preparing or retaining it. None means not cached.
    """
    if not _is_commit_sha(revision):
        return LoadoutError(ErrorCode.INVALID_POLICY, diagnostic_path, _INVALID_REVISION)

    cache = repo_cache_path(paths, policy.repository)
    try:
        available = _cached_commit(cache, revision, diagnostic_path)
        if isinstance(available, LoadoutError):
            return available
        if available:
            return _inventory(cache, revision, policy, diagnostic_path)

        if not fetch:
            return None

        with TemporaryDirectory(prefix="agent-loadout-check-") as scratch:
            mirror = _acquire_commit(
                Path(scratch) / "source.git", policy.repository, revision, diagnostic_path
            )
            if isinstance(mirror, LoadoutError):
                return mirror
            return _inventory(mirror, revision, policy, diagnostic_path)
    except OSError as exc:
        return LoadoutError(ErrorCode.IO_FAILURE, diagnostic_path, str(exc))


def scan_git_skills(
    cache_dir: Path,
    revision: str,
    skill_roots: Sequence[str],
    *,
    diagnostic_path: str,
) -> tuple[str, ...] | LoadoutError:
    """
    Discover candidate Skill relative paths containing SKILL.md within skill_roots.
    """
    if not _is_commit_sha(revision):
        return LoadoutError(ErrorCode.INVALID_POLICY, diagnostic_path, _INVALID_REVISION)
    if not _has_commit(cache_dir, revision):
        return LoadoutError(
            ErrorCode.SOURCE_MISMATCH,
            diagnostic_path,
            _COMMIT_NOT_FOUND.format(revision=revision),
        )

    result = _run_git(
        ("--git-dir", str(cache_dir), "ls-tree", "-r", "-t", "-z", f"{revision}^{{tree}}"),
        diagnostic_path,
    )
    if isinstance(result, LoadoutError):
        return result
    if result.returncode != 0:
        cause = result.stderr.decode("utf-8", "replace").strip() or f"exit {result.returncode}"
        return LoadoutError(
            ErrorCode.IO_FAILURE,
            diagnostic_path,
            _GIT_LS_TREE_FAILED.format(spec=revision, cause=cause),
        )

    # Filter on raw path components: unrelated repository files need not be UTF-8.
    prefixes = tuple(b"" if root == "." else root.encode("utf-8") + b"/" for root in skill_roots)
    found: set[str] = set()
    for raw_record in result.stdout.split(b"\x00"):
        if not raw_record:
            continue
        _, separator, raw_path = raw_record.partition(b"\t")
        if not separator:
            return LoadoutError(ErrorCode.IO_FAILURE, diagnostic_path, _MALFORMED_LS_TREE)
        if raw_path.rpartition(b"/")[2] != b"SKILL.md":
            continue
        if not raw_path.startswith(prefixes):
            continue

        parsed = _parse_ls_tree_line(raw_record, diagnostic_path)
        if isinstance(parsed, LoadoutError):
            return parsed
        mode, kind, _, rel_path = parsed
        candidate = rel_path.rpartition("/")[0] or "."
        if kind != "blob" or mode not in _FILE_MODES or parse_relative(candidate) is None:
            return LoadoutError(
                ErrorCode.UNSAFE_TREE,
                diagnostic_path,
                _UNSAFE_GIT_ENTRY.format(path=rel_path, mode=mode, kind=kind),
            )
        found.add(candidate)

    return tuple(sorted(found))


def observe_git_skill(
    cache_dir: Path,
    revision: str,
    relative_path: str,
    *,
    diagnostic_path: str,
) -> tuple[str, TreeIdentity] | LoadoutError:
    """
    Stream a Git Skill tree straight from objects to compute tree-hash v3 and SKILL.md name.
    """
    return _stream_git_skill(
        cache_dir, revision, relative_path, destination=None, diagnostic_path=diagnostic_path
    )


def extract_git_skill(
    cache_dir: Path,
    revision: str,
    relative_path: str,
    destination: Path,
    *,
    diagnostic_path: str,
) -> tuple[str, TreeIdentity] | LoadoutError:
    """
    Stream a Git Skill tree into destination while computing tree-hash v3 and SKILL.md name.
    """
    return _stream_git_skill(
        cache_dir, revision, relative_path, destination=destination, diagnostic_path=diagnostic_path
    )


def _inventory(
    cache: Path, revision: str, policy: GitPolicy, diagnostic_path: str
) -> tuple[GitSkill, ...] | LoadoutError:
    discovered = scan_git_skills(
        cache, revision, policy.skill_roots, diagnostic_path=diagnostic_path
    )
    if isinstance(discovered, LoadoutError):
        return discovered

    skills: list[GitSkill] = []
    for path in discovered:
        observed = observe_git_skill(cache, revision, path, diagnostic_path=path)
        if isinstance(observed, LoadoutError):
            return observed
        name, tree = observed
        if not is_clean_name(name):
            return LoadoutError(ErrorCode.SOURCE_MISMATCH, path, _INVALID_NAME)
        skills.append(GitSkill(name, path, tree))

    return tuple(skills)


def _cached_commit(cache: Path, revision: str, diagnostic_path: str) -> bool | LoadoutError:
    """
    Batch mode distinguishes a missing object from a failed lookup and a non-commit object.
    """
    try:
        cache.stat()
    except FileNotFoundError:
        return False

    result = _run_git(
        ("--git-dir", str(cache), "cat-file", "--batch-check=%(objecttype)"),
        diagnostic_path,
        data=f"{revision}\n".encode("ascii"),
    )
    if isinstance(result, LoadoutError):
        return result

    if result.returncode or result.stderr:
        cause = result.stderr.decode("utf-8", "replace").strip() or f"exit {result.returncode}"
        return LoadoutError(
            ErrorCode.IO_FAILURE,
            diagnostic_path,
            _INVALID_CACHE.format(revision=revision, cause=cause),
        )
    if result.stdout == f"{revision} missing\n".encode("ascii"):
        return False
    if result.stdout != b"commit\n":
        return LoadoutError(
            ErrorCode.SOURCE_MISMATCH, diagnostic_path, _COMMIT_NOT_FOUND.format(revision=revision)
        )
    return True


def _stream_git_skill(
    cache_dir: Path,
    revision: str,
    relative_path: str,
    *,
    destination: Path | None,
    diagnostic_path: str,
) -> tuple[str, TreeIdentity] | LoadoutError:
    if not _is_commit_sha(revision):
        return LoadoutError(ErrorCode.INVALID_POLICY, diagnostic_path, _INVALID_REVISION)

    parsed_rel = parse_relative(relative_path)
    if parsed_rel is None:
        return LoadoutError(ErrorCode.UNSAFE_TREE, diagnostic_path, _INVALID_RELATIVE_PATH)

    if not _has_commit(cache_dir, revision):
        return LoadoutError(
            ErrorCode.SOURCE_MISMATCH,
            diagnostic_path,
            _COMMIT_NOT_FOUND.format(revision=revision),
        )

    tree_spec = _verify_tree_path(cache_dir, revision, parsed_rel.parts, diagnostic_path)
    if isinstance(tree_spec, LoadoutError):
        return tree_spec

    entries = _list_skill_blobs(cache_dir, tree_spec, diagnostic_path)
    if isinstance(entries, LoadoutError):
        return entries

    if destination is not None:
        try:
            ensure_directory(destination, mode=_DIR_MODE)
            os.chmod(destination, _DIR_MODE)
        except OSError as exc:
            return LoadoutError(
                ErrorCode.IO_FAILURE, diagnostic_path, _EXTRACT_IO_ERROR.format(cause=exc)
            )

    metadata = SkillMetadataConsumer()
    digests = _read_blobs_and_hash(cache_dir, entries, metadata, destination, diagnostic_path)
    if isinstance(digests, LoadoutError):
        return digests

    root_digest = _hash_directory_tree(digests)
    try:
        declared_name = metadata.parse_name()
    except ValueError as exc:
        return LoadoutError(ErrorCode.SOURCE_MISMATCH, diagnostic_path, str(exc))

    return declared_name, TreeIdentity(TREE_HASH_VERSION, root_digest.hex())


def _verify_tree_path(
    cache_dir: Path, revision: str, parts: tuple[str, ...], diagnostic_path: str
) -> str | LoadoutError:
    if not parts:
        return f"{revision}^{{tree}}"

    prefix_parts: list[str] = []
    for part in parts:
        prefix_parts.append(part)
        spec = f"{revision}:{'/'.join(prefix_parts)}"
        if not _object_is_type(cache_dir, spec, b"tree"):
            return LoadoutError(
                ErrorCode.SOURCE_MISMATCH,
                diagnostic_path,
                _TREE_NOT_FOUND.format(path="/".join(parts), revision=revision[:12]),
            )

    return f"{revision}:{'/'.join(parts)}"


def _list_skill_blobs(
    cache_dir: Path, tree_spec: str, diagnostic_path: str
) -> tuple[_BlobEntry, ...] | LoadoutError:
    result = _run_git(
        ("--git-dir", str(cache_dir), "ls-tree", "-r", "-z", tree_spec),
        diagnostic_path,
    )
    if isinstance(result, LoadoutError):
        return result
    if result.returncode != 0:
        cause = result.stderr.decode("utf-8", "replace").strip() or f"exit {result.returncode}"
        return LoadoutError(
            ErrorCode.IO_FAILURE,
            diagnostic_path,
            _GIT_LS_TREE_FAILED.format(spec=tree_spec, cause=cause),
        )

    entries: list[_BlobEntry] = []
    seen_paths: set[str] = set()
    for raw_record in result.stdout.split(b"\x00"):
        if not raw_record:
            continue
        parsed = _parse_ls_tree_line(raw_record, diagnostic_path)
        if isinstance(parsed, LoadoutError):
            return parsed
        mode, kind, oid, rel_path = parsed

        posix_mode = _FILE_MODES.get(mode)
        if kind != "blob" or posix_mode is None:
            return LoadoutError(
                ErrorCode.UNSAFE_TREE,
                diagnostic_path,
                _UNSAFE_GIT_ENTRY.format(path=rel_path, mode=mode, kind=kind),
            )

        if parse_relative(rel_path) is None or rel_path == ".":
            return LoadoutError(
                ErrorCode.UNSAFE_TREE,
                diagnostic_path,
                _UNSAFE_GIT_ENTRY.format(path=rel_path, mode=mode, kind=kind),
            )
        if rel_path in seen_paths:
            return LoadoutError(
                ErrorCode.UNSAFE_TREE,
                diagnostic_path,
                _DUPLICATE_GIT_PATH.format(path=rel_path),
            )

        seen_paths.add(rel_path)
        entries.append(_BlobEntry(rel_path=rel_path, mode=posix_mode, oid=oid))

    return tuple(entries)


def _read_blobs_and_hash(
    cache_dir: Path,
    entries: tuple[_BlobEntry, ...],
    metadata: SkillMetadataConsumer,
    destination: Path | None,
    diagnostic_path: str,
) -> dict[str, bytes] | LoadoutError:
    if not entries:
        return {}

    cmd = ["git", *_GIT_HARDENING_FLAGS, "--git-dir", str(cache_dir), "cat-file", "--batch"]
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=build_hardened_git_env(),
        )
    except OSError as exc:
        return LoadoutError(
            ErrorCode.UNSUPPORTED_RUNTIME, "$", _GIT_NOT_AVAILABLE.format(cause=exc)
        )

    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    digests: dict[str, bytes] = {}
    created_dirs: set[Path] = set()
    try:
        for entry in entries:
            proc.stdin.write(f"{entry.oid}\n".encode("ascii"))
            proc.stdin.flush()

            header = proc.stdout.readline()
            size = _parse_batch_header(header, entry.oid, diagnostic_path)
            if isinstance(size, LoadoutError):
                return size

            file_digest = _consume_blob_stream(
                proc.stdout,
                size,
                entry,
                metadata,
                destination,
                created_dirs,
                diagnostic_path,
            )
            if isinstance(file_digest, LoadoutError):
                return file_digest

            trailer = proc.stdout.read(1)
            if trailer != b"\n":
                return LoadoutError(
                    ErrorCode.IO_FAILURE,
                    diagnostic_path,
                    _GIT_OBJECT_MISMATCH.format(oid=entry.oid),
                )
            digests[entry.rel_path] = file_digest

        proc.stdin.close()
        stderr = proc.stderr.read()
        code = proc.wait()
        if code != 0:
            cause = stderr.decode("utf-8", "replace").strip() or f"exit {code}"
            return LoadoutError(
                ErrorCode.IO_FAILURE, diagnostic_path, _GIT_BATCH_FAILED.format(cause=cause)
            )
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, diagnostic_path, _EXTRACT_IO_ERROR.format(cause=exc)
        )
    finally:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            with suppress(OSError):
                stream.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait()

    return digests


def _consume_blob_stream(
    stdout: IO[bytes],
    size: int,
    entry: _BlobEntry,
    metadata: SkillMetadataConsumer,
    destination: Path | None,
    created_dirs: set[Path],
    diagnostic_path: str,
) -> bytes | LoadoutError:
    hasher = hashlib.sha256()
    observe_meta = entry.rel_path == "SKILL.md"
    out_fd: int | None = None

    try:
        if destination is not None:
            out_fd = _open_extract_file(destination, entry.rel_path, entry.mode, created_dirs)

        remaining = size
        while remaining > 0:
            chunk = stdout.read(min(_STREAM_CHUNK_BYTES, remaining))
            if not chunk:
                return LoadoutError(
                    ErrorCode.IO_FAILURE,
                    diagnostic_path,
                    _GIT_OBJECT_MISMATCH.format(oid=entry.oid),
                )
            hasher.update(chunk)
            if observe_meta:
                try:
                    metadata.update(chunk)
                except UnicodeDecodeError as exc:
                    return LoadoutError(
                        ErrorCode.SOURCE_MISMATCH,
                        diagnostic_path,
                        _SKILL_NOT_UTF8.format(cause=exc),
                    )
            if out_fd is not None:
                _write_all(out_fd, chunk)
            remaining -= len(chunk)

        if observe_meta:
            try:
                metadata.finish()
            except UnicodeDecodeError as exc:
                return LoadoutError(
                    ErrorCode.SOURCE_MISMATCH,
                    diagnostic_path,
                    _SKILL_NOT_UTF8.format(cause=exc),
                )

        if out_fd is not None:
            os.fchmod(out_fd, entry.mode)
            os.fsync(out_fd)
    except OSError as exc:
        return LoadoutError(
            ErrorCode.IO_FAILURE, diagnostic_path, _EXTRACT_IO_ERROR.format(cause=exc)
        )
    finally:
        if out_fd is not None:
            os.close(out_fd)

    return file_node_digest(hasher.digest(), mode=entry.mode)


def _open_extract_file(destination: Path, rel_path: str, mode: int, created_dirs: set[Path]) -> int:
    target = destination / rel_path
    parent = target.parent
    if parent != destination and parent not in created_dirs:
        current = destination
        for part in Path(rel_path).parent.parts:
            current = current / part
            if current not in created_dirs:
                ensure_directory(current, mode=_DIR_MODE)
                os.chmod(current, _DIR_MODE)
                created_dirs.add(current)

    return os.open(target, _WRITE_NEW_FLAGS, mode)


def _hash_directory_tree(file_digests: dict[str, bytes]) -> bytes:
    root: _TreeNode = {}
    for rel_path, digest in file_digests.items():
        parts = rel_path.split("/")
        cursor = root
        for part in parts[:-1]:
            existing = cursor.get(part)
            if not isinstance(existing, dict):
                existing = {}
                cursor[part] = existing
            cursor = existing
        cursor[parts[-1]] = digest

    def hash_node(node: _TreeNode) -> bytes:
        consumer = DirectoryHashConsumer(_DIR_MODE)
        for name, value in node.items():
            if isinstance(value, bytes):
                consumer.add(name, value)
            else:
                consumer.add(name, hash_node(value))
        return consumer.finish()

    return hash_node(root)


def _parse_ls_tree_line(
    raw: bytes, diagnostic_path: str
) -> tuple[str, str, str, str] | LoadoutError:
    tab = raw.find(b"\t")
    if tab <= 0:
        return LoadoutError(ErrorCode.IO_FAILURE, diagnostic_path, _MALFORMED_LS_TREE)

    header = raw[:tab].decode("ascii", "replace").split(" ")
    if len(header) != 3:
        return LoadoutError(ErrorCode.IO_FAILURE, diagnostic_path, _MALFORMED_LS_TREE)

    try:
        rel_path = raw[tab + 1 :].decode("utf-8")
    except UnicodeDecodeError:
        return LoadoutError(ErrorCode.UNSAFE_TREE, diagnostic_path, _NON_UTF8_GIT_PATH)

    return header[0], header[1], header[2], rel_path


def _parse_batch_header(
    header: bytes, expected_oid: str, diagnostic_path: str
) -> int | LoadoutError:
    parts = header.decode("ascii", "replace").strip().split(" ")
    if len(parts) != 3 or parts[0] != expected_oid or parts[1] != "blob":
        return LoadoutError(
            ErrorCode.IO_FAILURE, diagnostic_path, _GIT_OBJECT_MISMATCH.format(oid=expected_oid)
        )
    try:
        size = int(parts[2])
    except ValueError:
        return LoadoutError(
            ErrorCode.IO_FAILURE, diagnostic_path, _GIT_OBJECT_MISMATCH.format(oid=expected_oid)
        )
    if size < 0:
        return LoadoutError(
            ErrorCode.IO_FAILURE, diagnostic_path, _GIT_OBJECT_MISMATCH.format(oid=expected_oid)
        )
    return size


def _acquire_commit(
    cache_dir: Path, repository: str, revision: str, diagnostic_path: str
) -> Path | LoadoutError:
    if not cache_dir.exists():
        init = _run_git(("init", "--bare", "--quiet", str(cache_dir)), diagnostic_path)
        if isinstance(init, LoadoutError):
            return init
        if init.returncode != 0:
            cause = init.stderr.decode("utf-8", "replace").strip() or f"exit {init.returncode}"
            return LoadoutError(
                ErrorCode.IO_FAILURE,
                diagnostic_path,
                _GIT_FETCH_FAILED.format(revision=revision, repository=repository, cause=cause),
            )

    fetched = _fetch_commit(cache_dir, repository, revision, diagnostic_path)
    if isinstance(fetched, LoadoutError):
        return fetched

    if not _has_commit(cache_dir, revision):
        return LoadoutError(
            ErrorCode.SOURCE_MISMATCH,
            diagnostic_path,
            _COMMIT_NOT_FOUND.format(revision=revision),
        )

    return cache_dir


def _fetch_commit(
    cache_dir: Path, repository: str, revision: str, diagnostic_path: str
) -> None | LoadoutError:
    shallow = _run_git(
        ("--git-dir", str(cache_dir), "fetch", "--no-tags", "--depth=1", repository, revision),
        diagnostic_path,
    )
    if isinstance(shallow, LoadoutError):
        return shallow
    if shallow.returncode == 0 and _has_commit(cache_dir, revision):
        return None

    full = _run_git(
        ("--git-dir", str(cache_dir), "fetch", "--no-tags", repository),
        diagnostic_path,
    )
    if isinstance(full, LoadoutError):
        return full
    if full.returncode != 0:
        cause = full.stderr.decode("utf-8", "replace").strip() or f"exit {full.returncode}"
        return LoadoutError(
            ErrorCode.IO_FAILURE,
            diagnostic_path,
            _GIT_FETCH_FAILED.format(revision=revision, repository=repository, cause=cause),
        )
    return None


def _has_commit(cache_dir: Path, revision: str) -> bool:
    return _object_is_type(cache_dir, revision, b"commit")


def _object_is_type(cache_dir: Path, spec: str, expected: bytes) -> bool:
    result = _run_git(("--git-dir", str(cache_dir), "cat-file", "-t", spec), "git")
    if isinstance(result, LoadoutError):
        return False
    return result.returncode == 0 and result.stdout.strip() == expected


def _run_git(
    args: tuple[str, ...], diagnostic_path: str, *, data: bytes | None = None
) -> subprocess.CompletedProcess[bytes] | LoadoutError:
    cmd = ["git", *_GIT_HARDENING_FLAGS, *args]
    try:
        return subprocess.run(
            cmd, input=data, capture_output=True, check=False, env=build_hardened_git_env()
        )
    except OSError as exc:
        return LoadoutError(
            ErrorCode.UNSUPPORTED_RUNTIME, diagnostic_path, _GIT_NOT_AVAILABLE.format(cause=exc)
        )


def _is_commit_sha(value: str) -> bool:
    return len(value) == _GIT_REVISION_WIDTH and all(ch in _HEX_CHARS for ch in value)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    written = 0
    while written < len(view):
        written += os.write(fd, view[written:])
