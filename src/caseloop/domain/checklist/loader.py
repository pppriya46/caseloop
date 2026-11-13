"""Load checklist YAML files, validate them, and seed the `checklists` table.

Rules (DESIGN.md, "checklists" table):
- A checklist row is never updated.
- The hash is taken over the *parsed* content (canonical JSON), so comments and
  formatting can change freely, but any change in meaning changes the hash.
- If the database already has this version with a different hash, startup fails
  with ChecklistMismatch: the YAML was edited without bumping its version.
"""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from caseloop.db.models import Checklist

CHECKLIST_DIR = Path(__file__).resolve().parent
DEFAULT_VERSION = "account_v1"


class ItemKind(StrEnum):
    REQUIRED_FIELD = "required_field"  # deterministic: form field is empty
    REQUIRED_DOCUMENT = "required_document"  # deterministic: no accepted document
    MODEL_CHECK = "model_check"  # judged by the agent


# The one issue type each kind of item can raise. Part of the issue key.
ISSUE_TYPE_BY_KIND = {
    ItemKind.REQUIRED_FIELD: "missing_field",
    ItemKind.REQUIRED_DOCUMENT: "missing_document",
    ItemKind.MODEL_CHECK: "conflict",
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FieldDef(_Strict):
    id: str
    label: str


class ChecklistItem(_Strict):
    id: str
    kind: ItemKind
    field: str  # form field id, or the requirement name for required_document
    description: str
    required: bool = True
    accepted_doc_types: list[str] = Field(default_factory=list)
    compare_doc_types: list[str] = Field(default_factory=list)
    guidance: str | None = None

    @property
    def issue_type(self) -> str:
        return ISSUE_TYPE_BY_KIND[self.kind]


class ChecklistDef(_Strict):
    version: str
    title: str
    fields: list[FieldDef]
    doc_types: list[str]
    items: list[ChecklistItem]

    @model_validator(mode="after")
    def _check_references(self) -> ChecklistDef:
        field_ids = [f.id for f in self.fields]
        item_ids = [i.id for i in self.items]
        for name, ids in (("field", field_ids), ("item", item_ids), ("doc_type", self.doc_types)):
            dupes = {x for x in ids if ids.count(x) > 1}
            if dupes:
                raise ValueError(f"duplicate {name} ids: {sorted(dupes)}")
        if "other" not in self.doc_types:
            raise ValueError("doc_types must include 'other'")

        for item in self.items:
            where = f"item {item.id!r}"
            if item.kind == ItemKind.REQUIRED_DOCUMENT:
                if not item.accepted_doc_types:
                    raise ValueError(f"{where}: required_document needs accepted_doc_types")
                if item.compare_doc_types:
                    raise ValueError(f"{where}: compare_doc_types is only for model_check")
                unknown = set(item.accepted_doc_types) - set(self.doc_types)
            else:
                if item.field not in field_ids:
                    raise ValueError(f"{where}: unknown field {item.field!r}")
                if item.accepted_doc_types:
                    raise ValueError(f"{where}: accepted_doc_types is only for required_document")
                if item.kind == ItemKind.MODEL_CHECK and not item.compare_doc_types:
                    raise ValueError(f"{where}: model_check needs compare_doc_types")
                unknown = set(item.compare_doc_types) - set(self.doc_types)
            if unknown:
                raise ValueError(f"{where}: unknown doc_types {sorted(unknown)}")
        return self

    def item(self, item_id: str) -> ChecklistItem:
        for item in self.items:
            if item.id == item_id:
                return item
        raise KeyError(item_id)


class LoadedChecklist(BaseModel):
    model_config = ConfigDict(frozen=True)

    definition: ChecklistDef
    content: dict  # what goes into checklists.content
    sha256: str


class ChecklistMismatch(RuntimeError):
    """The YAML changed but its version did not."""


def content_hash(content: dict) -> str:
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def parse_checklist(text: str) -> LoadedChecklist:
    raw = yaml.safe_load(text)
    if not isinstance(raw, dict):
        raise ValueError("checklist YAML must be a mapping")
    definition = ChecklistDef.model_validate(raw)
    content = definition.model_dump(mode="json")
    return LoadedChecklist(definition=definition, content=content, sha256=content_hash(content))


def load_checklist(version: str = DEFAULT_VERSION, directory: Path = CHECKLIST_DIR) -> LoadedChecklist:
    loaded = parse_checklist((directory / f"{version}.yaml").read_text())
    if loaded.definition.version != version:
        raise ValueError(f"{version}.yaml declares version {loaded.definition.version!r}")
    return loaded


def load_all(directory: Path = CHECKLIST_DIR) -> list[LoadedChecklist]:
    return [load_checklist(p.stem, directory) for p in sorted(directory.glob("*.yaml"))]


_DB_CACHE: dict[tuple[str, str], ChecklistDef] = {}


def checklist_from_db(session: Session, version: str) -> ChecklistDef:
    """The checklist a case version was created with. Rows never change, so caching is safe."""
    row = session.get(Checklist, version)
    if row is None:
        raise LookupError(f"checklist {version!r} is not in the database (seed it first)")
    cache_key = (version, row.content_sha256)
    if cache_key not in _DB_CACHE:
        _DB_CACHE[cache_key] = ChecklistDef.model_validate(row.content)
    return _DB_CACHE[cache_key]


def seed_checklists(session: Session, directory: Path = CHECKLIST_DIR) -> list[str]:
    """Insert any new checklist versions; verify existing ones. Caller commits.

    Safe when several processes start at once: the insert ignores a conflicting
    row, and the hash is then compared against whatever row won.
    Returns the versions that were newly inserted.
    """
    inserted = []
    for loaded in load_all(directory):
        version = loaded.definition.version
        # RETURNING gives a row only if this call actually inserted it
        # (rowcount is not reliable for ORM-enabled inserts).
        new = session.scalar(
            insert(Checklist)
            .values(version=version, content=loaded.content, content_sha256=loaded.sha256)
            .on_conflict_do_nothing(index_elements=[Checklist.version])
            .returning(Checklist.version)
        )
        if new is not None:
            inserted.append(version)
            continue
        stored = session.scalar(select(Checklist.content_sha256).where(Checklist.version == version))
        if stored != loaded.sha256:
            raise ChecklistMismatch(
                f"checklist {version!r} in the database has hash {stored[:12]}…, "
                f"but {version}.yaml now hashes to {loaded.sha256[:12]}…. "
                "Create a new version file instead of editing a published one."
            )
    return inserted
