"""Downloadable per-run artifacts: the results report and the raw log.

Runs, results and events are kept indefinitely — nothing here auto-expires.
These endpoints exist so a report/log can be archived outside the panel too,
for whenever "we might need to view them later" means after the run itself
is gone from the UI's working set. Uploaded assets (spreadsheets, bundles)
get an actual retention/purge policy in Phase 4; results are data, not PII
staging, and are cheap enough to keep.
"""

from __future__ import annotations

import io

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select

from ..auth import get_current_user
from ..models import Run, RunEvent, RunResult

router = APIRouter(prefix="/api/runs", tags=["reports"], dependencies=[Depends(get_current_user)])


def _report_dataframe(db, run_id: int) -> pd.DataFrame:
    rows = db.execute(
        select(RunResult)
        .where(RunResult.run_id == run_id, RunResult.batch == "real")
        .order_by(RunResult.id)
    ).scalars()
    return pd.DataFrame(
        [
            {
                "phone": r.phone,
                "status": r.status,
                "error_code": r.error_code,
                "error_description": r.error_description,
                "detail": r.detail,
                "at": r.at.isoformat(),
            }
            for r in rows
        ]
    )


@router.get("/{run_id}/report.xlsx")
def report_xlsx(run_id: int, request: Request) -> Response:
    db = request.state.db
    if db.get(Run, run_id) is None:
        raise HTTPException(status_code=404, detail="not found")

    df = _report_dataframe(db, run_id)
    buffer = io.BytesIO()
    df.to_excel(buffer, index=False, sheet_name=f"run-{run_id}")
    return Response(
        content=buffer.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="run-{run_id}-report.xlsx"'},
    )


@router.get("/{run_id}/report.csv")
def report_csv(run_id: int, request: Request) -> Response:
    db = request.state.db
    if db.get(Run, run_id) is None:
        raise HTTPException(status_code=404, detail="not found")

    df = _report_dataframe(db, run_id)
    return Response(
        content=df.to_csv(index=False),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="run-{run_id}-report.csv"'},
    )


@router.get("/{run_id}/log.txt")
def log_txt(run_id: int, request: Request) -> Response:
    db = request.state.db
    if db.get(Run, run_id) is None:
        raise HTTPException(status_code=404, detail="not found")

    rows = db.execute(
        select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.id)
    ).scalars()
    text = "\n".join(f"{r.at.isoformat()} {r.level} {r.message}" for r in rows)
    return Response(
        content=text,
        media_type="text/plain",
        headers={"Content-Disposition": f'attachment; filename="run-{run_id}-log.txt"'},
    )
