"""Generate reproducible EasyEDA Pro V3 & V2 sample projects for jlc-guard.

All V3 samples strictly follow the official `easyeda/easyeda-format-skill` format:
- `DOCHEAD` headers (`SCH_PAGE` / `PCB`)
- Append-only `outer||inner|` log records with `ticket` updates & `||""|` tombstones
- `COMPONENT` + child `ATTR` (`parentId` linkage)
- `LINE` (`layerId`, `startX`, `startY`, `endX`, `endY`, `width`)
- `VIA` (`centerX`, `centerY`, `holeDiameter`, `viaDiameter`)
- `PAD` (`defaultPad`, `hole`, `centerX`, `centerY`, `layerId`, `num`, `netName`)
- `PAD_NET`, `NET`, `STRING` (real silkscreen-on-pad geometry)

Case 5 generates an authentic EasyEDA Pro V2 `.epro` archive (`SHEET/*.esch`, `PCB/*.epcb`).
"""

from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"


def rec(rec_type: str, rec_id: str, ticket: int, inner: dict | str) -> str:
    outer = {"type": rec_type, "id": rec_id, "ticket": ticket}
    if inner == "":
        return f"{json.dumps(outer, ensure_ascii=False)}||\"\"|"
    return f"{json.dumps(outer, ensure_ascii=False)}||{json.dumps(inner, ensure_ascii=False)}|"


def dochead(doc_type: str, uuid_str: str) -> str:
    return (
        '{"type":"DOCHEAD","ticket":1}||'
        + json.dumps({"docType": doc_type, "client": "jlc-guard-sample", "uuid": uuid_str, "version": 1}, ensure_ascii=False)
        + "|"
    )


def sch_comp(comp_id: str, ticket: int, x: float, y: float, attrs: dict[str, object]) -> list[str]:
    lines = [
        rec("COMPONENT", comp_id, ticket, {"partId": f"p_{comp_id}", "x": x, "y": y, "rotation": 0, "isMirror": False, "attrs": {}, "zIndex": 1, "groupId": "", "locked": False})
    ]
    t = ticket + 1
    for idx, (k, v) in enumerate(attrs.items()):
        lines.append(
            rec(
                "ATTR",
                f"{comp_id}_a{idx}",
                t,
                {
                    "parentId": comp_id,
                    "key": k,
                    "value": v,
                    "keyVisible": False,
                    "valueVisible": k in {"Designator", "Value"},
                    "x": x,
                    "y": y,
                    "fontSize": 20,
                    "zIndex": idx + 2,
                },
            )
        )
        t += 1
    return lines


def pcb_comp(comp_id: str, ticket: int, x: float, y: float, designator: str, footprint: str = "", silk_x: float | None = None, silk_y: float | None = None, silk_layer: int = 3) -> list[str]:
    lines = [
        rec("COMPONENT", comp_id, ticket, {"partitionId": designator, "groupId": "0", "x": x, "y": y, "rotation": 0, "isMirror": False, "attrs": {}, "zIndex": 4, "layerId": 1, "locked": False, "angle": 0, "footprintPrimitives": False}),
        rec("ATTR", f"{comp_id}_des", ticket + 1, {
            "parentId": comp_id, "layerId": silk_layer,
            "x": x if silk_x is None else silk_x,
            "y": (y + 120) if silk_y is None else silk_y,
            "key": "Designator", "value": designator,
            "keyVisible": False, "valueVisible": True, "fontSize": 40, "strokeWidth": 6,
        }),
    ]
    if footprint:
        lines.append(rec("ATTR", f"{comp_id}_fp", ticket + 2, {
            "parentId": comp_id, "layerId": 0, "x": None, "y": None,
            "key": "Footprint", "value": footprint, "keyVisible": False, "valueVisible": False,
        }))
    return lines


def pad_rec(pad_id: str, ticket: int, parent_id: str, net_name: str, num: str, cx: float, cy: float, w: float = 40, h: float = 40, layer_id: int = 1, hole_w: float = 0) -> str:
    return rec("PAD", pad_id, ticket, {
        "partitionId": "", "groupId": "0", "parentId": parent_id, "netName": net_name,
        "layerId": layer_id, "num": num, "centerX": cx, "centerY": cy, "padAngle": 0,
        "hole": {"holeType": "ROUND", "width": hole_w, "height": hole_w},
        "defaultPad": {"padType": "RECT", "width": w, "height": h},
    })


