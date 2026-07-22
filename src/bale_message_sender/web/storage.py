"""Where uploaded files land on disk."""

from __future__ import annotations

import uuid
from pathlib import Path

from .config import WebConfig


def save_upload(config: WebConfig, kind: str, original_name: str, content: bytes) -> Path:
    """Write an upload to disk under a collision-proof name, return its path."""
    subdir = config.upload_dir / kind
    subdir.mkdir(parents=True, exist_ok=True)
    suffix = Path(original_name).suffix
    path = subdir / f"{uuid.uuid4().hex}{suffix}"
    path.write_bytes(content)
    return path
