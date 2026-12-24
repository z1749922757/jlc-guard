# 更新日志（Changelog）

本文件记录 **jlc-guard** 的各版本迭代变更，遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.0.0/) 约定。

## [Unreleased]

- 新增迭代路线图 [ROADMAP.md](ROADMAP.md) 与 GitHub Milestones / Issues 规划

## [0.1.0] - 2026-12-24

- 对齐 EasyEDA Pro 官方 V3（`outer||inner|` 日志格式，支持 `ticket` 归并与 `||""|` 删除回放）及 V2 数组行格式解析器
- 实现 12 条 ERC / DFM / BOM / SI-PI 确定性审查规则（含真实原理图↔PCB 未放置对账与真实丝印上焊盘包围盒几何检测）
- 实现语义级版本 Diff 引擎（器件、网络、引脚、按图元 ID 追踪的走线/过孔与设计规则变更）
- 实现默认 `dry-run` 的安全修复计划生成器（目标验收表、回滚说明、`json.dumps` 安全转义的 `easyeda-pro invoke` JS 补丁）
- 实现多步 Tool-Calling AI Agent，统一适配 6 家主流 LLM 提供商（DeepSeek / Qwen / OpenAI / Claude / Gemini / Ollama）与离线 `mock` 模式
- 实现标准 stdio MCP Server（暴露 7 个工具）与 `easyeda-pro` CLI 桥接命令
- 实现交互式中文 HTML 审查看板（含 Agent 推理轨迹、目标验收表、关键字搜索与可折叠补丁预览）
- 内置 5 个可复现样例工程、13 项自动化单元测试与 GitHub Actions CI 工作流