def track_rec(track_id: str, ticket: int, net_name: str, layer_id: int, x1: float, y1: float, x2: float, y2: float, width: float) -> str:
    return rec("LINE", track_id, ticket, {
        "partitionId": "", "groupId": "0", "netName": net_name, "layerId": layer_id,
        "startX": x1, "startY": y1, "endX": x2, "endY": y2, "width": width, "locked": False, "zIndex": 10,
    })


def via_rec(via_id: str, ticket: int, net_name: str, cx: float, cy: float, hole_d: float, via_d: float) -> str:
    return rec("VIA", via_id, ticket, {
        "partitionId": "", "groupId": "0", "netName": net_name, "ruleName": "",
        "centerX": cx, "centerY": cy, "holeDiameter": hole_d, "viaDiameter": via_d, "viaType": "NORMAL",
    })


def pad_net_rec(des: str, pin: str, pad_id: str, ticket: int, net_name: str) -> str:
    key = json.dumps(["PAD_NET", des, pin, pad_id], ensure_ascii=False)
    return rec("PAD_NET", key, ticket, {"partitionId": "", "padNet": net_name, "padLen": 0, "propagationDelay": 0})


def net_rec(net_name: str, ticket: int) -> str:
    key = json.dumps(["NET", net_name], ensure_ascii=False)
    return rec("NET", key, ticket, {"netType": None, "retLine": True, "net": net_name})


def write_eprj3(folder: Path, project_name: str, sch_lines: list[str], pcb_lines: list[str]) -> None:
    if folder.exists():
        shutil.rmtree(folder)
    sch_dir = folder / "sch" / "Main"
    pcb_dir = folder / "pcb"
    sch_dir.mkdir(parents=True, exist_ok=True)
    pcb_dir.mkdir(parents=True, exist_ok=True)

    meta = {"name": project_name, "version": "3.0", "generator": "jlc-guard-sample-builder"}
    (folder / f"{project_name}.eprj3").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (sch_dir / "Sheet1.esch2").write_text("\n".join(sch_lines) + "\n", encoding="utf-8")
    (pcb_dir / "PCB1.epcb2").write_text("\n".join(pcb_lines) + "\n", encoding="utf-8")


