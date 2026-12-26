"""Rule metadata shared by the audit engine and configuration validation."""

RULE_CATALOG = {
    rule_id: {"rule_id": rule_id, "category": category, "severity": severity, "title": title}
    for rule_id, category, severity, title in (
        ("JLC-BOM-001", "BOM", "warning", "缺失立创商城料号 (LCSC Part)"),
        ("JLC-BOM-002", "BOM", "warning", "立创商城料号格式异常"),
        ("JLC-BOM-003", "BOM", "critical", "器件缺失 PCB 封装"),
        ("JLC-ERC-001", "ERC", "critical", "原理图或 PCB 位号重复"),
        ("JLC-ERC-002", "ERC", "critical", "疑似悬空单节点网络"),
        ("JLC-ERC-003", "ERC", "critical", "器件未放置到 PCB"),
        ("JLC-DFM-001", "DFM", "critical", "走线线宽低于工艺下限"),
        ("JLC-DFM-002", "DFM", "warning", "电源走线偏细"),
        ("JLC-DFM-003", "DFM", "critical", "过孔孔径低于工艺下限"),
        ("JLC-DFM-004", "DFM", "critical", "过孔焊环或外径不足"),
        ("JLC-DFM-005", "DFM", "info", "丝印上焊盘提示"),
        ("JLC-DFM-006", "DFM", "critical", "走线到走线最小间距不足"),
        ("JLC-DFM-007", "DFM", "critical", "走线到焊盘最小间距不足"),
        ("JLC-DFM-008", "DFM", "warning", "板框完整性检查"),
        ("JLC-DFM-009", "DFM", "warning", "网络类别最小线宽不足"),
        ("JLC-SIPI-001", "SI/PI", "warning", "IC 电源网络缺少有效去耦电容"),
        ("JLC-SIPI-002", "SI/PI", "warning", "IPC-2221 载流最小线宽不足"),
        ("JLC-SIPI-003", "SI/PI", "warning", "差分对长度匹配超差"),
        ("JLC-SIPI-004", "SI/PI", "warning", "晶振负载电容与主控就近布局检查"),
        ("JLC-QUA-001", "QUALITY", "info", "器件未填写标称值"),
    )
}
