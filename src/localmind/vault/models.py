"""Records returned by the vault. These are what the CLI and MCP layers will serialise."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from localmind.models import MetaValue, Section, SourceRef


class VersionRecord(BaseModel):
    version: int
    sha256: str
    size_bytes: int
    filename: str
    extractor: str
    extractor_version: str
    methods: list[str]
    status: Literal["ok", "partial"]
    warnings: list[str]
    metadata: dict[str, MetaValue]
    extracted_at: str
    imported_at: str
    extracted_path: str
    original_copy: str | None = None


class DocumentRecord(BaseModel):
    id: str
    collection: str
    filename: str
    source_path: str
    file_type: str
    current_version: int
    created_at: str
    updated_at: str
    sha256: str
    status: Literal["ok", "partial"]
    section_count: int = 0
    version_count: int = 1


class DocumentDetail(DocumentRecord):
    versions: list[VersionRecord]
    sections: list[Section] = Field(description="Sections of the requested version, in document order.")


class ImportResult(BaseModel):
    action: Literal["created", "new_version", "unchanged"]
    reason: str
    document: DocumentRecord
    extracted: bool = Field(description="False when an existing extraction was reused (no parsing happened).")


class SearchHit(BaseModel):
    document_id: str
    collection: str
    filename: str
    version: int
    ref: SourceRef
    ref_label: str
    kind: str
    snippet: str
    score: float = Field(description="BM25 relevance; higher is more relevant.")


class CollectionInfo(BaseModel):
    name: str
    description: str
    created_at: str
    document_count: int


class DeletePlan(BaseModel):
    document_id: str
    filename: str
    collection: str
    versions: int
    removes: list[str] = Field(description="Vault-relative paths that will be deleted.")
    keeps: str = "The original source file is never touched."
    confirm_token: str


class VaultStatus(BaseModel):
    home: str
    schema_version: int
    vault_id: str
    documents: int
    versions: int
    sections: int
    collections: int
    db_bytes: int
    keep_originals: bool


class CheckReport(BaseModel):
    ok: bool
    integrity: str
    problems: list[str]
    repaired: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)  # left alone on purpose (e.g. temporary files in use)
