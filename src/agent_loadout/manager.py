from __future__ import annotations

from pathlib import Path

from .documents import load_documents, read_documents
from .errors import LoadoutError
from .filesystem import (
    atomic_publish,
    read_json,
    require_directory,
    write_bytes,
)
from .integrity import TREE_HASH_VERSION
from .legacy import legacy_snapshot
from .model import PublicationDocuments, canonical_json
from .paths import DEFAULT_PATHS, LoadoutPaths
from .planner import PublicationPlan, build_plan
from .runtime import OMP_KEY, LiveSnapshot, LoadoutRuntime, Verification
from .sources import SkillHashReport, SkillSources
from .staging import (
    PUBLICATION_ORDER,
    displaced_name,
    live_path,
    new_publication_stage,
    stage_publication,
    stage_snapshot,
)
from .transactions import (
    LifecycleLock,
    PublicationTransaction,
    RestoreOperation,
    TransactionState,
    backup_live_state,
    latest_complete,
    restore_preimage,
    validate_recovery_state,
)


class LoadoutManager:
    def __init__(self, paths: LoadoutPaths = DEFAULT_PATHS) -> None:
        self.paths = paths
        self.runtime = LoadoutRuntime(paths)

    def documents(self) -> PublicationDocuments:
        return load_documents(self.paths)

    def validate(self) -> PublicationDocuments:
        documents = self.documents()
        SkillSources(self.paths, documents.catalog, documents.evidence).validate()
        return documents

    def hashes(self) -> SkillHashReport:
        documents = self.documents()
        return SkillSources(self.paths, documents.catalog, documents.evidence).hashes()

    def plan(self) -> PublicationPlan:
        documents = self.validate()
        return build_plan(self.paths, self.runtime, documents)

    def apply(self, confirm: str, *, fail_phase: str | None = None) -> dict[str, object]:
        documents = self.validate()
        if confirm != documents.publication_id:
            raise LoadoutError("apply requires --confirm with the exact publication identity")

        with LifecycleLock(self.paths):
            locked = self.documents()
            if not _same_documents(documents, locked):
                raise LoadoutError("desired publication changed before lifecycle lock")
            SkillSources(self.paths, locked.catalog, locked.evidence).validate()
            return self._apply_locked(locked, fail_phase)

    def verify(self) -> Verification:
        return self.runtime.verify(self.validate())

    def rollback_last(self, confirm: str) -> dict[str, object]:
        with LifecycleLock(self.paths):
            transaction = latest_complete(self.paths)
            if confirm != transaction.name:
                raise LoadoutError("rollback requires --confirm with the latest transaction name")
            return self._rollback(transaction)

    def recover(self, transaction_name: str, confirm: str) -> dict[str, object]:
        if confirm != transaction_name:
            raise LoadoutError("recover requires --confirm with the exact transaction name")
        if Path(transaction_name).name != transaction_name:
            raise LoadoutError("transaction name is invalid")

        with LifecycleLock(self.paths):
            path = self.paths.transactions / transaction_name
            require_directory(path, "catalog publication transaction")
            transaction = PublicationTransaction.load(path)
            if transaction.name != transaction_name:
                raise LoadoutError("transaction name is invalid")

            tree_hash_version = transaction.manifest.tree_hash_version
            if tree_hash_version is None:
                raise LoadoutError("recovery of legacy transactions with v1 hashes is unsupported")
            if tree_hash_version != TREE_HASH_VERSION:
                raise LoadoutError(
                    f"unsupported transaction tree hash version: {tree_hash_version}"
                )

            operation = transaction.manifest.restore_operation
            if operation is None:
                if transaction.manifest.state not in {
                    TransactionState.FAILED,
                    TransactionState.IN_PROGRESS,
                }:
                    raise LoadoutError(
                        f"transaction {transaction_name} is not recoverable from state "
                        f"{transaction.manifest.state.value}"
                    )
                operation = RestoreOperation.RECOVERY
            elif transaction.manifest.state in {
                TransactionState.ROLLED_BACK,
                TransactionState.RECOVERED,
            }:
                raise LoadoutError(
                    f"transaction {transaction_name} is not recoverable from state "
                    f"{transaction.manifest.state.value}"
                )

            if not transaction.manifest.backup_complete:
                raise LoadoutError(
                    "transaction failed before publication backup completed; live state was not "
                    "eligible for publication"
                )

            start = validate_recovery_state(self.runtime, transaction)
            return restore_preimage(
                self.paths,
                self.runtime,
                transaction,
                operation,
                expected_start=start,
                tree_hash_version=tree_hash_version,
            )

    def _apply_locked(
        self,
        documents: PublicationDocuments,
        fail_phase: str | None,
    ) -> dict[str, object]:
        before = self.runtime.snapshot()
        expected_config = (str(self.paths.adapters / "omp"),)
        if before.omp_config != expected_config:
            raise LoadoutError(
                f"OMP {OMP_KEY} must equal {list(expected_config)} before publication"
            )

        transaction: PublicationTransaction | None = None
        phase = "preparation"
        try:
            transaction = PublicationTransaction.create(
                self.paths,
                documents.publication_id,
                before,
            )
            backup_live_state(self.paths, transaction)
            write_bytes(
                transaction.path / "published-skill-catalog.json",
                documents.catalog_bytes,
            )
            write_bytes(
                transaction.path / "published-skill-evidence.json",
                documents.evidence_bytes,
            )

            phase = "staging"
            transaction.phase(phase)
            self._require_snapshot(before, "live preimage drifted before staging")

            stage = new_publication_stage(self.paths)
            transaction.record_stages(
                stage.bundles,
                stage.shared,
                stage.adapters,
                stage.claude,
                stage.catalog,
                stage.evidence,
            )
            stage_publication(self.paths, documents, stage)
            transaction.set_target(stage_snapshot(stage, before))
            phase = "staged"

            self._require_snapshot(before, "live preimage drifted before publication")
            if not _same_documents(documents, self.documents()):
                raise LoadoutError("desired publication changed after confirmation")

            for surface in PUBLICATION_ORDER:
                phase = f"{surface.value}-publishing"
                transaction.phase(phase)
                atomic_publish(
                    stage.path(surface),
                    live_path(self.paths, surface),
                    transaction.path / displaced_name(surface),
                )
                phase = f"{surface.value}-published"
                transaction.phase(phase)
                if fail_phase == surface.value:
                    raise LoadoutError(f"injected failure after {surface.value} publication")

            verification = self.runtime.verify(documents)
            write_bytes(
                transaction.path / "after.json",
                canonical_json({"after": verification.to_dict()}) + b"\n",
            )
            transaction.complete()
            return {
                "transaction": transaction.name,
                "publicationId": documents.publication_id,
                "after": verification.to_dict(),
                "handoff": "/reload-plugins, then restart Claude for runtime verification",
            }
        except Exception as exc:
            if transaction is None:
                if isinstance(exc, LoadoutError):
                    raise
                raise LoadoutError(f"publication failed: {exc}") from exc

            detail = str(exc)
            try:
                failed_state = (
                    self.runtime.snapshot() if transaction.manifest.backup_complete else None
                )
                transaction.fail(phase, detail, failed_state)
            except Exception as metadata_error:
                detail = f"{detail}; transaction metadata update failed: {metadata_error}"
            raise LoadoutError(
                f"publication failed during {phase}: {detail}; recovery retained in "
                f"{transaction.path}"
            ) from exc

    def _rollback(self, transaction: PublicationTransaction) -> dict[str, object]:
        tree_hash_version = transaction.manifest.tree_hash_version
        if tree_hash_version not in (None, TREE_HASH_VERSION):
            raise LoadoutError(f"unsupported transaction tree hash version: {tree_hash_version}")

        documents = read_documents(
            transaction.path / "published-skill-catalog.json",
            transaction.path / "published-skill-evidence.json",
            catalog_description="published catalog",
            evidence_description="published evidence",
        )
        _, after_document = read_json(transaction.path / "after.json", "after manifest")
        expected = after_document.get("after")
        if type(expected) is not dict:
            raise LoadoutError("after manifest is malformed")
        layout_version = expected.get("layoutVersion", 1)
        if type(layout_version) is not int:
            raise LoadoutError("after manifest layoutVersion is malformed")

        verification_tree_hash_version = 1 if tree_hash_version is None else tree_hash_version
        actual = self.runtime.verify(
            documents,
            catalog_bytes=documents.catalog_bytes,
            evidence_bytes=documents.evidence_bytes,
            layout_version=layout_version,
            tree_hash_version=verification_tree_hash_version,
        ).to_dict()
        if actual != expected:
            raise LoadoutError("rollback refused: live post-state changed")

        return restore_preimage(
            self.paths,
            self.runtime,
            transaction,
            RestoreOperation.ROLLBACK,
            expected_start=LiveSnapshot.from_dict({"liveEvidence": True, **expected}),
            snapshot=(
                (lambda: legacy_snapshot(self.paths, self.runtime))
                if tree_hash_version is None
                else None
            ),
            tree_hash_version=verification_tree_hash_version,
        )

    def _require_snapshot(self, expected: LiveSnapshot, message: str) -> None:
        if self.runtime.snapshot() != expected:
            raise LoadoutError(message)


def _same_documents(first: PublicationDocuments, second: PublicationDocuments) -> bool:
    return (
        first.catalog_bytes == second.catalog_bytes
        and first.evidence_bytes == second.evidence_bytes
    )
