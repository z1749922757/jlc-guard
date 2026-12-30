"""Core data models for EasyEDA Pro projects, findings, diffs, and fix plans."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


def _legacy_record(record: Any, *internal: str) -> dict[str, Any]:
    """Keep audit-only PCB geometry out of the original serialized model schema."""
    values = asdict(record)
    for key in internal:
        del values[key]
    return values


def is_ignore_attribute(key: str) -> bool:
    return key.strip().lower().replace("-", "_").replace(":", "_") == "jlc_guard_ignore"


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
    instance_id: str = ""
    part_id: str = ""
    source_doc: str = "sch"  # "sch" | "pcb" | "merged"
    doc_group: str = ""  # schematic folder or pcb file name for per-board scoping
    add_into_bom: bool = True
    convert_to_pcb: bool = True
    pcb_x: float = 0.0
    pcb_y: float = 0.0
    has_pcb_pos: bool = False
    pcb_group: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _legacy_record(self, "pcb_x", "pcb_y", "has_pcb_pos", "pcb_group")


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
    start_x: float = 0.0
    start_y: float = 0.0
    end_x: float = 0.0
    end_y: float = 0.0
    has_geometry: bool = False
    pcb_group: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _legacy_record(self, "start_x", "start_y", "end_x", "end_y", "has_geometry", "pcb_group")


@dataclass
class BoardOutlineSegment:
    start_x: float
    start_y: float
    end_x: float
    end_y: float
    sweep_deg: float = 0.0
    pcb_group: str = ""


@dataclass
class Via:
    primitive_id: str
    net_name: str
    diameter_mil: float = 24.0
    drill_mil: float = 12.0
    x: float = 0.0
    y: float = 0.0
    pcb_group: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _legacy_record(self, "pcb_group")


@dataclass
class Pad:
    primitive_id: str
    net_name: str
    layer_id: int = 1
    num: str = ""
    center_x: float = 0.0
    center_y: float = 0.0
    width_mil: float = 0.0
    height_mil: float = 0.0
    hole_width_mil: float = 0.0
    parent_id: str = ""
    designator: str = ""
    pad_type: str = ""
    angle_deg: float = 0.0
    radius_mil: float = 0.0
    pcb_group: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _legacy_record(self, "pad_type", "angle_deg", "radius_mil", "pcb_group")


@dataclass
class SilkscreenItem:
    primitive_id: str
    layer_id: int
    x: float
    y: float
    text: str
    font_size_mil: float = 40.0
    pcb_group: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _legacy_record(self, "pcb_group")


@dataclass
class SilkscreenOverlap:
    silkscreen_id: str
    text: str
    pad_id: str
    pad_net: str
    layer_id: int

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
    pads: list[Pad] = field(default_factory=list)
    silkscreen_items: list[SilkscreenItem] = field(default_factory=list)
    silkscreen_overlaps: list[SilkscreenOverlap] = field(default_factory=list)
    design_rules: DesignRules = field(default_factory=DesignRules)
    warnings: list[str] = field(default_factory=list)
    files_parsed: list[str] = field(default_factory=list)
    pcb_title: str = ""
    silkscreen_on_pad_count: int = 0
    unplaced_components: list[str] = field(default_factory=list)
    sch_designators: list[str] = field(default_factory=list)
    pcb_designators: list[str] = field(default_factory=list)
    sch_designators_by_group: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    pcb_designators_by_group: dict[str, list[str]] = field(default_factory=dict)
    has_schematic: bool = False
    has_pcb: bool = False
    format_dialect: str = "v3_log"  # "v3_log" | "v2_array" | "mixed"
    ticket_deletions: int = 0
    board_outline_segments: list[BoardOutlineSegment] = field(default_factory=list)
    pcb_primitive_groups: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source_path": self.source_path,
            "source_format": self.source_format,
            "format_dialect": self.format_dialect,
            "version": self.version,
            "pcb_title": self.pcb_title,
            "has_schematic": self.has_schematic,
            "has_pcb": self.has_pcb,
            "ticket_deletions": self.ticket_deletions,
            "component_count": len(self.components),
            "net_count": len(self.nets),
            "track_count": len(self.tracks),
            "via_count": len(self.vias),
            "pad_count": len(self.pads),
            "silkscreen_count": len(self.silkscreen_items),
            "silkscreen_on_pad_count": self.silkscreen_on_pad_count,
            "design_rules": self.design_rules.to_dict(),
            "files_parsed": self.files_parsed,
            "warnings": self.warnings,
            "components": [c.to_dict() for c in self.components],
            "nets": {k: [n.to_dict() for n in v] for k, v in self.nets.items()},
            "tracks": [t.to_dict() for t in self.tracks],
            "vias": [v.to_dict() for v in self.vias],
            "pads": [p.to_dict() for p in self.pads],
            "silkscreen_items": [s.to_dict() for s in self.silkscreen_items],
            "silkscreen_overlaps": [o.to_dict() for o in self.silkscreen_overlaps],
            "sch_designators": list(self.sch_designators),
            "pcb_designators": list(self.pcb_designators),
            "unplaced_components": list(self.unplaced_components),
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
    automatable: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
