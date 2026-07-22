"""File uploads: recipient spreadsheets and the shared message attachment."""

from __future__ import annotations

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from pydantic import BaseModel

from ..auth import get_current_user
from ..models import Asset
from ..storage import extract_bundle, save_upload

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


class BundleUploadOut(BaseModel):
    asset_id: int
    filename: str
    file_count: int
    files: list[str]


_MAX_BUNDLE_FILE_SAMPLES = 30


@router.post("/bundle", response_model=BundleUploadOut)
async def upload_bundle(request: Request, file: UploadFile) -> BundleUploadOut:
    """A zip/rar of per-recipient files for specialized mode, matched to list
    rows by filename — see routes/lists.py and routes/runs.py.
    """
    content = await file.read()
    try:
        extract_dir, filenames = extract_bundle(
            request.state.web_config, file.filename or "bundle", content
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except Exception as exc:  # a corrupt archive, wrong format despite the extension, etc.
        raise HTTPException(status_code=400, detail=f"could not read archive: {exc}") from None
    if not filenames:
        raise HTTPException(status_code=400, detail="archive contains no files")

    db = request.state.db
    asset = Asset(
        kind="bundle", original_name=file.filename or extract_dir.name, stored_path=str(extract_dir)
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return BundleUploadOut(
        asset_id=asset.id,
        filename=asset.original_name,
        file_count=len(filenames),
        files=filenames[:_MAX_BUNDLE_FILE_SAMPLES],
    )
