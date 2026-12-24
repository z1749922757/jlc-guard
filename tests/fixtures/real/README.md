# 真实开源 EasyEDA Pro 回归测试样例（`tests/fixtures/real/`）

本目录收录 **4 个来自 GitHub 公开开源仓库的真实嘉立创EDA专业版工程**，覆盖 `.eprj3`（多页+仿真）、`.eprj3`（社区硬件）、`.epro2`（V3 统一日志归档 `.epru`）以及 `.epro`（V2 数组行归档），用于 `jlc-guard` 的真实格式回归测试。

| 目录 / 文件 | 格式 | 领域 | 来源仓库 |
| --- | --- | --- | --- |
| `eprj3-example/` | V3 `.eprj3`（含多页原理图与仿真目录） | 官方格式参考工程 | [easyeda/easyeda-eprj3-format](https://github.com/easyeda/easyeda-eprj3-format) (`example/eprj3-example`) |
| `LED-Board/` | V3 `.eprj3` | 社区 LED 驱动板 | [Aye10032/github-history-3d](https://github.com/Aye10032/github-history-3d) (`hardware/LED-Board`) |
| `esphome_weather.epro2` | V3 `.epro2`（`project2.json` + `*.epru`） | ESPHome / ESP8266 室内天气站 | [wolfg1969/my-esphome](https://github.com/wolfg1969/my-esphome) (`hardware/室内天气站`) |
| `Daaga1.3V.epro` | V2 `.epro`（`project.json` + `*.esch`/`*.epcb`） | 机器人驱动与蓝牙扩展板 | [enkhbold470/epro2kicad](https://github.com/enkhbold470/epro2kicad) (`examples/Daaga1.3V.epro`) |

> 版权归各自上游开源仓库作者所有，本仓库仅用于自动化格式兼容性与解析回归测试。完整的前后对比与字段差异分析见 [docs/real-project-audit-notes.md](../../../docs/real-project-audit-notes.md)。
