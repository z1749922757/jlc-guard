"""SARIF 2.1.0 export for GitHub Code Scanning."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from . import __version__
from .models import AuditResult, Finding, ProjectData
from .rule_catalog import RULE_CATALOG

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"


def _rule_level(severity: str) -> str:
    return {"critical": "error", "warning": "warning", "info": "note"}.get(severity, "warning")


def _rule_descriptor(rule_id: str, metadata: dict[str, Any]) -> dict[str, Any]:
    title = str(metadata.get("title") or rule_id)
    category = str(metadata.get("category") or "QUALITY")
    severity = str(metadata.get("severity") or "warning")
    return {
        "id": rule_id,
        "name": rule_id,
        "shortDescription": {"text": title},
        "fullDescription": {"text": title},
        "defaultConfiguration": {"level": _rule_level(severity)},
        "properties": {"tags": ["hardware", "eda", "jlceda", category.lower()]},
    }


def _default_repo_root(project_path: Path) -> Path:
    resolved = project_path.resolve()
    cwd = Path.cwd().resolve()
    try:
        resolved.relative_to(cwd)
    except ValueError:
        return resolved.parent
    return cwd


def _safe_uri(path: Path, repo_root: Path) -> str:
    try:
        relative = path.resolve().relative_to(repo_root.resolve())
        uri = relative.as_posix()
    except ValueError:
        uri = path.name or "project"
    uri = uri.replace("\\", "/")
    while uri.startswith("/"):
        uri = uri[1:]
    parts = [part for part in uri.split("/") if part not in {"", "."}]
    if any(part == ".." for part in parts):
        return path.name or "project"
    return "/".join(parts) or "project"


def _project_root(source: Path) -> Path:
    if source.is_dir():
        return source
    if source.suffix.lower() in {".epro", ".epro2", ".zip"}:
        return source.parent
    return source.parent


def _candidate_files(project: ProjectData | None, source: Path, finding: Finding) -> list[Path]:
    if project is None:
        return [source]
    root = _project_root(source)
    evidence = finding.evidence or {}
    candidates: list[Path] = []
    for key in ("sheet", "file", "path", "pcb"):
        value = evidence.get(key)
        if not isinstance(value, str) or not value:
            continue
        clean = value.split("#", 1)[0].replace("\\", "/")
        candidate = root / clean
        if candidate.is_file():
            candidates.append(candidate)
    parsed = [root / item for item in project.files_parsed if isinstance(item, str)]
    if finding.category in {"DFM"} or str(evidence.get("domain", "")).lower() == "pcb":
        candidates.extend(item for item in parsed if item.suffix.lower() in {".epcb2", ".epcb"})
    if finding.category in {"BOM", "ERC", "SI/PI", "QUALITY"}:
        candidates.extend(item for item in parsed if item.suffix.lower() in {".esch2", ".esch"})
    index_files = sorted(root.glob("*.eprj3")) if root.is_dir() else []
    candidates.extend(index_files)
    candidates.append(source)
    unique: list[Path] = []
    seen: set[str] = set()
    for item in candidates:
        key = os.fspath(item.resolve())
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def _search_terms(finding: Finding) -> list[str]:
    terms: list[str] = []
    evidence = finding.evidence or {}
    for key in ("track_id", "pad_id", "primitive_id", "designator", "target", "id"):
        value = evidence.get(key)
        if isinstance(value, (str, int, float)) and str(value):
            terms.append(str(value))
    if finding.target:
        terms.append(finding.target)
        if finding.target.startswith("NET:"):
            terms.append(finding.target[4:])
        terms.extend(part for part in finding.target.replace("@", "/").split("/") if part)
    unique: list[str] = []
    for term in terms:
        if term and term not in unique:
            unique.append(term)
    return unique


def _find_matching_line(lines: list[str], terms: list[str]) -> int | None:
    """Locate the 1-based line matching a finding term, preferring exact JSON-quoted tokens."""
    for term in terms:
        quoted = f'"{term}"'
        escaped = f'\\"{term}\\"'
        for index, line in enumerate(lines, start=1):
            if quoted in line or escaped in line:
                return index
    for term in terms:
        pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(term)}(?![A-Za-z0-9_])")
        for index, line in enumerate(lines, start=1):
            if pattern.search(line):
                return index
    return None


def _location(
    project: ProjectData | None,
    finding: Finding,
    repo_root: Path,
    source_path: str | Path | None = None,
) -> tuple[str, int]:
    source = Path(project.source_path if project is not None else (source_path or "project"))
    source = source.resolve() if source.exists() else source
    fallback_file: Path | None = None
    terms = _search_terms(finding)
    for candidate in _candidate_files(project, source, finding):
        if not candidate.is_file():
            continue
        if fallback_file is None:
            fallback_file = candidate
        if candidate.suffix.lower() in {".epro", ".epro2", ".zip"}:
            continue
        try:
            lines = candidate.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        matched_line = _find_matching_line(lines, terms)
        if matched_line is not None:
            return _safe_uri(candidate, repo_root), matched_line
    selected = fallback_file or source
    if selected.is_dir():
        index_files = sorted(selected.glob("*.eprj3"))
        if index_files:
            selected = index_files[0]
    return _safe_uri(selected, repo_root), 1


def finding_fingerprint(finding: Finding, artifact_uri: str) -> str:
    payload = "|".join((finding.rule_id, finding.target, artifact_uri)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def sarif_dict(
    result: AuditResult,
    *,
    project: ProjectData | None = None,
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    source = Path(result.source_path)
    root = Path(repo_root).resolve() if repo_root is not None else _default_repo_root(source)
    rules = [_rule_descriptor(rule_id, metadata) for rule_id, metadata in RULE_CATALOG.items()]
    results: list[dict[str, Any]] = []
    for finding in result.findings:
        uri, line = _location(project, finding, root, result.source_path)
        message = f"{finding.title} [{finding.target}]：{finding.message} 建议：{finding.suggestion}"
        results.append(
            {
                "ruleId": finding.rule_id,
                "level": _rule_level(finding.severity),
                "message": {"text": message},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": uri},
                            "region": {"startLine": max(1, int(line))},
                        }
                    }
                ],
                "partialFingerprints": {"jlcGuardFindingHash/v1": finding_fingerprint(finding, uri)},
                "properties": {
                    "target": finding.target,
                    "category": finding.category,
                    "severity": finding.severity,
                    "suggestion": finding.suggestion,
                    "evidence": json.loads(json.dumps(finding.evidence, ensure_ascii=False, default=str)),
                },
            }
        )
    return {
        "$schema": SARIF_SCHEMA,
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "jlc-guard",
                        "version": __version__,
                        "informationUri": "https://github.com/z1749922757/jlc-guard",
                        "rules": rules,
                    }
                },
                "results": results,
            }
        ],
    }


def render_sarif(
    result: AuditResult,
    *,
    project: ProjectData | None = None,
    repo_root: str | Path | None = None,
) -> str:
    return json.dumps(sarif_dict(result, project=project, repo_root=repo_root), ensure_ascii=False, indent=2) + "\n"


to_sarif = sarif_dict
serialize_sarif = render_sarif
build_sarif = sarif_dict
