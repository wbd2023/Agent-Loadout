"""Pure parsing, serialization, and lookup for review authority version 1."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from .errors import ErrorCode, LoadoutError
from .model import (
    Approval,
    ApprovalBasis,
    ResolvedDirectoryProvenance,
    ResolvedGitProvenance,
    ResolvedProvenance,
    ReviewAuthority,
    Revocation,
    VersionedTreeIdentity,
)
from .records import (
    approval_id,
    canonical_json_bytes,
    canonical_utc_timestamp,
    normalize_absolute_posix_path,
    normalize_https_repository,
    normalize_relative_posix_path,
    parse_utc_timestamp,
    require_array,
    require_clean_name,
    require_integer,
    require_object,
    require_sha256,
    require_string,
    revocation_id,
    strict_json_loads,
)

_SCHEMA_VERSION = 1


def _invalid(path: str, expected: str) -> LoadoutError:
    return LoadoutError(ErrorCode.invalid_value, {"path": path, "expected": expected})


def _canonical_timestamp(value: object, *, path: str) -> datetime:
    timestamp = parse_utc_timestamp(value, path=path)
    if canonical_utc_timestamp(timestamp) != value:
        raise _invalid(path, "canonical UTC timestamp")
    return timestamp


def _require_relative_path(value: object, *, path: str) -> str:
    return normalize_relative_posix_path(value, path=path)


def _require_absolute_path(value: object, *, path: str) -> str:
    return normalize_absolute_posix_path(value, path=path)


def _require_repository(value: object, *, path: str) -> str:
    repository = require_string(value, path=path)
    normalized = normalize_https_repository(repository, path=path)
    if repository != normalized:
        raise _invalid(path, "canonical credential-free HTTPS repository URL")
    return normalized


def _tree_from_json(value: object, *, path: str) -> VersionedTreeIdentity:
    tree = require_object(
        value,
        required=frozenset({"tree_hash_version", "tree_sha256"}),
        path=path,
    )
    version = require_integer(tree["tree_hash_version"], path=f"{path}.tree_hash_version")
    if version != 2:
        raise LoadoutError(
            ErrorCode.unsupported_version, {"path": f"{path}.tree_hash_version", "version": version}
        )
    return VersionedTreeIdentity(
        tree_hash_version=version,
        tree_sha256=require_sha256(tree["tree_sha256"], path=f"{path}.tree_sha256"),
    )


def _tree_to_json(tree: VersionedTreeIdentity) -> dict[str, object]:
    if tree.tree_hash_version != 2:
        raise LoadoutError(
            ErrorCode.unsupported_version,
            {"path": "tree_hash_version", "version": tree.tree_hash_version},
        )
    return {
        "tree_hash_version": tree.tree_hash_version,
        "tree_sha256": require_sha256(tree.tree_sha256),
    }


def _provenance_from_json(value: object, *, path: str) -> ResolvedProvenance:
    provenance = require_object(
        value,
        required=frozenset({"kind", "path"}),
        optional=frozenset({"root", "repository", "revision"}),
        path=path,
    )
    kind = require_string(provenance["kind"], path=f"{path}.kind")
    skill_path = _require_relative_path(provenance["path"], path=f"{path}.path")
    if kind == "directory":
        require_object(value, required=frozenset({"kind", "root", "path"}), path=path)
        return ResolvedDirectoryProvenance(
            root=_require_absolute_path(provenance["root"], path=f"{path}.root"),
            path=skill_path,
        )
    if kind == "git":
        require_object(
            value, required=frozenset({"kind", "repository", "revision", "path"}), path=path
        )
        from .records import require_git_revision

        return ResolvedGitProvenance(
            repository=_require_repository(provenance["repository"], path=f"{path}.repository"),
            revision=require_git_revision(provenance["revision"], path=f"{path}.revision"),
            path=skill_path,
        )
    raise _invalid(f"{path}.kind", "directory or git")


def _provenance_to_json(provenance: ResolvedProvenance) -> dict[str, object]:
    if isinstance(provenance, ResolvedDirectoryProvenance):
        return {
            "kind": "directory",
            "root": _require_absolute_path(provenance.root, path="provenance.root"),
            "path": _require_relative_path(provenance.path, path="provenance.path"),
        }
    if isinstance(provenance, ResolvedGitProvenance):
        from .records import require_git_revision

        return {
            "kind": "git",
            "repository": normalize_https_repository(
                provenance.repository, path="provenance.repository"
            ),
            "revision": require_git_revision(provenance.revision, path="provenance.revision"),
            "path": _require_relative_path(provenance.path, path="provenance.path"),
        }
    raise _invalid("provenance", "resolved directory or git provenance")


def approval_to_json(approval: Approval) -> dict[str, object]:
    """Return an approval's canonical, ID-bearing JSON body."""
    body: dict[str, object] = {
        "name": require_clean_name(approval.name, path="name"),
        "provider": require_clean_name(approval.provider, path="provider"),
        "tree": _tree_to_json(approval.tree),
        "provenance": _provenance_to_json(approval.provenance),
        "basis": approval.basis.value,
        "recorded_at": canonical_utc_timestamp(approval.recorded_at),
    }
    if approval.basis is ApprovalBasis.assisted_review:
        if approval.preparation_id is None or approval.baseline_import_id is not None:
            raise _invalid("approval", "assisted review with preparation_id only")
        body["preparation_id"] = require_sha256(approval.preparation_id, path="preparation_id")
    elif approval.basis is ApprovalBasis.baseline_import:
        if approval.baseline_import_id is None or approval.preparation_id is not None:
            raise _invalid("approval", "baseline import with baseline_import_id only")
        body["baseline_import_id"] = require_sha256(
            approval.baseline_import_id, path="baseline_import_id"
        )
    elif approval.basis is ApprovalBasis.owned_review:
        if approval.preparation_id is not None or approval.baseline_import_id is not None:
            raise _invalid("approval", "owned review without external record ID")
    else:
        raise _invalid("basis", "supported approval basis")
    return body


