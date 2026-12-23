"""Semantic diff engine for EasyEDA Pro projects (.eprj3 / .epro)."""

from __future__ import annotations

from typing import Any

from .models import Component, ProjectData


def _comp_fingerprint(comp: Component) -> dict[str, Any]:
    return {
        "value": comp.value,
        "footprint": comp.footprint,
        "lcsc_part": comp.lcsc_part,
        "manufacturer_part": comp.manufacturer_part,
        "dnp": comp.dnp,
    }


def _net_pin_set(project: ProjectData, net_name: str) -> set[str]:
    return {f"{c.designator}.{c.pin}" if c.pin else c.designator for c in project.nets.get(net_name, [])}


def diff_projects(old: ProjectData, new: ProjectData) -> dict[str, Any]:
    """Compute a human-readable semantic diff between two revisions of a hardware project."""
    old_comps = {c.designator: c for c in old.components}
    new_comps = {c.designator: c for c in new.components}

    added_components = [
        {"designator": d, **_comp_fingerprint(new_comps[d])}
        for d in sorted(set(new_comps) - set(old_comps))
    ]
    removed_components = [
        {"designator": d, **_comp_fingerprint(old_comps[d])}
        for d in sorted(set(old_comps) - set(new_comps))
    ]

    modified_components: list[dict[str, Any]] = []
    for des in sorted(set(old_comps) & set(new_comps)):
        before = _comp_fingerprint(old_comps[des])
        after = _comp_fingerprint(new_comps[des])
        changes = {
            k: {"before": before[k], "after": after[k]}
            for k in before
            if before[k] != after[k]
        }
        if changes:
            modified_components.append({"designator": des, "changes": changes})

    old_nets = set(old.nets)
    new_nets = set(new.nets)
    added_nets = sorted(new_nets - old_nets)
    removed_nets = sorted(old_nets - new_nets)
    modified_nets: list[dict[str, Any]] = []
    for net in sorted(old_nets & new_nets):
        b_pins = _net_pin_set(old, net)
        a_pins = _net_pin_set(new, net)
        if b_pins != a_pins:
            modified_nets.append(
                {
                    "net_name": net,
                    "added_pins": sorted(a_pins - b_pins),
                    "removed_pins": sorted(b_pins - a_pins),
                }
            )

    old_min_track = min((t.width_mil for t in old.tracks), default=0.0)
    new_min_track = min((t.width_mil for t in new.tracks), default=0.0)
    old_min_drill = min((v.drill_mil for v in old.vias), default=0.0)
    new_min_drill = min((v.drill_mil for v in new.vias), default=0.0)

    pcb_stats = {
        "track_count": {"before": len(old.tracks), "after": len(new.tracks)},
        "via_count": {"before": len(old.vias), "after": len(new.vias)},
        "min_track_width_mil": {"before": round(old_min_track, 2), "after": round(new_min_track, 2)},
        "min_via_drill_mil": {"before": round(old_min_drill, 2), "after": round(new_min_drill, 2)},
        "silkscreen_on_pad_count": {
            "before": old.silkscreen_on_pad_count,
            "after": new.silkscreen_on_pad_count,
        },
    }

    has_changes = bool(
        added_components
        or removed_components
        or modified_components
        or added_nets
        or removed_nets
        or modified_nets
        or len(old.tracks) != len(new.tracks)
        or len(old.vias) != len(new.vias)
        or old_min_track != new_min_track
        or old_min_drill != new_min_drill
    )

    return {
        "old_project": old.name,
        "new_project": new.name,
        "old_path": old.source_path,
        "new_path": new.source_path,
        "has_changes": has_changes,
        "summary": {
            "components_added": len(added_components),
            "components_removed": len(removed_components),
            "components_modified": len(modified_components),
            "nets_added": len(added_nets),
            "nets_removed": len(removed_nets),
            "nets_modified": len(modified_nets),
        },
        "components": {
            "added": added_components,
            "removed": removed_components,
            "modified": modified_components,
        },
        "nets": {
            "added": added_nets,
            "removed": removed_nets,
            "modified": modified_nets,
        },
        "pcb_stats": pcb_stats,
    }


def render_diff_markdown(diff: dict[str, Any]) -> str:
    """Format a semantic diff payload as clean Chinese Markdown."""
    s = diff["summary"]
    lines = [
        f"# 语义 Diff 报告：{diff['old_project']} → {diff['new_project']}",
        "",
        f"- 基线工程：`{diff['old_path']}`",
        f"- 目标工程：`{diff['new_path']}`",
        f"- 器件变更：+{s['components_added']} / -{s['components_removed']} / ~{s['components_modified']}",
        f"- 网络变更：+{s['nets_added']} / -{s['nets_removed']} / ~{s['nets_modified']}",
        "",
    ]

    if diff["components"]["added"]:
        lines.append("## 新增器件")
        for c in diff["components"]["added"]:
            lines.append(f"- `{c['designator']}`：{c['value'] or '-'} | {c['footprint'] or '-'} | LCSC: `{c['lcsc_part'] or '未填'}`")
        lines.append("")

    if diff["components"]["removed"]:
        lines.append("## 删除器件")
        for c in diff["components"]["removed"]:
            lines.append(f"- `{c['designator']}`：{c['value'] or '-'} | {c['footprint'] or '-'}")
        lines.append("")

    if diff["components"]["modified"]:
        lines.append("## 修改器件")
        for item in diff["components"]["modified"]:
            parts = [f"{k}: `{v['before']}` → `{v['after']}`" for k, v in item["changes"].items()]
            lines.append(f"- `{item['designator']}`：" + "，".join(parts))
        lines.append("")

    if diff["nets"]["added"] or diff["nets"]["removed"] or diff["nets"]["modified"]:
        lines.append("## 网络变更")
        for net in diff["nets"]["added"]:
            lines.append(f"- 新增网络 `{net}`")
        for net in diff["nets"]["removed"]:
            lines.append(f"- 删除网络 `{net}`")
        for item in diff["nets"]["modified"]:
            lines.append(
                f"- 修改网络 `{item['net_name']}`：新增连接 {item['added_pins'] or '无'}，移除连接 {item['removed_pins'] or '无'}"
            )
        lines.append("")

    lines.extend(
        [
            "## PCB 指标对比",
            "| 指标 | 基线 | 目标 |",
            "| --- | --- | --- |",
        ]
    )
    labels = {
        "track_count": "走线数量",
        "via_count": "过孔数量",
        "min_track_width_mil": "最小线宽 (mil)",
        "min_via_drill_mil": "最小过孔孔径 (mil)",
        "silkscreen_on_pad_count": "丝印上焊盘数",
    }
    for key, label in labels.items():
        stat = diff["pcb_stats"][key]
        lines.append(f"| {label} | {stat['before']} | {stat['after']} |")

    return "\n".join(lines) + "\n"
