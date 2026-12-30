"""Pre-fix project snapshot and one-click rollback manager for `.eprj3` projects."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

SNAPSHOT_DIR_NAME = ".jlc-guard-snapshots"


class SnapshotError(RuntimeError):
    """Raised when snapshot creation or rollback fails."""


def _safe_snapshot_id(snapshot_id: str) -> str:
    cleaned = str(snapshot_id or "").strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or ":" in cleaned or cleaned in {".", ".."} or "\x00" in cleaned:
        raise SnapshotError(f"非法的快照 ID: {snapshot_id!r}")
    return cleaned


def _safe_relative_target(root: Path, rel_posix: str) -> Path:
    cleaned = str(rel_posix or "").replace("\\", "/").strip()
    if not cleaned or cleaned.startswith("/") or "\x00" in cleaned:
        raise SnapshotError(f"拒绝不安全的快照文件路径: {rel_posix!r}")
    parts = [p for p in cleaned.split("/") if p not in {"", "."}]
    if not parts or any(p == ".." or ":" in p for p in parts):
        raise SnapshotError(f"拒绝越界的快照文件路径: {rel_posix!r}")
    resolved_root = root.resolve()
    dest = (resolved_root / Path(*PurePosixPath(*parts).parts)).resolve()
    try:
        dest.relative_to(resolved_root)
    except ValueError as exc:
        raise SnapshotError(f"检测到快照路径穿越: {rel_posix!r}") from exc
    return dest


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
    resolved_proj = proj_dir.resolve()
    for src in sorted(proj_dir.rglob("*")):
        rel = src.relative_to(proj_dir)
        if SNAPSHOT_DIR_NAME in rel.parts or ".git" in rel.parts:
            continue
        if src.is_symlink():
            continue
        if src.is_file():
            try:
                src.resolve().relative_to(resolved_proj)
            except ValueError:
                continue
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

    sid = _safe_snapshot_id(str(chosen.get("snapshot_id") or ""))
    snap_root = (proj_dir / SNAPSHOT_DIR_NAME).resolve()
    files_dir = (snap_root / sid / "files").resolve()
    try:
        files_dir.relative_to(snap_root)
    except ValueError as exc:
        raise SnapshotError(f"快照 `{sid}` 路径越界。") from exc
    if not files_dir.is_dir():
        raise SnapshotError(f"快照 `{sid}` 缺少 files 目录，可能已损坏。")

    expected_files: dict[str, str] = chosen.get("files", {})
    if not isinstance(expected_files, dict):
        raise SnapshotError(f"快照 `{sid}` 文件清单格式无效。")

    # Validate all manifest paths upfront before mutating anything on disk
    validated_entries: list[tuple[str, Path, Path, str]] = []
    for rel_posix, expected_hash in sorted(expected_files.items()):
        src = _safe_relative_target(files_dir, rel_posix)
        dest = _safe_relative_target(proj_dir, rel_posix)
        if src.is_symlink() or not src.is_file():
            raise SnapshotError(f"快照 `{sid}` 缺失或包含非法文件: {rel_posix}")
        validated_entries.append((rel_posix, src, dest, str(expected_hash)))

    restored: list[str] = []
    removed: list[str] = []

    # Remove extra files added after snapshot (excluding snapshot & .git directories)
    for cur in sorted(proj_dir.rglob("*")):
        rel = cur.relative_to(proj_dir)
        if SNAPSHOT_DIR_NAME in rel.parts or ".git" in rel.parts:
            continue
        if cur.is_symlink():
            continue
        if cur.is_file() and rel.as_posix() not in expected_files:
            cur.unlink()
            removed.append(rel.as_posix())

    # Restore snapshot files and verify SHA-256 integrity
    for rel_posix, src, dest, expected_hash in validated_entries:
        if dest.is_symlink():
            raise SnapshotError(f"拒绝覆盖软链接目标: {rel_posix}")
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
