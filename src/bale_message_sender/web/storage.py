"""Where uploaded files land on disk."""

from __future__ import annotations

import shutil
import subprocess
import uuid
import zipfile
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


def extract_bundle(config: WebConfig, original_name: str, content: bytes) -> tuple[Path, list[str]]:
    """Save and extract a specialized-mode zip/rar into its own flat directory.

    Filenames are matched against list rows by basename only, so nested
    archive folders are flattened on extraction — a colliding basename is
    kept once (first one wins) rather than silently overwritten twice.
    Returns (extract_dir, sorted filenames).
    """
    suffix = Path(original_name).suffix.lower()
    raw_path = save_upload(config, "bundle_raw", original_name, content)
    extract_dir = config.upload_dir / "bundles" / raw_path.stem
    extract_dir.mkdir(parents=True, exist_ok=True)

    try:
        if suffix == ".zip":
            _extract_zip(raw_path, extract_dir)
        elif suffix == ".rar":
            _extract_rar(raw_path, extract_dir)
        else:
            raise ValueError(
                f"unsupported archive type {suffix or '(none)'} — upload a .zip or .rar"
            )
    finally:
        raw_path.unlink(missing_ok=True)

    filenames = sorted(p.name for p in extract_dir.iterdir() if p.is_file())
    return extract_dir, filenames


def _extract_zip(archive_path: Path, extract_dir: Path) -> None:
    with zipfile.ZipFile(archive_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            target = extract_dir / Path(info.filename).name
            if target.exists():
                continue
            with zf.open(info) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)


def _extract_rar(archive_path: Path, extract_dir: Path) -> None:
    if shutil.which("unar") is None:
        raise ValueError(
            "RAR support requires the 'unar' tool, which isn't installed here "
            "(it ships in the Docker image). Upload a .zip instead."
        )
    subprocess.run(
        ["unar", "-quiet", "-force-skip", "-output-directory", str(extract_dir), str(archive_path)],
        check=True,
        capture_output=True,
    )
    # unar preserves the archive's folder structure; flatten it to match zip.
    for path in list(extract_dir.rglob("*")):
        if path.is_file() and path.parent != extract_dir:
            target = extract_dir / path.name
            if not target.exists():
                path.rename(target)
    for path in extract_dir.iterdir():
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)


def load_bundle_file_map(extract_dir: Path) -> dict[str, Path]:
    """filename -> extracted path, for resolving a specialized-mode column value."""
    return {p.name: p for p in extract_dir.iterdir() if p.is_file()}