def build_case1_esp32_defects() -> None:
    """Rich defect case using genuine V3 log format + ticket deletion + real overlaps."""
    sch = [dochead("SCH_PAGE", "uuid-case1-sch")]
    sch += sch_comp("sc_u1", 10, 100, 100, {"Designator": "U1", "Value": "ESP32-S3-WROOM-1", "Footprint": "ESP32-S3-WROOM-1", "Supplier Part": "C2913202", "Category": "mcu"})
    sch += sch_comp("sc_u2", 20, 300, 100, {"Designator": "U2", "Value": "AMS1117-3.3", "Footprint": "SOT-223", "Category": "regulator"})  # Missing LCSC
    sch += sch_comp("sc_r1a", 30, 500, 100, {"Designator": "R1", "Value": "10k", "Footprint": "R0603", "Supplier Part": "C25804"})
    sch += sch_comp("sc_r1b", 40, 560, 100, {"Designator": "R1", "Value": "10k", "Footprint": "R0603", "Supplier Part": "C25804"})  # Duplicate designator R1!
    sch += sch_comp("sc_r2", 50, 620, 100, {"Designator": "R2", "Value": "4.7k", "Supplier Part": "BAD_CODE"})  # Missing footprint & bad LCSC
    sch += sch_comp("sc_led1", 60, 700, 100, {"Designator": "LED1", "Value": "Green", "Footprint": "LED0603", "Supplier Part": "C72043"})  # Unplaced on PCB!
    sch += sch_comp("sc_c1", 70, 760, 100, {"Designator": "C1", "Value": "10uF", "Footprint": "C0805", "Supplier Part": "C15850", "Category": "capacitor"})
    sch += sch_comp("sc_c2", 80, 820, 100, {"Designator": "C2", "Value": "10pF", "Footprint": "C0402", "Supplier Part": "C1546", "Category": "capacitor"})  # Too small (<10nF) to count as decoupling on 3V3!
    sch += sch_comp("sc_j1", 90, 900, 100, {"Designator": "J1", "Footprint": "TYPE-C-16P", "Supplier Part": "C2765186"})  # Missing Value
    # Non-BOM items (MUST NOT trigger JLC-BOM-001 or JLC-QUA-001)
    sch += sch_comp("sc_tp1", 100, 960, 100, {"Designator": "TP1", "Footprint": "TP-1MM"})
    sch += sch_comp("sc_h1", 110, 1020, 100, {"Designator": "H1", "Footprint": "M3-HOLE", "Add into BOM": "false"})
    # Deleted stale component via ticket tombstone (MUST NOT appear in audit!)
    sch += sch_comp("sc_stale", 120, 1100, 100, {"Designator": "U99", "Value": "OLD_IC", "Footprint": "SOIC-8"})
    sch.append(rec("COMPONENT", "sc_stale", 125, ""))

    pcb = [dochead("PCB", "uuid-case1-pcb")]
    pcb += [net_rec("3V3", 2), net_rec("5V", 3), net_rec("GND", 4), net_rec("GPIO4", 5), net_rec("I2C_SDA_TYPO", 6)]
    pcb += pcb_comp("pc_u1", 10, 1000, 1000, "U1", "ESP32-S3-WROOM-1")
    pcb += pcb_comp("pc_u2", 20, 1800, 1000, "U2", "SOT-223")
    pcb += pcb_comp("pc_r1", 30, 2200, 1000, "R1", "R0603")
    pcb += pcb_comp("pc_r2", 40, 2400, 1000, "R2", "")
    pcb += pcb_comp("pc_c1", 50, 2000, 1200, "C1", "C0805")
    pcb += pcb_comp("pc_c2", 60, 1200, 1200, "C2", "C0402")
    pcb += pcb_comp("pc_j1", 70, 500, 1000, "J1", "TYPE-C-16P")
    pcb += pcb_comp("pc_tp1", 80, 2600, 1000, "TP1", "TP-1MM")
    pcb += pcb_comp("pc_h1", 90, 2800, 1000, "H1", "M3-HOLE")
    # Note: LED1 intentionally omitted from PCB -> real Sch<->PCB unplaced detection!

    # Pads & PAD_NET connectivity
    pcb += [
        pad_rec("p_u1_3v3", 100, "pc_u1", "3V3", "2", 1000, 1000, 50, 50, 1),
        pad_rec("p_u1_gnd", 101, "pc_u1", "GND", "1", 920, 1000, 50, 50, 1),
        pad_rec("p_u1_sda", 102, "pc_u1", "I2C_SDA_TYPO", "8", 1080, 1000, 40, 40, 1),  # Floating single-pin net!
        pad_rec("p_u2_vout", 103, "pc_u2", "3V3", "2", 1800, 1000, 60, 60, 1),
        pad_rec("p_u2_vin", 104, "pc_u2", "5V", "3", 1880, 1000, 60, 60, 1),
        pad_rec("p_u2_gnd", 105, "pc_u2", "GND", "1", 1720, 1000, 60, 60, 1),
        pad_rec("p_c1_1", 106, "pc_c1", "5V", "1", 2000, 1200, 50, 50, 1),
        pad_rec("p_c1_2", 107, "pc_c1", "GND", "2", 2080, 1200, 50, 50, 1),
        pad_rec("p_c2_1", 108, "pc_c2", "3V3", "1", 1200, 1200, 35, 35, 1),  # 10pF cap on 3V3->GND (too small!)
        pad_rec("p_c2_2", 109, "pc_c2", "GND", "2", 1260, 1200, 35, 35, 1),
        pad_rec("p_j1_vbus", 110, "pc_j1", "5V", "A4", 500, 1000, 40, 60, 1),
        pad_rec("p_tp1_1", 111, "pc_tp1", "GPIO4", "1", 2600, 1000, 40, 40, 1),
        # Real silkscreen text overlapping p_u1_3v3 pad at (1000, 1000)
        rec("STRING", "silk_ov1", 112, {"layerId": 3, "x": 990, "y": 995, "text": "U1_3V3", "fontSize": 40}),
        # Non-copper graphic line on silkscreen layer 3 (MUST NOT be flagged as thin copper track!)
        track_rec("silk_outline", 113, "", 3, 0, 0, 100, 0, 2.0),
        # Copper tracks: one updated from 2.5 -> 3.5 via ticket (tests ticket replay!), one thin power, one good
        track_rec("t_sig_thin", 114, "GPIO4", 1, 0, 0, 240, 0, 2.5),
        track_rec("t_sig_thin", 115, "GPIO4", 1, 0, 0, 240, 0, 3.5),
        track_rec("t_pwr_thin", 116, "3V3", 1, 1000, 1000, 1800, 1000, 7.0),
        track_rec("t_ok", 117, "5V", 1, 500, 1000, 1880, 1000, 20.0),
        # Vias: small drill & narrow annular ring
        via_rec("v_small", 118, "3V3", 1400, 1000, 8.0, 16.0),
        via_rec("v_ring", 119, "GND", 1500, 1000, 12.0, 18.0),
    ]
    write_eprj3(EXAMPLES / "case1_esp32_iot_defects", "ESP32_IoT_Defects", sch, pcb)


