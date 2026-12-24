"""Pre-fix project snapshot and one-click rollback manager for `.eprj3` projects."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SNAPSHOT_DIR_NAME = ".jlc-guard-snapshots"


class SnapshotError(RuntimeError):
    """Raised when snapshot creation or rollback fails."""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _resolve_project_dir(project_path: str | Path) -> Path:
    path = Path(project_path).resolve()
    if path.is_file() and path.suffix.lower() == ".eprj3":
        path = path.parent
    if not path.is_dir():
        raise SnapshotError(f"快照仅支持 `.eprj3` 工程目录，当前路径无效: {project_path}")
    return path


def create_snapshot(
    project_path: str | Path,
    note: str = "",
    score_before: int | None = None,
) -> dict[str, Any]:
    """Create an immutable pre-fix backup snapshot inside `<project>/.jlc-guard-snapshots/`."""
    proj_dir = _resolve_project_dir(project_path)
    snap_root = proj_dir / SNAPSHOT_DIR_NAME
    snap_root.mkdir(parents=True, exist_ok=True)

    ts = datetime.now(timezone.utc)
    snap_id = ts.strftime("%Y%m%dT%H%M%S_%fZ")
    snap_dir = snap_root / snap_id
    files_dir = snap_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)

    file_hashes: dict[str, str] = {}
    for src in sorted(proj_dir.rglob("*")):
        rel = src.relative_to(proj_dir)
        if SNAPSHOT_DIR_NAME in rel.parts or ".git" in rel.parts:
            continue
        if src.is_file():
            dest = files_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            file_hashes[rel.as_posix()] = _sha256(src)

    meta = {
        "snapshot_id": snap_id,
        "created_at": ts.isoformat(),
        "project_dir": str(proj_dir),
        "note": note,
        "score_before": score_before,
        "file_count": len(file_hashes),
        "files": file_hashes,
    }
    (snap_dir / "snapshot_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def list_snapshots(project_path: str | Path) -> list[dict[str, Any]]:
    """Return available snapshots for a `.eprj3` project sorted newest-first."""
    proj_dir = _resolve_project_dir(project_path)
    snap_root = proj_dir / SNAPSHOT_DIR_NAME
    if not snap_root.exists():
        return []

    items: list[dict[str, Any]] = []
    for meta_file in sorted(snap_root.glob("*/snapshot_meta.json"), reverse=True):
        try:
            items.append(json.loads(meta_file.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return items


def rollback_snapshot(
    project_path: str | Path,
    snapshot_id: str | None = None,
) -> dict[str, Any]:
    """Restore a `.eprj3` project directory to the specified (or latest) snapshot."""
    proj_dir = _resolve_project_dir(project_path)
    snapshots = list_snapshots(proj_dir)
    if not snapshots:
        raise SnapshotError(f"工程目录 {proj_dir} 中没有任何可用快照。")

    chosen = None
    if snapshot_id:
        chosen = next((s for s in snapshots if s.get("snapshot_id") == snapshot_id), None)
        if chosen is None:
            raise SnapshotError(f"未找到指定快照 `{snapshot_id}`。")
    else:
        chosen = snapshots[0]

    sid = str(chosen["snapshot_id"])
    files_dir = proj_dir / SNAPSHOT_DIR_NAME / sid / "files"
    if not files_dir.is_dir():
        raise SnapshotError(f"快照 `{sid}` 缺少 files 目录，可能已损坏。")

    expected_files: dict[str, str] = chosen.get("files", {})
    restored: list[str] = []
    removed: list[str] = []

    # Remove extra files added after snapshot (excluding snapshot & .git directories)
    for cur in sorted(proj_dir.rglob("*")):
        rel = cur.relative_to(proj_dir)
        if SNAPSHOT_DIR_NAME in rel.parts or ".git" in rel.parts:
            continue
        if cur.is_file() and rel.as_posix() not in expected_files:
            cur.unlink()
            removed.append(rel.as_posix())

    # Restore snapshot files and verify SHA-256 integrity
    for rel_posix, expected_hash in sorted(expected_files.items()):
        src = files_dir / rel_posix
        if not src.exists():
            raise SnapshotError(f"快照 `{sid}` 缺失文件: {rel_posix}")
        dest = proj_dir / rel_posix
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        actual_hash = _sha256(dest)
        if actual_hash != expected_hash:
            raise SnapshotError(f"回滚校验失败：{rel_posix} 哈希不匹配。")
        restored.append(rel_posix)

    return {
        "ok": True,
        "snapshot_id": sid,
        "project_dir": str(proj_dir),
        "restored_files": len(restored),
        "removed_extra_files": len(removed),
        "verified_sha256": True,
    }
