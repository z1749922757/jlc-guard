"""Generate reproducible EasyEDA Pro sample projects (.eprj3 folders and .epro archives) for jlc-guard."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"


def rec(rec_type: str, rec_id: str, ticket: int, inner: dict) -> str:
    outer = {"type": rec_type, "id": rec_id, "ticket": ticket}
    return f"{json.dumps(outer, ensure_ascii=False)}||{json.dumps(inner, ensure_ascii=False)}|"


def write_eprj3(folder: Path, project_name: str, sch_lines: list[str], pcb_lines: list[str]) -> None:
    sch_dir = folder / "sch" / "Main"
    pcb_dir = folder / "pcb"
    sch_dir.mkdir(parents=True, exist_ok=True)
    pcb_dir.mkdir(parents=True, exist_ok=True)

    meta = {"name": project_name, "version": "3.0", "generator": "jlc-guard-sample-builder"}
    (folder / f"{project_name}.eprj3").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (sch_dir / "Sheet1.esch2").write_text("\n".join(sch_lines) + "\n", encoding="utf-8")
    (pcb_dir / "PCB1.epcb2").write_text("\n".join(pcb_lines) + "\n", encoding="utf-8")


def build_case1_esp32_defects() -> None:
    sch = [
        rec("COMPONENT", "c1", 1, {"designator": "U1", "value": "ESP32-S3-WROOM-1", "footprint": "ESP32-S3-WROOM-1", "lcscPart": "C2913202", "category": "mcu"}),
        rec("COMPONENT", "c2", 2, {"designator": "U2", "value": "AMS1117-3.3", "footprint": "SOT-223", "lcscPart": "", "category": "regulator"}),
        rec("COMPONENT", "c3", 3, {"designator": "R1", "value": "10k", "footprint": "R0603", "lcscPart": "C25804"}),
        rec("COMPONENT", "c4", 4, {"designator": "R2", "value": "4.7k", "footprint": "", "lcscPart": "BAD_CODE"}),
        rec("COMPONENT", "c5", 5, {"designator": "LED1", "value": "Green", "footprint": "LED0603", "lcscPart": "C72043"}),
        rec("COMPONENT", "c6", 6, {"designator": "C1", "value": "10uF", "footprint": "C0805", "lcscPart": "C15850", "category": "capacitor"}),
        rec("COMPONENT", "c7", 7, {"designator": "J1", "value": "", "footprint": "TYPE-C-16P", "lcscPart": "C2765186"}),
        # Nets: 3V3 has NO decoupling cap attached (triggers JLC-SIPI-001 on U1)
        rec("NET_CONNECTION", "n1", 10, {"netName": "3V3", "designator": "U1", "pin": "3V3"}),
        rec("NET_CONNECTION", "n2", 11, {"netName": "3V3", "designator": "U2", "pin": "VOUT"}),
        rec("NET_CONNECTION", "n3", 12, {"netName": "5V", "designator": "U2", "pin": "VIN"}),
        rec("NET_CONNECTION", "n4", 13, {"netName": "5V", "designator": "C1", "pin": "1"}),
        rec("NET_CONNECTION", "n5", 14, {"netName": "5V", "designator": "J1", "pin": "VBUS"}),
        rec("NET_CONNECTION", "n6", 15, {"netName": "GND", "designator": "U1", "pin": "GND"}),
        rec("NET_CONNECTION", "n7", 16, {"netName": "GND", "designator": "U2", "pin": "GND"}),
        rec("NET_CONNECTION", "n8", 17, {"netName": "GND", "designator": "C1", "pin": "2"}),
        # Floating single-pin net
        rec("NET_CONNECTION", "n9", 18, {"netName": "I2C_SDA_TYPO", "designator": "U1", "pin": "GPIO8"}),
    ]
    pcb = [
        rec("BOARD_META", "bm1", 1, {
            "pcbTitle": "ESP32_IoT_Mainboard",
            "boardLayers": 2,
            "boardWidthMm": 60.0,
            "boardHeightMm": 45.0,
            "minTrackWidthMil": 5.0,
            "minPowerTrackWidthMil": 12.0,
            "minViaDrillMil": 11.81,
            "minAnnularRingMil": 3.94,
            "silkscreenOnPadCount": 3,
            "unplacedComponents": ["LED1"],
        }),
        rec("TRACK", "t_sig_thin", 2, {"netName": "GPIO4", "layer": 1, "widthMil": 3.5, "lengthMil": 240.0}),
        rec("TRACK", "t_pwr_thin", 3, {"netName": "3V3", "layer": 1, "widthMil": 7.0, "lengthMil": 420.0, "isPower": True}),
        rec("TRACK", "t_ok", 4, {"netName": "5V", "layer": 1, "widthMil": 20.0, "lengthMil": 180.0, "isPower": True}),
        rec("VIA", "v_small", 5, {"netName": "3V3", "diameterMil": 16.0, "drillMil": 8.0, "x": 120.0, "y": 80.0}),
        rec("VIA", "v_ring", 6, {"netName": "GND", "diameterMil": 18.0, "drillMil": 12.0, "x": 200.0, "y": 140.0}),
    ]
    write_eprj3(EXAMPLES / "case1_esp32_iot_defects", "ESP32_IoT_Defects", sch, pcb)


def build_case2_buck_v1_and_v2() -> None:
    sch_v1 = [
        rec("COMPONENT", "c1", 1, {"designator": "U1", "value": "TPS54331", "footprint": "SOP-8", "lcscPart": "C9865", "category": "regulator"}),
        rec("COMPONENT", "c2", 2, {"designator": "L1", "value": "4.7uH", "footprint": "IND-SMD-7x7", "lcscPart": "C169395"}),
        rec("COMPONENT", "c3", 3, {"designator": "C1", "value": "22uF", "footprint": "C1206", "lcscPart": "C12891", "category": "capacitor"}),
        rec("COMPONENT", "c4", 4, {"designator": "R1", "value": "10k", "footprint": "R0603", "lcscPart": "C25804"}),
        rec("COMPONENT", "c5", 5, {"designator": "D1", "value": "SS34", "footprint": "SMA", "lcscPart": "C8678"}),
        rec("NET_CONNECTION", "n1", 10, {"netName": "VIN", "designator": "U1", "pin": "2"}),
        rec("NET_CONNECTION", "n2", 11, {"netName": "VIN", "designator": "C1", "pin": "1"}),
        rec("NET_CONNECTION", "n3", 12, {"netName": "5V", "designator": "L1", "pin": "2"}),
        rec("NET_CONNECTION", "n4", 13, {"netName": "5V", "designator": "R1", "pin": "1"}),
        rec("NET_CONNECTION", "n5", 14, {"netName": "GND", "designator": "U1", "pin": "7"}),
        rec("NET_CONNECTION", "n6", 15, {"netName": "GND", "designator": "C1", "pin": "2"}),
    ]
    pcb_v1 = [
        rec("BOARD_META", "bm1", 1, {"pcbTitle": "Buck_5V_V1", "boardLayers": 2, "silkscreenOnPadCount": 2}),
        rec("TRACK", "t1", 2, {"netName": "VIN", "layer": 1, "widthMil": 8.0, "lengthMil": 300.0, "isPower": True}),
        rec("TRACK", "t2", 3, {"netName": "5V", "layer": 1, "widthMil": 10.0, "lengthMil": 350.0, "isPower": True}),
        rec("VIA", "v1", 4, {"netName": "GND", "diameterMil": 20.0, "drillMil": 10.0}),
    ]
    write_eprj3(EXAMPLES / "case2_power_buck_v1", "Power_Buck_V1", sch_v1, pcb_v1)

    sch_v2 = [
        rec("COMPONENT", "c1", 1, {"designator": "U1", "value": "TPS54331", "footprint": "SOP-8", "lcscPart": "C9865", "category": "regulator"}),
        rec("COMPONENT", "c2", 2, {"designator": "L1", "value": "4.7uH", "footprint": "IND-SMD-7x7", "lcscPart": "C408412"}),  # LCSC changed
        rec("COMPONENT", "c3", 3, {"designator": "C1", "value": "22uF", "footprint": "C1206", "lcscPart": "C12891", "category": "capacitor"}),
        rec("COMPONENT", "c4", 4, {"designator": "R1", "value": "10.2k", "footprint": "R0603", "lcscPart": "C25804"}),  # Value changed
        rec("COMPONENT", "c6", 5, {"designator": "C2", "value": "100nF", "footprint": "C0603", "lcscPart": "C14663", "category": "capacitor"}),  # Added
        rec("NET_CONNECTION", "n1", 10, {"netName": "VIN", "designator": "U1", "pin": "2"}),
        rec("NET_CONNECTION", "n2", 11, {"netName": "VIN", "designator": "C1", "pin": "1"}),
        rec("NET_CONNECTION", "n3", 12, {"netName": "5V", "designator": "L1", "pin": "2"}),
        rec("NET_CONNECTION", "n4", 13, {"netName": "5V", "designator": "R1", "pin": "1"}),
        rec("NET_CONNECTION", "n5", 14, {"netName": "5V", "designator": "C2", "pin": "1"}),
        rec("NET_CONNECTION", "n6", 15, {"netName": "GND", "designator": "U1", "pin": "7"}),
        rec("NET_CONNECTION", "n7", 16, {"netName": "GND", "designator": "C1", "pin": "2"}),
        rec("NET_CONNECTION", "n8", 17, {"netName": "GND", "designator": "C2", "pin": "2"}),
        rec("NET_CONNECTION", "n9", 18, {"netName": "PG", "designator": "U1", "pin": "5"}),
        rec("NET_CONNECTION", "n10", 19, {"netName": "PG", "designator": "R1", "pin": "2"}),
    ]
    pcb_v2 = [
        rec("BOARD_META", "bm1", 1, {"pcbTitle": "Buck_5V_V2", "boardLayers": 2, "silkscreenOnPadCount": 0}),
        rec("TRACK", "t1", 2, {"netName": "VIN", "layer": 1, "widthMil": 25.0, "lengthMil": 280.0, "isPower": True}),
        rec("TRACK", "t2", 3, {"netName": "5V", "layer": 1, "widthMil": 30.0, "lengthMil": 320.0, "isPower": True}),
        rec("VIA", "v1", 4, {"netName": "GND", "diameterMil": 24.0, "drillMil": 12.0}),
        rec("VIA", "v2", 5, {"netName": "GND", "diameterMil": 24.0, "drillMil": 12.0}),
    ]
    write_eprj3(EXAMPLES / "case2_power_buck_v2", "Power_Buck_V2", sch_v2, pcb_v2)


def build_case3_sensor_clean() -> None:
    sch = [
        rec("COMPONENT", "c1", 1, {"designator": "U1", "value": "SHT40-AD1B", "footprint": "DFN-4", "lcscPart": "C2895511", "category": "ic"}),
        rec("COMPONENT", "c2", 2, {"designator": "C1", "value": "100nF", "footprint": "C0402", "lcscPart": "C1525", "category": "capacitor"}),
        rec("COMPONENT", "c3", 3, {"designator": "R1", "value": "4.7k", "footprint": "R0402", "lcscPart": "C25900"}),
        rec("COMPONENT", "c4", 4, {"designator": "R2", "value": "4.7k", "footprint": "R0402", "lcscPart": "C25900"}),
        rec("COMPONENT", "c5", 5, {"designator": "J1", "value": "GH1.25-4P", "footprint": "CONN-GH1.25-4P", "lcscPart": "C160390"}),
        rec("NET_CONNECTION", "n1", 10, {"netName": "3V3", "designator": "U1", "pin": "VDD"}),
        rec("NET_CONNECTION", "n2", 11, {"netName": "3V3", "designator": "C1", "pin": "1"}),
        rec("NET_CONNECTION", "n3", 12, {"netName": "3V3", "designator": "R1", "pin": "1"}),
        rec("NET_CONNECTION", "n4", 13, {"netName": "3V3", "designator": "R2", "pin": "1"}),
        rec("NET_CONNECTION", "n5", 14, {"netName": "3V3", "designator": "J1", "pin": "1"}),
        rec("NET_CONNECTION", "n6", 15, {"netName": "GND", "designator": "U1", "pin": "VSS"}),
        rec("NET_CONNECTION", "n7", 16, {"netName": "GND", "designator": "C1", "pin": "2"}),
        rec("NET_CONNECTION", "n8", 17, {"netName": "GND", "designator": "J1", "pin": "4"}),
        rec("NET_CONNECTION", "n9", 18, {"netName": "SDA", "designator": "U1", "pin": "SDA"}),
        rec("NET_CONNECTION", "n10", 19, {"netName": "SDA", "designator": "R1", "pin": "2"}),
        rec("NET_CONNECTION", "n11", 20, {"netName": "SDA", "designator": "J1", "pin": "2"}),
        rec("NET_CONNECTION", "n12", 21, {"netName": "SCL", "designator": "U1", "pin": "SCL"}),
        rec("NET_CONNECTION", "n13", 22, {"netName": "SCL", "designator": "R2", "pin": "2"}),
        rec("NET_CONNECTION", "n14", 23, {"netName": "SCL", "designator": "J1", "pin": "3"}),
    ]
    pcb = [
        rec("BOARD_META", "bm1", 1, {"pcbTitle": "SHT40_Sensor_Module", "boardLayers": 2, "boardWidthMm": 18.0, "boardHeightMm": 12.0, "silkscreenOnPadCount": 0}),
        rec("TRACK", "t1", 2, {"netName": "3V3", "layer": 1, "widthMil": 16.0, "lengthMil": 150.0, "isPower": True}),
        rec("TRACK", "t2", 3, {"netName": "SDA", "layer": 1, "widthMil": 8.0, "lengthMil": 120.0}),
        rec("TRACK", "t3", 4, {"netName": "SCL", "layer": 1, "widthMil": 8.0, "lengthMil": 120.0}),
        rec("VIA", "v1", 5, {"netName": "GND", "diameterMil": 24.0, "drillMil": 12.0}),
    ]
    write_eprj3(EXAMPLES / "case3_sensor_clean", "SHT40_Sensor_Clean", sch, pcb)

    # Also emit an .epro archive copy for format interoperability testing
    epro_path = EXAMPLES / "case3_sensor_clean.epro"
    with zipfile.ZipFile(epro_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("project.json", json.dumps({"name": "SHT40_Sensor_Clean_EPRO", "version": "2.2"}, ensure_ascii=False))
        zf.writestr("sch/Main/Sheet1.esch2", "\n".join(sch) + "\n")
        zf.writestr("pcb/PCB1.epcb2", "\n".join(pcb) + "\n")


def build_case4_corrupt_archive() -> None:
    EXAMPLES.mkdir(parents=True, exist_ok=True)
    (EXAMPLES / "case4_corrupt_archive.epro").write_text("NOT_A_VALID_ZIP_HEADER", encoding="utf-8")


def main() -> None:
    build_case1_esp32_defects()
    build_case2_buck_v1_and_v2()
    build_case3_sensor_clean()
    build_case4_corrupt_archive()
    print(f"Generated sample projects in {EXAMPLES}")


if __name__ == "__main__":
    main()