def build_case2_buck_v1_and_v2() -> None:
    # V1
    sch_v1 = [dochead("SCH_PAGE", "uuid-buck-v1-sch")]
    sch_v1 += sch_comp("sc_u1", 10, 100, 100, {"Designator": "U1", "Value": "TPS54331", "Footprint": "SOP-8", "Supplier Part": "C9865", "Category": "regulator"})
    sch_v1 += sch_comp("sc_l1", 20, 200, 100, {"Designator": "L1", "Value": "4.7uH", "Footprint": "IND-SMD-7x7", "Supplier Part": "C169395"})
    sch_v1 += sch_comp("sc_c1", 30, 300, 100, {"Designator": "C1", "Value": "22uF", "Footprint": "C1206", "Supplier Part": "C12891", "Category": "capacitor"})
    sch_v1 += sch_comp("sc_r1", 40, 400, 100, {"Designator": "R1", "Value": "10k", "Footprint": "R0603", "Supplier Part": "C25804"})
    sch_v1 += sch_comp("sc_d1", 50, 500, 100, {"Designator": "D1", "Value": "SS34", "Footprint": "SMA", "Supplier Part": "C8678"})

    pcb_v1 = [dochead("PCB", "uuid-buck-v1-pcb")]
    pcb_v1 += pcb_comp("pc_u1", 10, 1000, 1000, "U1", "SOP-8")
    pcb_v1 += pcb_comp("pc_l1", 20, 1400, 1000, "L1", "IND-SMD-7x7")
    pcb_v1 += pcb_comp("pc_c1", 30, 1800, 1000, "C1", "C1206")
    pcb_v1 += pcb_comp("pc_r1", 40, 2200, 1000, "R1", "R0603")
    pcb_v1 += pcb_comp("pc_d1", 50, 2600, 1000, "D1", "SMA")
    pcb_v1 += [
        pad_rec("p_v1_1", 60, "pc_u1", "VIN", "2", 1000, 1000),
        pad_rec("p_v1_2", 61, "pc_c1", "VIN", "1", 1800, 1000),
        pad_rec("p_v1_3", 62, "pc_l1", "5V", "2", 1400, 1000),
        pad_rec("p_v1_4", 63, "pc_r1", "5V", "1", 2200, 1000),
        pad_rec("p_v1_5", 64, "pc_u1", "GND", "7", 1080, 920),
        pad_rec("p_v1_6", 65, "pc_c1", "GND", "2", 1880, 1000),
        track_rec("t1", 70, "VIN", 1, 1000, 1000, 1300, 1000, 8.0),
        track_rec("t2", 71, "5V", 1, 1400, 1000, 1750, 1000, 10.0),
        via_rec("v1", 72, "GND", 1500, 1200, 10.0, 20.0),
        rec("POLY", "outline", 74, {"layerId": 11, "width": 4, "path": ["R", 800, 1400, 2100, 700, 0, 0]}),
    ]
    write_eprj3(EXAMPLES / "case2_power_buck_v1", "Power_Buck_V1", sch_v1, pcb_v1)

    # V2
    sch_v2 = [dochead("SCH_PAGE", "uuid-buck-v2-sch")]
    sch_v2 += sch_comp("sc_u1", 10, 100, 100, {"Designator": "U1", "Value": "TPS54331", "Footprint": "SOP-8", "Supplier Part": "C9865", "Category": "regulator"})
    sch_v2 += sch_comp("sc_l1", 20, 200, 100, {"Designator": "L1", "Value": "4.7uH", "Footprint": "IND-SMD-7x7", "Supplier Part": "C408412"})  # LCSC changed
    sch_v2 += sch_comp("sc_c1", 30, 300, 100, {"Designator": "C1", "Value": "22uF", "Footprint": "C1206", "Supplier Part": "C12891", "Category": "capacitor"})
    sch_v2 += sch_comp("sc_r1", 40, 400, 100, {"Designator": "R1", "Value": "10.2k", "Footprint": "R0603", "Supplier Part": "C25804"})  # Value changed
    sch_v2 += sch_comp("sc_c2", 50, 500, 100, {"Designator": "C2", "Value": "100nF", "Footprint": "C0603", "Supplier Part": "C14663", "Category": "capacitor"})  # Added

    pcb_v2 = [dochead("PCB", "uuid-buck-v2-pcb")]
    pcb_v2 += pcb_comp("pc_u1", 10, 1000, 1000, "U1", "SOP-8")
    pcb_v2 += pcb_comp("pc_l1", 20, 1400, 1000, "L1", "IND-SMD-7x7")
    pcb_v2 += pcb_comp("pc_c1", 30, 1800, 1000, "C1", "C1206")
    pcb_v2 += pcb_comp("pc_r1", 40, 2200, 1000, "R1", "R0603")
    pcb_v2 += pcb_comp("pc_c2", 50, 2600, 1000, "C2", "C0603")
    pcb_v2 += [
        pad_rec("p_v2_1", 60, "pc_u1", "VIN", "2", 1000, 1000),
        pad_rec("p_v2_2", 61, "pc_c1", "VIN", "1", 1800, 1000),
        pad_rec("p_v2_3", 62, "pc_l1", "5V", "2", 1400, 1000),
        pad_rec("p_v2_4", 63, "pc_r1", "5V", "1", 2200, 1000),
        pad_rec("p_v2_5", 64, "pc_c2", "5V", "1", 2600, 1000),
        pad_rec("p_v2_6", 65, "pc_u1", "GND", "7", 1080, 920),
        pad_rec("p_v2_7", 66, "pc_c1", "GND", "2", 1880, 1000),
        pad_rec("p_v2_8", 67, "pc_c2", "GND", "2", 2680, 1000),
        pad_rec("p_v2_9", 68, "pc_u1", "PG", "5", 1080, 1080),
        pad_rec("p_v2_10", 69, "pc_r1", "PG", "2", 2280, 1000),
        track_rec("t1", 70, "VIN", 1, 1000, 1000, 1280, 1000, 25.0),
        track_rec("t2", 71, "5V", 1, 1400, 1000, 1720, 1000, 30.0),
        via_rec("v1", 72, "GND", 1500, 1200, 12.0, 24.0),
        via_rec("v2", 73, "GND", 1600, 1200, 12.0, 24.0),
        rec("POLY", "outline", 74, {"layerId": 11, "width": 4, "path": ["R", 800, 1400, 2100, 700, 0, 0]}),
    ]
    write_eprj3(EXAMPLES / "case2_power_buck_v2", "Power_Buck_V2", sch_v2, pcb_v2)


