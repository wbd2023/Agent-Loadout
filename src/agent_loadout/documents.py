from __future__ import annotations

from pathlib import Path

from .filesystem import read_json
from .model import PublicationDocuments, parse_catalog, parse_evidence
from .paths import LoadoutPaths


def load_documents(paths: LoadoutPaths) -> PublicationDocuments:
    return read_documents(
        paths.catalog,
        paths.evidence,
        catalog_description="desired catalog",
        evidence_description="catalog evidence",
    )


def read_documents(
    catalog_path: Path,
    evidence_path: Path,
    *,
    catalog_description: str,
    evidence_description: str,
) -> PublicationDocuments:
    catalog_bytes, catalog_value = read_json(catalog_path, catalog_description)
    evidence_bytes, evidence_value = read_json(evidence_path, evidence_description)
    catalog = parse_catalog(catalog_value)
    evidence = parse_evidence(evidence_value, catalog)
    return PublicationDocuments(
        catalog_bytes=catalog_bytes,
        evidence_bytes=evidence_bytes,
        catalog_value=catalog_value,
        evidence_value=evidence_value,
        catalog=catalog,
        evidence=evidence,
    )
