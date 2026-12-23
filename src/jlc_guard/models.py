"""Core data models for EasyEDA Pro projects, findings, diffs, and fix plans."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Component:
    designator: str
    value: str = ""
    footprint: str = ""
    lcsc_part: str = ""
    manufacturer_part: str = ""
    category: str = ""
    sheet: str = ""
    x: float = 0.0
    y: float = 0.0
    dnp: bool = False
    pins: list[str] = field(default_factory=list)
    attributes: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class NetConnection:
    net_name: str
    designator: str
    pin: str = ""
    sheet: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Track:
    primitive_id: str
    net_name: str
    layer: int = 1
    width_mil: float = 10.0
    length_mil: float = 0.0
    is_power: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Via:
    primitive_id: str
    net_name: str
    diameter_mil: float = 24.0
    drill_mil: float = 12.0
    x: float = 0.0
    y: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DesignRules:
    min_track_width_mil: float = 5.0
    min_power_track_width_mil: float = 12.0
    min_clearance_mil: float = 5.0
    min_via_drill_mil: float = 11.81  # ~0.30 mm JLC standard
    min_via_diameter_mil: float = 19.69  # ~0.50 mm
    min_annular_ring_mil: float = 3.94  # ~0.10 mm
    board_layers: int = 2
    board_width_mm: float = 0.0
    board_height_mm: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ProjectData:
    name: str
    source_path: str
    source_format: str  # "eprj3" | "epro"
    version: str = "3.0"
    components: list[Component] = field(default_factory=list)
    nets: dict[str, list[NetConnection]] = field(default_factory=dict)
    tracks: list[Track] = field(default_factory=list)
    vias: list[Via] = field(default_factory=list)
    design_rules: DesignRules = field(default_factory=DesignRules)
    warnings: list[str] = field(default_factory=list)
    files_parsed: list[str] = field(default_factory=list)
    pcb_title: str = ""
    silkscreen_on_pad_count: int = 0
    unplaced_components: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source_path": self.source_path,
            "source_format": self.source_format,
            "version": self.version,
            "pcb_title": self.pcb_title,
            "component_count": len(self.components),
            "net_count": len(self.nets),
            "track_count": len(self.tracks),
            "via_count": len(self.vias),
            "design_rules": self.design_rules.to_dict(),
            "files_parsed": self.files_parsed,
            "warnings": self.warnings,
            "components": [c.to_dict() for c in self.components],
            "nets": {k: [n.to_dict() for n in v] for k, v in self.nets.items()},
            "tracks": [t.to_dict() for t in self.tracks],
            "vias": [v.to_dict() for v in self.vias],
            "silkscreen_on_pad_count": self.silkscreen_on_pad_count,
            "unplaced_components": self.unplaced_components,
        }


@dataclass
class Finding:
    rule_id: str
    severity: str  # "critical" | "warning" | "info"
    category: str  # "ERC" | "DFM" | "BOM" | "SI/PI" | "QUALITY"
    title: str
    message: str
    target: str
    suggestion: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AuditResult:
    project_name: str
    source_path: str
    source_format: str
    score: int
    passed: bool
    summary: dict[str, int]
    findings: list[Finding]
    metrics: dict[str, Any]
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_name": self.project_name,
            "source_path": self.source_path,
            "source_format": self.source_format,
            "score": self.score,
            "passed": self.passed,
            "summary": self.summary,
            "metrics": self.metrics,
            "warnings": self.warnings,
            "findings": [f.to_dict() for f in self.findings],
        }


@dataclass
class FixAction:
    action_id: str
    rule_id: str
    risk: str  # "low" | "medium" | "high"
    target: str
    description: str
    impact_scope: str
    verification_basis: str
    easyeda_js: str
    rollback_note: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
