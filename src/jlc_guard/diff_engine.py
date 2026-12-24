"""Semantic diff engine for EasyEDA Pro projects (.eprj3 / .epro)."""

from __future__ import annotations

from collections import Counter, defaultdict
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


def _group_components(components: list[Component]) -> dict[str, list[Component]]:
    grouped: dict[str, list[Component]] = defaultdict(list)
    for c in components:
        grouped[c.designator].append(c)
    return grouped


def diff_projects(old: ProjectData, new: ProjectData) -> dict[str, Any]:
    """Compute a human-readable semantic diff between two revisions of a hardware project."""
    old_grouped = _group_components(old.components)
    new_grouped = _group_components(new.components)

    old_keys = set(old_grouped)
    new_keys = set(new_grouped)

    added_components = [
        {"designator": d, **_comp_fingerprint(new_grouped[d][0]), "count": len(new_grouped[d])}
        for d in sorted(new_keys - old_keys)
    ]
    removed_components = [
        {"designator": d, **_comp_fingerprint(old_grouped[d][0]), "count": len(old_grouped[d])}
        for d in sorted(old_keys - new_keys)
    ]

    modified_components: list[dict[str, Any]] = []
    for des in sorted(old_keys & new_keys):
        before_list = old_grouped[des]
        after_list = new_grouped[des]
        before = _comp_fingerprint(before_list[0])
        after = _comp_fingerprint(after_list[0])
        changes: dict[str, dict[str, Any]] = {
            k: {"before": before[k], "after": after[k]}
            for k in before
            if before[k] != after[k]
        }
        if len(before_list) != len(after_list):
            changes["instance_count"] = {"before": len(before_list), "after": len(after_list)}
        if changes:
            modified_components.append({"designator": des, "changes": changes})

    old_dup_counts = {d: c for d, c in Counter(c.designator for c in old.components).items() if c > 1}
    new_dup_counts = {d: c for d, c in Counter(c.designator for c in new.components).items() if c > 1}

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

    # Track-level diff by primitive_id
    old_tracks = {t.primitive_id: t for t in old.tracks}
    new_tracks = {t.primitive_id: t for t in new.tracks}
    modified_tracks: list[dict[str, Any]] = []
    for tid in sorted(set(old_tracks) & set(new_tracks)):
        ot, nt = old_tracks[tid], new_tracks[tid]
        t_changes: dict[str, dict[str, Any]] = {}
        if ot.width_mil != nt.width_mil:
            t_changes["width_mil"] = {"before": round(ot.width_mil, 2), "after": round(nt.width_mil, 2)}
        if ot.layer != nt.layer:
            t_changes["layer"] = {"before": ot.layer, "after": nt.layer}
        if ot.net_name != nt.net_name:
            t_changes["net_name"] = {"before": ot.net_name, "after": nt.net_name}
        if round(ot.length_mil, 2) != round(nt.length_mil, 2):
            t_changes["length_mil"] = {"before": round(ot.length_mil, 2), "after": round(nt.length_mil, 2)}
        if t_changes:
            modified_tracks.append({"primitive_id": tid, "changes": t_changes})

    # Via-level diff by primitive_id
    old_vias = {v.primitive_id: v for v in old.vias}
    new_vias = {v.primitive_id: v for v in new.vias}
    modified_vias: list[dict[str, Any]] = []
    for vid in sorted(set(old_vias) & set(new_vias)):
        ov, nv = old_vias[vid], new_vias[vid]
        v_changes: dict[str, dict[str, Any]] = {}
        if ov.drill_mil != nv.drill_mil:
            v_changes["drill_mil"] = {"before": round(ov.drill_mil, 2), "after": round(nv.drill_mil, 2)}
        if ov.diameter_mil != nv.diameter_mil:
            v_changes["diameter_mil"] = {"before": round(ov.diameter_mil, 2), "after": round(nv.diameter_mil, 2)}
        if ov.net_name != nv.net_name:
            v_changes["net_name"] = {"before": ov.net_name, "after": nv.net_name}
        if v_changes:
            modified_vias.append({"primitive_id": vid, "changes": v_changes})

    # Design rules diff
    old_rules = old.design_rules.to_dict()
    new_rules = new.design_rules.to_dict()
    design_rule_changes = {
        k: {"before": old_rules[k], "after": new_rules[k]}
        for k in old_rules
        if old_rules[k] != new_rules[k]
    }

    old_min_track = min((t.width_mil for t in old.tracks), default=0.0)
    new_min_track = min((t.width_mil for t in new.tracks), default=0.0)
    old_min_drill = min((v.drill_mil for v in old.vias), default=0.0)
    new_min_drill = min((v.drill_mil for v in new.vias), default=0.0)

    pcb_stats = {
        "track_count": {"before": len(old.tracks), "after": len(new.tracks)},
        "via_count": {"before": len(old.vias), "after": len(new.vias)},
        "pad_count": {"before": len(old.pads), "after": len(new.pads)},
        "min_track_width_mil": {"before": round(old_min_track, 2), "after": round(new_min_track, 2)},
        "min_via_drill_mil": {"before": round(old_min_drill, 2), "after": round(new_min_drill, 2)},
        "silkscreen_on_pad_count": {
            "before": old.silkscreen_on_pad_count,
            "after": new.silkscreen_on_pad_count,
        },
        "unplaced_count": {
            "before": len(old.unplaced_components),
            "after": len(new.unplaced_components),
        },
    }

    has_changes = bool(
        added_components
        or removed_components
        or modified_components
        or added_nets
        or removed_nets
        or modified_nets
        or modified_tracks
        or modified_vias
        or design_rule_changes
        or len(old.tracks) != len(new.tracks)
        or len(old.vias) != len(new.vias)
        or len(old.pads) != len(new.pads)
        or old_min_track != new_min_track
        or old_min_drill != new_min_drill
        or old.silkscreen_on_pad_count != new.silkscreen_on_pad_count
        or sorted(old.unplaced_components) != sorted(new.unplaced_components)
        or old_dup_counts != new_dup_counts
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
            "tracks_modified": len(modified_tracks),
            "vias_modified": len(modified_vias),
            "design_rules_changed": len(design_rule_changes),
        },
        "components": {
            "added": added_components,
            "removed": removed_components,
            "modified": modified_components,
        },
        "duplicate_designators": {
            "before": old_dup_counts,
            "after": new_dup_counts,
        },
        "nets": {
            "added": added_nets,
            "removed": removed_nets,
            "modified": modified_nets,
        },
        "tracks": {
            "added": sorted(set(new_tracks) - set(old_tracks)),
            "removed": sorted(set(old_tracks) - set(new_tracks)),
            "modified": modified_tracks,
        },
        "vias": {
            "added": sorted(set(new_vias) - set(old_vias)),
            "removed": sorted(set(old_vias) - set(new_vias)),
            "modified": modified_vias,
        },
        "unplaced_components": {
            "before": sorted(old.unplaced_components),
            "after": sorted(new.unplaced_components),
        },
        "design_rules": design_rule_changes,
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
        f"- 是否存在变更：**{'是' if diff['has_changes'] else '否'}**",
        f"- 器件变更：+{s['components_added']} / -{s['components_removed']} / ~{s['components_modified']}",
        f"- 网络变更：+{s['nets_added']} / -{s['nets_removed']} / ~{s['nets_modified']}",
        f"- 走线/过孔修改：~{s['tracks_modified']} 走线 / ~{s['vias_modified']} 过孔 / ~{s['design_rules_changed']} 设计规则",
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

    if diff["tracks"]["modified"] or diff["vias"]["modified"]:
        lines.append("## 走线与过孔变更")
        for item in diff["tracks"]["modified"]:
            parts = [f"{k}: `{v['before']}` → `{v['after']}`" for k, v in item["changes"].items()]
            lines.append(f"- 走线 `{item['primitive_id']}`：" + "，".join(parts))
        for item in diff["vias"]["modified"]:
            parts = [f"{k}: `{v['before']}` → `{v['after']}`" for k, v in item["changes"].items()]
            lines.append(f"- 过孔 `{item['primitive_id']}`：" + "，".join(parts))
        lines.append("")

    if diff["design_rules"]:
        lines.append("## 设计规则变更")
        for k, v in diff["design_rules"].items():
            lines.append(f"- `{k}`：`{v['before']}` → `{v['after']}`")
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
        "pad_count": "焊盘数量",
        "min_track_width_mil": "最小线宽 (mil)",
        "min_via_drill_mil": "最小过孔孔径 (mil)",
        "silkscreen_on_pad_count": "丝印上焊盘数",
        "unplaced_count": "未放置器件数",
    }
    for key, label in labels.items():
        stat = diff["pcb_stats"][key]
        lines.append(f"| {label} | {stat['before']} | {stat['after']} |")

    return "\n".join(lines) + "\n"
