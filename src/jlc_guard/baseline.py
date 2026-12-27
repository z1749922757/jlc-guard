"""Deterministic finding baselines for incremental hardware audits."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from . import __version__
from .models import AuditResult, Finding


class BaselineError(ValueError):
    """Raised when a baseline file or project cannot be read or parsed."""


def finding_key(finding: Finding | dict[str, Any]) -> tuple[str, str]:
    """Return the stable identity used to compare findings across revisions."""
    if isinstance(finding, Finding):
        return finding.rule_id, finding.target
    return str(finding.get("rule_id", "")), str(finding.get("target", ""))


def _finding_record(finding: Finding | dict[str, Any]) -> dict[str, Any]:
    if isinstance(finding, Finding):
        return {
            "rule_id": finding.rule_id,
            "target": finding.target,
            "severity": finding.severity,
            "title": finding.title,
        }
    return {
        "rule_id": str(finding.get("rule_id", "")),
        "target": str(finding.get("target", "")),
        "severity": str(finding.get("severity", "")),
        "title": str(finding.get("title", "")),
    }


def baseline_payload(result: AuditResult) -> dict[str, Any]:
    """Build a clean, deterministic JSON baseline from active findings."""
    findings = sorted((_finding_record(item) for item in result.findings), key=lambda item: (
        item["rule_id"], item["target"], item["severity"], item["title"]
    ))
    return {
        "version": __version__,
        "profile": result.metrics.get("profile", "standard"),
        "project_name": result.project_name,
        "findings": findings,
    }


def save_baseline(result: AuditResult, path: str | Path) -> Path:
    """Write a stable baseline snapshot and return its resolved path."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(baseline_payload(result), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return destination


def _json_baseline(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BaselineError(f"无法读取基线 JSON {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise BaselineError(f"基线 JSON 必须是对象: {path}")
    candidate = payload.get("findings")
    if candidate is None and isinstance(payload.get("audit"), dict):
        candidate = payload["audit"].get("findings")
    if not isinstance(candidate, list):
        raise BaselineError(f"基线 JSON 缺少 findings 列表: {path}")
    findings = [_finding_record(item) for item in candidate if isinstance(item, dict)]
    return findings, payload


def load_baseline(
    path: str | Path,
    *,
    strict: bool = False,
    config_path: str | Path | None = None,
    profile: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Load either a JSON snapshot/audit result or an EasyEDA project baseline."""
    source = Path(path)
    if not source.exists():
        raise BaselineError(f"基线路径不存在: {source}")
    if source.is_file() and source.suffix.lower() == ".json":
        return _json_baseline(source)

    from .parser import load_project
    from .rules import run_audit

    baseline_project = load_project(source)
    result = run_audit(baseline_project, strict=strict, config_path=config_path, profile=profile)
    return [_finding_record(item) for item in result.findings], {
        "version": __version__,
        "profile": result.metrics.get("profile", profile or "standard"),
        "project_name": result.project_name,
        "findings": [item.to_dict() for item in result.findings],
        "audit_result": result,
    }


def apply_baseline(
    result: AuditResult,
    baseline_findings: list[dict[str, Any] | Finding] | str | Path | None = None,
    *,
    baseline_path: str | Path | None = None,
) -> AuditResult:
    """Filter pre-existing findings and annotate suppression/resolution metrics."""
    if isinstance(baseline_findings, (str, Path)):
        baseline_path = baseline_findings
        baseline_findings, _ = load_baseline(baseline_path)
    elif baseline_findings is None:
        if baseline_path is None:
            raise ValueError("baseline findings or baseline_path is required")
        baseline_findings, _ = load_baseline(baseline_path)
    available = Counter(finding_key(item) for item in baseline_findings)
    suppressed: list[dict[str, Any]] = []
    new_findings: list[Finding] = []
    for finding in result.findings:
        key = finding_key(finding)
        if available[key]:
            available[key] -= 1
            suppressed.append(finding.to_dict())
        else:
            new_findings.append(finding)

    resolved: list[dict[str, Any]] = []
    waived_available = Counter(
        finding_key(item) for item in result.metrics.get("waived_findings", []) if isinstance(item, dict)
    )
    for item in baseline_findings:
        key = finding_key(item)
        if waived_available[key] and available[key]:
            waived_available[key] -= 1
            available[key] -= 1
            continue
        if available[key]:
            available[key] -= 1
        else:
            continue
        resolved.append(_finding_record(item))

    severity_penalty = {"critical": 15, "warning": 5, "info": 1}
    rule_caps = {"critical": 45, "warning": 20, "info": 5}
    penalty_by_rule: dict[str, int] = {}
    for finding in new_findings:
        penalty_by_rule[finding.rule_id] = min(
            rule_caps.get(finding.severity, 10),
            penalty_by_rule.get(finding.rule_id, 0) + severity_penalty.get(finding.severity, 1),
        )
    summary = {"critical": 0, "warning": 0, "info": 0}
    for finding in new_findings:
        summary[finding.severity] = summary.get(finding.severity, 0) + 1
    strict = bool(result.metrics.get("strict", False))
    metrics = dict(result.metrics)
    metrics.update(
        {
            "baseline_path": str(baseline_path) if baseline_path is not None else "",
            "baseline_suppressed_count": len(suppressed),
            "baseline_resolved_count": len(resolved),
            "baseline_suppressed_findings": suppressed,
            "baseline_resolved_findings": resolved,
        }
    )
    return AuditResult(
        project_name=result.project_name,
        source_path=result.source_path,
        source_format=result.source_format,
        score=max(0, 100 - sum(penalty_by_rule.values())),
        passed=summary["critical"] == 0 and (summary["warning"] == 0 if strict else True),
        summary=summary,
        findings=new_findings,
        metrics=metrics,
        warnings=list(result.warnings),
    )


def apply_baseline_path(
    result: AuditResult,
    path: str | Path,
    *,
    strict: bool = False,
    config_path: str | Path | None = None,
    profile: str | None = None,
) -> AuditResult:
    findings, _ = load_baseline(path, strict=strict, config_path=config_path, profile=profile)
    return apply_baseline(result, findings, baseline_path=path)
