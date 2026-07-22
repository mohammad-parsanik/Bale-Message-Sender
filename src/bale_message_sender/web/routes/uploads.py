"""File uploads: recipient spreadsheets and the shared message attachment."""

from __future__ import annotations

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from pydantic import BaseModel

from ..auth import get_current_user
from ..models import Asset
from ..storage import save_upload

router = APIRouter(
    prefix="/api/uploads", tags=["uploads"], dependencies=[Depends(get_current_user)]
)

_MAX_SAMPLES = 3


class ColumnPreview(BaseModel):
    name: str
    samples: list[str]


class ExcelUploadOut(BaseModel):
    asset_id: int
    filename: str
    row_count: int
    columns: list[ColumnPreview]


@router.post("/excel", response_model=ExcelUploadOut)
async def upload_excel(request: Request, file: UploadFile) -> ExcelUploadOut:
    content = await file.read()
    path = save_upload(request.state.web_config, "excel", file.filename or "upload.xlsx", content)

    try:
        df = pd.read_excel(path, dtype=object)
    except Exception as exc:
        path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"could not read spreadsheet: {exc}") from None

    db = request.state.db
    asset = Asset(kind="excel", original_name=file.filename or path.name, stored_path=str(path))
    db.add(asset)
    db.commit()
    db.refresh(asset)

    columns = [
        ColumnPreview(
            name=str(col),
            samples=[str(v) for v in df[col].dropna().head(_MAX_SAMPLES).tolist()],
        )
        for col in df.columns
    ]
    return ExcelUploadOut(
        asset_id=asset.id, filename=asset.original_name, row_count=len(df), columns=columns
    )


class AttachmentUploadOut(BaseModel):
    asset_id: int
    filename: str


@router.post("/attachment", response_model=AttachmentUploadOut)
async def upload_attachment(request: Request, file: UploadFile) -> AttachmentUploadOut:
    content = await file.read()
    path = save_upload(
        request.state.web_config, "attachment", file.filename or "upload.bin", content
    )

    db = request.state.db
    asset = Asset(
        kind="attachment", original_name=file.filename or path.name, stored_path=str(path)
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return AttachmentUploadOut(asset_id=asset.id, filename=asset.original_name)
