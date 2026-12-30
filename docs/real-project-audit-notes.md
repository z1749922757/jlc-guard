# v0.2 真实工程验证与格式差异分析报告

> 对应 Milestone：`v0.2 真实工程验证`（Issues #1 / #2 / #3 / #4）  
> 测试环境：Python 3.11 + 本地已安装 **嘉立创EDA(专业版) 4.1.140**（`D:\ruan\lceda-pro\lceda-pro.exe`）

---

## 一、实测真实工程清单（5 个，覆盖 `.eprj3` / `.epro2` / `.epro`）

| # | 工程名 | 格式 | 大小 | 来源仓库 | 特点 |
| --- | --- | --- | --- | --- | --- |
| 1 | `eprj3-example` | V3 `.eprj3` | 809 KB | `easyeda/easyeda-eprj3-format` | 官方 V3 参考工程，含 3 页原理图 + 2 个仿真目录 (`Simulation1/2`) |
| 2 | `LED-Board` | V3 `.eprj3` | 593 KB | `Aye10032/github-history-3d` | 社区真实 LED 驱动板，15 颗器件，41 条铜线，4 个过孔 |
| 3 | `esphome_weather.epro2` | V3 `.epro2` | 220 KB | `wolfg1969/my-esphome` | 真实 ESPHome 室内天气站，`project2.json` + 6674 行 `*.epru` 统一日志 |
| 4 | `Daaga1.3V.epro` | V2 `.epro` | 501 KB | `enkhbold470/epro2kicad` | 真实旧版 V2 `.epro`，含 `project.json`、`1.esch`、`*.epcb`、657 条走线、411 个过孔 |
| 5 | `RA6E2-eprj3` | V3 `.eprj3` | 7.7 MB | `easyeda/easyeda-viewer` | 官方瑞萨 RA6E2 多板多原理图工程（4 块 PCB + 2 套原理图 + 2 套仿真） |

> 注：前 4 个紧凑工程（总计约 2.1 MB）已纳入 [tests/fixtures/real/](../tests/fixtures/real/README.md) 作为 CI 长期回归测试集；`RA6E2-eprj3` 体积较大（7.7 MB），保留本地全量验证记录不提交大文件。

---

## 二、v0.1.0 基线暴露的 7 类真实格式差异

在未改造前，用 v0.1.0 对 5 个真实工程跑 `audit`，直接暴露出以下关键差异：

1. **V3 `.esch2` / `.epcb2` 单文件包含多个 `DOCHEAD` 子文档**：内嵌 `SYMBOL`、`FOOTPRINT`、`DEVICE`、`SCH_PAGE`、`PCB`，若不按 `DOCHEAD` 拆分，内嵌库图元（如 `e12`）会污染板级图元与焊盘计数。
2. **V3 器件属性存于 `DEVICE` 子文档的 `META.attributes`**：真实工程中 `Supplier Part`（LCSC 编号）、`Value`、`Footprint` UUID、`Add into BOM`、`Convert to PCB`、`tags` 存放在 `DEVICE` 的 `META` 块中，而 `FOOTPRINT` 的 `META.title` 存放可读封装名、其内部 `PAD` 存放局部焊盘坐标。
3. **V3 `.epro2` 实际打包结构为 `project2.json` + `*.epru`**：v0.1.0 未识别 `project2.json` 与 `.epru`，导致直接抛出 `ProjectParseError` 崩溃。
4. **V3 `PAD_NET` 的第 2 项是组件实例 ID 而非位号**：如 `["PAD_NET","af904f310668056e","2","e15"]`，必须通过 `pcb_comp_by_id` 反查位号才能还原真实网表。
5. **非物理原理图符号未过滤**：图框（`SYMBOL.META.docType == 20`，如 `Drawing-Symbol_A4`）与电源/接地网络标志（`docType == 18`，如 `Power-5V`、`Ground-GND`）在 `SCH_PAGE` 中同样以 `COMPONENT` 记录存储，若不剔除会产生大量假 BOM/封装/未放置告警。
6. **仿真子目录（`sch/Simulation*`）与多板/多单元符号**：仿真测试电路不应参与物理 PCB 对账；多板工程应按原理图/PCB 分组检查重复位号；多单元符号（`LM358.1` + `LM358.2`）不应误判为重复位号。
7. **真实 V2 `.epro` 数组行索引偏移**：真实 V2 PCB 的 `LINE`/`VIA`/`ATTR`/`STRING` 在索引 `2` 处携带 `locked` 标志（`0/1`），导致 v0.1.0 误把 `endY` 当线宽、把坐标当过孔孔径，在 `Daaga1.3V.epro` 上产生 1,802 条误报。

---

## 三、v0.1.0 vs v0.2.0 实测前后对比

| 工程 | v0.1.0 审查结果 | v0.2.0 审查结果 | 关键改善 |
| --- | --- | --- | --- |
| `eprj3-example` | `score=0`，**78 条告警**（27 缺 LCSC、15 缺封装、13 未放置） | `score=99`（通过），**1 条 info**（真实丝印重叠提示），LCSC **100%** | 仿真目录已隔离；图框/网标已过滤；`DEVICE META` 精准解析 `C2107912` 等料号 |
| `LED-Board` | `score=64`，4 条告警（A4 图框误报） | `score=100`（通过），**0 条告警**，LCSC **100%**，15 器件 / 41 线 / 4 过孔 | 误报率降至 **0%** |
| `esphome_weather.epro2` | **崩溃 (`ProjectParseError`)** | `score=79`（通过），0 严重 / 19 条 10mil 电源线提醒 / 1 条丝印重叠，LCSC **100%**，51 器件 / 217 线 / 40 过孔 | 完整支持 `.epro2` (`project2.json` + `*.epru`) |
| `Daaga1.3V.epro` | `score=0`，**1,802 条误报**（657 线宽 + 411 焊环 + 167 孔径 + 191 BOM） | `score=40`，**20 条真实告警**（8 颗定制电机/蓝牙/蜂鸣器无 LCSC、9 悬空网络、3 缺去耦），**0 条线宽/过孔误报**，45 器件 / 657 线 / 411 过孔 | V2 数组索引与 `project.json` 器件库全量对齐 |
| `RA6E2-eprj3` | `score=0`，**406 条告警**（74 BOM / 35 重复 / 41 未放置误报） | `score=77`（通过），**0 严重**，35 器件 / 100% LCSC / 970 线 / 226 过孔 / 700 焊盘（仅真实 10mil 3V3 细电源线与丝印提示） | 多板/多原理图分组对账 + 合理单规则扣分上限 |

> 注：上表记录的是 `v0.2.0`（12 条基础规则）时期的历史对比快照；自 `v0.5.0` 扩展至 20 条规则并引入单规则扣分上限后，`Daaga1.3V.epro` 在 `v1.0.0` 中的实测健康分为 `20 / 100`（仍为 20 条真实告警，见 [README.md](../README.md)）。

### 抽样误报率评估
- 5 个真实工程全部解析成功、无崩溃。
- `LED-Board`、`eprj3-example`、`esphome_weather.epro2`、`RA6E2-eprj3` 的阻断性误报（Critical 误报）均为 **0**；`Daaga1.3V.epro` 检出的 8 颗缺失 LCSC 器件经人工核验均为作者自建封装（如 `MOTOR POLOLU MIO`、`BT_HC-05`、`Piezo`），确无立创商城料号，综合误报率远低于 **20%** 验收门槛。
- `jlc-guard doctor` 通过 Windows 注册表自动识别到本机安装的 `D:\ruan\lceda-pro\lceda-pro.exe`（v4.1.140）。