def approval_from_json(value: object, *, path: str = "$") -> Approval:
    """Parse one immutable approval fact, rejecting absent or extra basis evidence."""
    approval = require_object(
        value,
        required=frozenset({"name", "provider", "tree", "provenance", "basis", "recorded_at"}),
        optional=frozenset({"preparation_id", "baseline_import_id"}),
        path=path,
    )
    basis_text = require_string(approval["basis"], path=f"{path}.basis")
    try:
        basis = ApprovalBasis(basis_text)
    except ValueError as error:
        raise _invalid(f"{path}.basis", "supported approval basis") from error
    has_preparation_id = "preparation_id" in approval
    has_baseline_import_id = "baseline_import_id" in approval
    if basis is ApprovalBasis.assisted_review:
        if not has_preparation_id or has_baseline_import_id:
            raise _invalid(path, "assisted review with preparation_id only")
        parsed_preparation_id = require_sha256(
            approval["preparation_id"], path=f"{path}.preparation_id"
        )
        parsed_baseline_import_id = None
    elif basis is ApprovalBasis.baseline_import:
        if not has_baseline_import_id or has_preparation_id:
            raise _invalid(path, "baseline import with baseline_import_id only")
        parsed_preparation_id = None
        parsed_baseline_import_id = require_sha256(
            approval["baseline_import_id"], path=f"{path}.baseline_import_id"
        )
    else:
        if has_preparation_id or has_baseline_import_id:
            raise _invalid(path, "owned review without external record ID")
        parsed_preparation_id = None
        parsed_baseline_import_id = None
    return Approval(
        name=require_clean_name(approval["name"], path=f"{path}.name"),
        provider=require_clean_name(approval["provider"], path=f"{path}.provider"),
        tree=_tree_from_json(approval["tree"], path=f"{path}.tree"),
        provenance=_provenance_from_json(approval["provenance"], path=f"{path}.provenance"),
        basis=basis,
        recorded_at=_canonical_timestamp(approval["recorded_at"], path=f"{path}.recorded_at"),
        preparation_id=parsed_preparation_id,
        baseline_import_id=parsed_baseline_import_id,
    )


def revocation_to_json(revocation: Revocation) -> dict[str, object]:
    """Return a revocation's canonical, ID-bearing JSON body."""
    reason = require_string(revocation.reason, path="reason")
    if not reason.strip():
        raise _invalid("reason", "nonempty reason")
    return {
        "tree": _tree_to_json(revocation.tree),
        "reason": reason,
        "recorded_at": canonical_utc_timestamp(revocation.recorded_at),
    }


def revocation_from_json(value: object, *, path: str = "$") -> Revocation:
    """Parse one immutable sticky tree revocation."""
    revocation = require_object(
        value, required=frozenset({"tree", "reason", "recorded_at"}), path=path
    )
    reason = require_string(revocation["reason"], path=f"{path}.reason")
    if not reason.strip():
        raise _invalid(f"{path}.reason", "nonempty reason")
    return Revocation(
        tree=_tree_from_json(revocation["tree"], path=f"{path}.tree"),
        reason=reason,
        recorded_at=_canonical_timestamp(revocation["recorded_at"], path=f"{path}.recorded_at"),
    )


