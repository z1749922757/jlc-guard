# 更新日志（Changelog）

本文件记录 **jlc-guard** 的各版本迭代变更，遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.0.0/) 约定。

## [Unreleased]

- 准备进入 v0.3 多家大模型统一任务实测

## [0.2.0] - 2026-12-24

- 新增多子文档 V3 解析器 `parse_log_subdocs()`：按 `DOCHEAD` / `DOCTYPE` 拆分内嵌 `SYMBOL` / `FOOTPRINT` / `DEVICE` / `SCH_PAGE` / `PCB` 子文档并支持 `DELETE_DOC`
- 新增 `DEVICE` `META.attributes` 与 `FOOTPRINT` `META.title` + 局部焊盘坐标变换（支持真实 LCSC 料号、封装名与板级焊盘重建）
- 新增 `.epro2` 归档格式支持（`project2.json` + 统一日志 `*.epru`）
- 修复真实 V2 `.epro`（`.esch`/`.epcb`）带 `locked` 标志的数组行解析与 `project.json` 器件/封装库映射
- 过滤非物理原理图图元（A4 图框 `docType=20`、电源/接地网标 `docType=18`）与仿真目录 (`Simulation*`)，并支持多板分组与多单元符号（如 `LM358.1`/`LM358.2`）
- 增强 `eda_bridge.find_easyeda_cli()`，通过 Windows 注册表自动探测已安装的嘉立创EDA专业版（实测命中 `D:\ruan\lceda-pro\lceda-pro.exe` v4.1.140）
- 新增 4 个真实开源工程回归测试集 `tests/fixtures/real/`（共 17 项测试全过）及详细差异分析报告 `docs/real-project-audit-notes.md`
- 升级 GitHub Actions 至 `actions/checkout@v7`、`actions/setup-python@v7`、`actions/upload-artifact@v7`（Node 24）

## [0.1.0] - 2026-12-24

- 对齐 EasyEDA Pro 官方 V3（`outer||inner|` 日志格式，支持 `ticket` 归并与 `||""|` 删除回放）及 V2 数组行格式解析器
- 实现 12 条 ERC / DFM / BOM / SI-PI 确定性审查规则（含真实原理图↔PCB 未放置对账与真实丝印上焊盘包围盒几何检测）
- 实现语义级版本 Diff 引擎（器件、网络、引脚、按图元 ID 追踪的走线/过孔与设计规则变更）
- 实现默认 `dry-run` 的安全修复计划生成器（目标验收表、回滚说明、`json.dumps` 安全转义的 `easyeda-pro invoke` JS 补丁）
- 实现多步 Tool-Calling AI Agent，统一适配 6 家主流 LLM 提供商（DeepSeek / Qwen / OpenAI / Claude / Gemini / Ollama）与离线 `mock` 模式
- 实现标准 stdio MCP Server（暴露 7 个工具）与 `easyeda-pro` CLI 桥接命令
- 实现交互式中文 HTML 审查看板（含 Agent 推理轨迹、目标验收表、关键字搜索与可折叠补丁预览）
- 内置 5 个可复现样例工程、13 项自动化单元测试与 GitHub Actions CI 工作流
