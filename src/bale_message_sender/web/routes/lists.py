"""Merging one or more uploaded spreadsheets into a recipient list.

Standard mode dedupes phone numbers across every source. Specialized mode
(any source tags a column as an attachment/filename column) turns dedup off
entirely — the same number can legitimately appear more than once, each
occurrence with its own file — per PLAN.md's confirmed default.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select

from ...core.recipients import load_recipients
from ..auth import get_current_user
from ..models import Asset, ListRow, RecipientList

router = APIRouter(prefix="/api/lists", tags=["lists"], dependencies=[Depends(get_current_user)])


class SourceSpec(BaseModel):
    asset_id: int
    phone_columns: list[str]
    field_columns: list[str] = []
    #: Columns holding a per-recipient filename, matched to a bundle at
    #: compose time. Any non-empty value here makes the whole list "specialized".
    attachment_columns: list[str] = []


class CreateListRequest(BaseModel):
    name: str
    sources: list[SourceSpec]


class ListSummary(BaseModel):
    id: int
    name: str
    mode: str
    row_count: int
    created_at: str


class ListOut(ListSummary):
    warnings: list[str]
    attachment_columns: list[str]


@router.post("", response_model=ListOut)
def create_list(payload: CreateListRequest, request: Request) -> ListOut:
    if not payload.sources:
        raise HTTPException(status_code=400, detail="at least one uploaded spreadsheet is required")

    is_specialized = any(source.attachment_columns for source in payload.sources)

    db = request.state.db
    all_warnings: list[str] = []
    seen: set[str] = set()
    merged_rows: list[tuple[str, dict]] = []
    attachment_columns: set[str] = set()

    for source in payload.sources:
        asset = db.get(Asset, source.asset_id)
        if asset is None or asset.kind != "excel":
            raise HTTPException(
                status_code=404, detail=f"no uploaded spreadsheet with id {source.asset_id}"
            )
        try:
            recipients, warnings = load_recipients(
                Path(asset.stored_path),
                source.phone_columns,
                source.field_columns + source.attachment_columns,
                dedupe=not is_specialized,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"{asset.original_name}: {exc}") from None

        all_warnings.extend(f"{asset.original_name}: {w}" for w in warnings)
        attachment_columns.update(source.attachment_columns)

        for recipient in recipients:
            if not is_specialized:
                if recipient.phone in seen:
                    all_warnings.append(
                        f"{asset.original_name}: {recipient.phone} duplicates a number "
                        "from another file, skipped"
                    )
                    continue
                seen.add(recipient.phone)
            merged_rows.append((recipient.phone, recipient.fields))

    record = RecipientList(
        name=payload.name,
        mode="specialized" if is_specialized else "standard",
        row_count=len(merged_rows),
        warnings=all_warnings,
        attachment_columns=sorted(attachment_columns),
    )
    db.add(record)
    db.flush()
    db.add_all(
        ListRow(list_id=record.id, phone=phone, fields=fields) for phone, fields in merged_rows
    )
    db.commit()
    db.refresh(record)

    return _list_out(record)


def _list_out(record: RecipientList) -> ListOut:
    return ListOut(
        id=record.id,
        name=record.name,
        mode=record.mode,
        row_count=record.row_count,
        created_at=record.created_at.isoformat(),
        warnings=record.warnings,
        attachment_columns=record.attachment_columns,
    )


@router.get("", response_model=list[ListSummary])
def list_lists(request: Request) -> list[ListSummary]:
    db = request.state.db
    rows = db.execute(select(RecipientList).order_by(RecipientList.created_at.desc())).scalars()
    return [
        ListSummary(
            id=r.id,
            name=r.name,
            mode=r.mode,
            row_count=r.row_count,
            created_at=r.created_at.isoformat(),
        )
        for r in rows
    ]


@router.get("/{list_id}", response_model=ListOut)
def get_list(list_id: int, request: Request) -> ListOut:
    db = request.state.db
    record = db.get(RecipientList, list_id)
    if record is None:
        raise HTTPException(status_code=404, detail="not found")
    return _list_out(record)


class ListRowOut(BaseModel):
    phone: str
    fields: dict[str, str]


@router.get("/{list_id}/rows", response_model=list[ListRowOut])
def get_list_rows(list_id: int, request: Request, limit: int = 20) -> list[ListRowOut]:
    db = request.state.db
    if db.get(RecipientList, list_id) is None:
        raise HTTPException(status_code=404, detail="not found")
    rows = db.execute(select(ListRow).where(ListRow.list_id == list_id).limit(limit)).scalars()
    return [ListRowOut(phone=r.phone, fields=r.fields) for r in rows]