def parse_review_authority(data: bytes | str) -> ReviewAuthority:
    """Strictly parse the complete version-1 review authority document."""
    document = require_object(
        strict_json_loads(data),
        required=frozenset({"schema_version", "approvals", "revocations"}),
    )
    schema_version = require_integer(document["schema_version"], path="$.schema_version")
    if schema_version != _SCHEMA_VERSION:
        raise LoadoutError(
            ErrorCode.unsupported_version, {"path": "$.schema_version", "version": schema_version}
        )
    approvals = tuple(
        approval_from_json(value, path=f"$.approvals[{index}]")
        for index, value in enumerate(require_array(document["approvals"], path="$.approvals"))
    )
    revocations = tuple(
        revocation_from_json(value, path=f"$.revocations[{index}]")
        for index, value in enumerate(require_array(document["revocations"], path="$.revocations"))
    )
    _require_unique_approvals(approvals)
    _require_unique_revocations(revocations)
    return ReviewAuthority(
        schema_version=schema_version, approvals=approvals, revocations=revocations
    )


def review_authority_to_json(authority: ReviewAuthority) -> dict[str, object]:
    """Return the canonical JSON value for complete review authority."""
    schema_version = require_integer(authority.schema_version, path="schema_version")
    if schema_version != _SCHEMA_VERSION:
        raise LoadoutError(
            ErrorCode.unsupported_version, {"path": "schema_version", "version": schema_version}
        )
    _require_unique_approvals(authority.approvals)
    _require_unique_revocations(authority.revocations)
    return {
        "schema_version": _SCHEMA_VERSION,
        "approvals": [approval_to_json(approval) for approval in authority.approvals],
        "revocations": [revocation_to_json(revocation) for revocation in authority.revocations],
    }


def serialize_review_authority(authority: ReviewAuthority) -> bytes:
    """Serialize review authority as canonical JSON with its required trailing newline."""
    return canonical_json_bytes(review_authority_to_json(authority))


def _require_unique_approvals(approvals: Iterable[Approval]) -> None:
    seen: set[str] = set()
    for approval in approvals:
        identifier = approval_id(approval_to_json(approval))
        if identifier in seen:
            raise _invalid("approvals", "unique approval records")
        seen.add(identifier)


def _require_unique_revocations(revocations: Iterable[Revocation]) -> None:
    seen: set[str] = set()
    for revocation in revocations:
        identifier = revocation_id(revocation_to_json(revocation))
        if identifier in seen:
            raise _invalid("revocations", "unique revocation records")
        seen.add(identifier)


def add_approval(authority: ReviewAuthority, approval: Approval) -> ReviewAuthority:
    """Append one unique approval fact without interpreting unrelated authority."""
    _require_unique_approvals((*authority.approvals, approval))
    return ReviewAuthority(
        authority.schema_version, (*authority.approvals, approval), authority.revocations
    )


def add_revocation(authority: ReviewAuthority, revocation: Revocation) -> ReviewAuthority:
    """Append one unique sticky revocation fact."""
    _require_unique_revocations((*authority.revocations, revocation))
    return ReviewAuthority(
        authority.schema_version, authority.approvals, (*authority.revocations, revocation)
    )


def is_revoked(authority: ReviewAuthority, tree: VersionedTreeIdentity) -> bool:
    """Return whether any record revokes this exact versioned tree globally."""
    return any(revocation.tree == tree for revocation in authority.revocations)


def find_approval(
    authority: ReviewAuthority,
    *,
    name: str,
    provider: str,
    tree: VersionedTreeIdentity,
    provenance: ResolvedProvenance,
) -> Approval | None:
    """Find a relevant approval, irrespective of unrelated review facts."""
    for approval in authority.approvals:
        if (
            approval.name == name
            and approval.provider == provider
            and approval.tree == tree
            and approval.provenance == provenance
        ):
            return approval
    return None


def required_approval_id(
    authority: ReviewAuthority,
    *,
    name: str,
    provider: str,
    tree: VersionedTreeIdentity,
    provenance: ResolvedProvenance,
) -> str | None:
    """Return the exact required approval ID, or ``None`` when the subject is not permitted."""
    if is_revoked(authority, tree):
        return None
    approval = find_approval(
        authority, name=name, provider=provider, tree=tree, provenance=provenance
    )
    return None if approval is None else approval_id(approval_to_json(approval))


def permits(
    authority: ReviewAuthority,
    *,
    name: str,
    provider: str,
    tree: VersionedTreeIdentity,
    provenance: ResolvedProvenance,
) -> bool:
    """Return whether one exact subject is approved and not globally tree-revoked."""
    return (
        required_approval_id(
            authority, name=name, provider=provider, tree=tree, provenance=provenance
        )
        is not None
    )
