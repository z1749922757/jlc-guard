"""Git pre-commit project discovery and local hook installation."""

from __future__ import annotations

import shlex
import subprocess
from pathlib import Path
from typing import Iterable

from .parser import ProjectParseError, load_project
from .rules import run_audit

PROJECT_SUFFIXES = {".esch2", ".epcb2", ".epru", ".esch", ".epcb", ".epro", ".epro2"}


def _project_root_for_path(path: Path) -> Path | None:
    if path.is_file() and path.suffix.lower() in {".epro", ".epro2"}:
        return path
    current = path if path.is_dir() else path.parent
    for candidate in (current, *current.parents):
        if ".jlc-guard-snapshots" in candidate.parts:
            continue
        if candidate.suffix.lower() == ".eprj3" and candidate.is_dir():
            return candidate
        if any(item.is_file() for item in candidate.glob("*.eprj3")):
            return candidate
    return None


def resolve_projects(files: Iterable[str | Path], repo_root: str | Path | None = None) -> list[Path]:
    """Map changed EasyEDA files to unique enclosing `.eprj3` directories."""
    root = Path(repo_root or Path.cwd()).resolve()
    projects: dict[str, Path] = {}
    for raw in files:
        path = Path(raw)
        if not path.is_absolute():
            path = root / path
        try:
            path = path.resolve()
        except OSError:
            continue
        if ".jlc-guard-snapshots" in path.parts:
            continue
        if path.is_file() and path.suffix.lower() not in PROJECT_SUFFIXES and path.suffix.lower() != ".eprj3":
            continue
        project = _project_root_for_path(path)
        if project is not None:
            projects[str(project)] = project
    return [projects[key] for key in sorted(projects)]


def staged_files(repo_root: str | Path | None = None) -> list[str]:
    root = Path(repo_root or Path.cwd())
    completed = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or "git diff --cached failed")
    return [line.strip() for line in completed.stdout.splitlines() if line.strip()]


def run_pre_commit(
    files: Iterable[str | Path] | None = None,
    *,
    staged: bool = False,
    strict: bool = False,
    profile: str | None = None,
    config_path: str | Path | None = None,
    baseline_path: str | Path | None = None,
    no_baseline: bool = False,
    repo_root: str | Path | None = None,
) -> tuple[int, list[dict[str, object]]]:
    root = Path(repo_root or Path.cwd()).resolve()
    selected = list(files or [])
    if staged or not selected:
        selected = staged_files(root)
    projects = resolve_projects(selected, root)
    reports: list[dict[str, object]] = []
    failed = False
    for project in projects:
        effective_baseline: Path | None = None
        if not no_baseline:
            if baseline_path:
                effective_baseline = Path(baseline_path)
                if not effective_baseline.is_absolute():
                    effective_baseline = (root / effective_baseline).resolve()
            else:
                candidate = project / ".jlc-guard-baseline.json"
                if candidate.is_file():
                    effective_baseline = candidate
        try:
            audit = run_audit(
                load_project(project),
                strict=strict,
                config_path=config_path,
                profile=profile,
                baseline_path=effective_baseline,
            )
            reports.append(
                {
                    "project": str(project),
                    "passed": audit.passed,
                    "score": audit.score,
                    "new_findings": len(audit.findings),
                    "baseline": str(effective_baseline) if effective_baseline else "",
                }
            )
            print(f"jlc-guard: {project} {'PASS' if audit.passed else 'FAIL'} score={audit.score} findings={len(audit.findings)}")
            failed = failed or not audit.passed
        except (ProjectParseError, ValueError, RuntimeError) as exc:
            reports.append({"project": str(project), "passed": False, "error": str(exc)})
            print(f"jlc-guard: {project} ERROR {exc}")
            failed = True
    return (2 if failed else 0), reports


def install_hook(
    repo_dir: str | Path | None = None,
    *,
    strict: bool = False,
    profile: str | None = None,
    config_path: str | Path | None = None,
) -> Path:
    root = Path(repo_dir or Path.cwd()).resolve()
    git_dir = root / ".git"
    if not git_dir.exists():
        raise ValueError(f"not a Git repository: {root}")
    hook_dir = git_dir / "hooks"
    if git_dir.is_file():
        completed = subprocess.run(
            ["git", "rev-parse", "--git-path", "hooks"],
            cwd=root,
            check=False,
            capture_output=True,
            text=True,
        )
        if completed.returncode == 0 and completed.stdout.strip():
            hook_dir = Path(completed.stdout.strip())
            if not hook_dir.is_absolute():
                hook_dir = root / hook_dir
    hook_dir.mkdir(parents=True, exist_ok=True)
    options: list[str] = ["--staged"]
    if strict:
        options.append("--strict")
    if profile:
        options.extend(["--profile", profile])
    if config_path:
        options.extend(["--config", str(config_path)])
    command = "python -m jlc_guard pre-commit " + " ".join(shlex.quote(item) for item in options)
    destination = hook_dir / "pre-commit"
    destination.write_text("#!/bin/sh\nexec " + command + "\n", encoding="utf-8")
    try:
        destination.chmod(destination.stat().st_mode | 0o111)
    except OSError:
        pass
    return destination