def build_case3_sensor_clean() -> None:
    """Clean V3 project (.eprj3 + .epro) that MUST score 100/100 under --strict."""
    sch = [dochead("SCH_PAGE", "uuid-case3-sch")]
    sch += sch_comp("sc_u1", 10, 100, 100, {"Designator": "U1", "Value": "SHT40-AD1B", "Footprint": "DFN-4", "Supplier Part": "C2895511", "Category": "ic"})
    sch += sch_comp("sc_c1", 20, 200, 100, {"Designator": "C1", "Value": "100nF", "Footprint": "C0402", "Supplier Part": "C1525", "Category": "capacitor"})
    sch += sch_comp("sc_r1", 30, 300, 100, {"Designator": "R1", "Value": "4.7k", "Footprint": "R0402", "Supplier Part": "C25900"})
    sch += sch_comp("sc_r2", 40, 400, 100, {"Designator": "R2", "Value": "4.7k", "Footprint": "R0402", "Supplier Part": "C25900"})
    sch += sch_comp("sc_j1", 50, 500, 100, {"Designator": "J1", "Value": "GH1.25-4P", "Footprint": "CONN-GH1.25-4P", "Supplier Part": "C160390"})
    # Non-BOM testpoint included to verify zero false positives
    sch += sch_comp("sc_tp1", 60, 600, 100, {"Designator": "TP1", "Footprint": "TP-1MM"})

    pcb = [dochead("PCB", "uuid-case3-pcb")]
    pcb += pcb_comp("pc_u1", 10, 1000, 1000, "U1", "DFN-4", silk_x=1000, silk_y=1200)
    pcb += pcb_comp("pc_c1", 20, 1300, 1000, "C1", "C0402", silk_x=1300, silk_y=1200)
    pcb += pcb_comp("pc_r1", 30, 1600, 1000, "R1", "R0402", silk_x=1600, silk_y=1200)
    pcb += pcb_comp("pc_r2", 40, 1900, 1000, "R2", "R0402", silk_x=1900, silk_y=1200)
    pcb += pcb_comp("pc_j1", 50, 2200, 1000, "J1", "CONN-GH1.25-4P", silk_x=2200, silk_y=1200)
    pcb += pcb_comp("pc_tp1", 60, 2500, 1000, "TP1", "TP-1MM", silk_x=2500, silk_y=1200)
    pcb += [
        pad_rec("p_u1_vdd", 70, "pc_u1", "3V3", "VDD", 1000, 1000, 30, 30, 1),
        pad_rec("p_c1_1", 71, "pc_c1", "3V3", "1", 1300, 1000, 30, 30, 1),
        pad_rec("p_r1_1", 72, "pc_r1", "3V3", "1", 1600, 1000, 30, 30, 1),
        pad_rec("p_r2_1", 73, "pc_r2", "3V3", "1", 1900, 1000, 30, 30, 1),
        pad_rec("p_j1_1", 74, "pc_j1", "3V3", "1", 2200, 1000, 30, 30, 1),
        pad_rec("p_u1_vss", 75, "pc_u1", "GND", "VSS", 1060, 1060, 30, 30, 1),
        pad_rec("p_c1_2", 76, "pc_c1", "GND", "2", 1360, 1060, 30, 30, 1),
        pad_rec("p_j1_4", 77, "pc_j1", "GND", "4", 2260, 1060, 30, 30, 1),
        pad_rec("p_u1_sda", 78, "pc_u1", "SDA", "SDA", 1000, 940, 30, 30, 1),
        pad_rec("p_r1_2", 79, "pc_r1", "SDA", "2", 1660, 940, 30, 30, 1),
        pad_rec("p_j1_2", 80, "pc_j1", "SDA", "2", 2200, 940, 30, 30, 1),
        pad_rec("p_u1_scl", 81, "pc_u1", "SCL", "SCL", 1060, 880, 30, 30, 1),
        pad_rec("p_r2_2", 82, "pc_r2", "SCL", "2", 1960, 880, 30, 30, 1),
        pad_rec("p_j1_3", 83, "pc_j1", "SCL", "3", 2260, 880, 30, 30, 1),
        track_rec("t1", 90, "3V3", 1, 1000, 1000, 2200, 1000, 16.0),
        track_rec("t2", 91, "SDA", 1, 1000, 940, 2200, 940, 8.0),
        track_rec("t3", 92, "SCL", 1, 1060, 880, 2260, 880, 8.0),
        via_rec("v1", 93, "GND", 1360, 1060, 12.0, 24.0),
        rec("POLY", "outline", 94, {"layerId": 11, "width": 4, "path": ["R", 800, 1400, 2000, 700, 0, 0]}),
    ]
    write_eprj3(EXAMPLES / "case3_sensor_clean", "SHT40_Sensor_Clean", sch, pcb)

    epro_path = EXAMPLES / "case3_sensor_clean.epro"
    with zipfile.ZipFile(epro_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("project.json", json.dumps({"name": "SHT40_Sensor_Clean_EPRO", "version": "3.0"}, ensure_ascii=False))
        zf.writestr("sch/Main/Sheet1.esch2", "\n".join(sch) + "\n")
        zf.writestr("pcb/PCB1.epcb2", "\n".join(pcb) + "\n")


def build_case4_corrupt_archive() -> None:
    EXAMPLES.mkdir(parents=True, exist_ok=True)
    (EXAMPLES / "case4_corrupt_archive.epro").write_text("NOT_A_VALID_ZIP_HEADER", encoding="utf-8")


def build_case5_v2_legacy_epro() -> None:
    """Authentic EasyEDA Pro V2 `.epro` archive using array-per-line `.esch` / `.epcb`."""
    sch_lines = [
        json.dumps(["DOCTYPE", "SCH", "1.1"]),
        json.dumps(["COMPONENT", "c1", 1, 100, 100]),
        json.dumps(["ATTR", "a1", "c1", "Designator", "U1"]),
        json.dumps(["ATTR", "a2", "c1", "Value", "LM358"]),
        json.dumps(["ATTR", "a3", "c1", "Footprint", "SOP-8"]),
        json.dumps(["ATTR", "a4", "c1", "Supplier Part", "C7950"]),
        json.dumps(["COMPONENT", "c2", 1, 200, 100]),
        json.dumps(["ATTR", "a5", "c2", "Designator", "C1"]),
        json.dumps(["ATTR", "a6", "c2", "Value", "100nF"]),
        json.dumps(["ATTR", "a7", "c2", "Footprint", "C0603"]),
        json.dumps(["ATTR", "a8", "c2", "Supplier Part", "C14663"]),
    ]
    pcb_lines = [
        json.dumps(["DOCTYPE", "PCB", "1.1"]),
        json.dumps(["COMPONENT", "pc1", 1, 1000, 1000]),
        json.dumps(["ATTR", "pa1", "pc1", 3, "Designator", "U1", 1000, 1200, True, 40]),
        json.dumps(["COMPONENT", "pc2", 1, 1400, 1000]),
        json.dumps(["ATTR", "pa2", "pc2", 3, "Designator", "C1", 1400, 1200, True, 40]),
        json.dumps(["PAD", "p1", "pc1", "5V", 1, "8", 1000, 1000, 40, 40]),
        json.dumps(["PAD", "p2", "pc2", "5V", 1, "1", 1400, 1000, 40, 40]),
        json.dumps(["PAD", "p3", "pc1", "GND", 1, "4", 1060, 940, 40, 40]),
        json.dumps(["PAD", "p4", "pc2", "GND", 1, "2", 1460, 1000, 40, 40]),
        json.dumps(["LINE", "l1", "5V", 1, 1000, 1000, 1400, 1000, 16.0]),
        json.dumps(["VIA", "v1", "GND", 1460, 900, 12.0, 24.0]),
        json.dumps(["POLY", "outline", 0, "", 11, 4, ["R", 800, 1400, 1000, 700, 0, 0], 1]),
    ]
    epro_path = EXAMPLES / "case5_v2_legacy.epro"
    with zipfile.ZipFile(epro_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("project.json", json.dumps({"name": "Legacy_V2_OpAmp", "version": "2.0"}, ensure_ascii=False))
        zf.writestr("SHEET/Sheet1.esch", "\n".join(sch_lines) + "\n")
        zf.writestr("PCB/PCB1.epcb", "\n".join(pcb_lines) + "\n")


def main() -> None:
    build_case1_esp32_defects()
    build_case2_buck_v1_and_v2()
    build_case3_sensor_clean()
    build_case4_corrupt_archive()
    build_case5_v2_legacy_epro()
    print(f"Generated 5 EasyEDA Pro V3/V2 sample cases in {EXAMPLES}")


if __name__ == "__main__":
    main()
