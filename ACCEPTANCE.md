# 目标验收表（ACCEPTANCE）

> 所属项目：**jlc-guard** — 面向嘉立创EDA专业版的离线质检、语义 Diff、安全修复与多步 Tool-Calling AI Agent  
> 赛事话题：`#嘉立创EDA AI生态热身赛`

| 编号 | 模块 | 预期目标 | 操作影响范围 | 检验依据 | 状态 |
| --- | --- | --- | --- | --- | --- |
| AC-01 | 官方 V3/V2 工程解析 | 对齐官方 `easyeda/easyeda-format-skill` V3 `outer\|\|inner\|` 日志格式（`DOCHEAD`、`COMPONENT`+`ATTR`、`LINE`、`VIA`、`PAD`、`PAD_NET`、`NET`、`STRING`、`ticket` 归并与 `\|\|""\|` 删除）以及 V2 `.esch/.epcb` 数组行格式 | 只读访问输入路径，不修改源文件 | `test_ticket_replay_and_deletion_tombstone`、`test_case3_clean_v3_eprj3_and_epro`、`test_case5_v2_legacy_epro` | ✅ 已通过 |
| AC-02 | 真实几何与跨文档对账 | 基于 `PAD` 与丝印层 `STRING/ATTR` 包围盒计算真实丝印上焊盘重叠；基于 `SCH` vs `PCB` 位号对账识别真实未放置器件；仅统计铜层走线 | 只读审查 | `test_case1_defects_and_real_checks` | ✅ 已通过 |
| AC-03 | 12 条高价值审查规则 | 覆盖重复位号（`JLC-ERC-001`）、悬空网络、未放置器件、LCSC/封装（排除 `TP/H/FID` 非 BOM 件）、去耦电容（需跨接电源↔GND 且 >=10nF）、最小线宽/钻孔（含 `0` 值边界）、电源线宽、焊环、丝印上焊盘、标称值 | 只读审查，输出 JSON/MD/HTML | `test_case1_defects_and_real_checks`、`test_zero_width_and_zero_drill_not_swallowed` | ✅ 已通过 |
| AC-04 | 语义级 Diff | 识别器件增删改、重复位号变化、网络与引脚连接变化、走线/过孔按图元 ID 修改、设计规则与丝印/未放置指标对比 | 只读对比，输出中文 MD/JSON | `test_case2_semantic_diff_tracks_and_vias` | ✅ 已通过 |
| AC-05 | 安全修复补丁与执行器 | 使用 `json.dumps` 安全转义 JS 字面量，生成带回读校验的 `eda.pcb_PrimitiveLine.modify` / `eda.pcb_PrimitiveVia.modify` 补丁；默认 `dry-run`，`--apply --session` 才调用 `easyeda-pro invoke` | 默认不改写原工程 | `test_fix_planner_js_escaping` | ✅ 已通过 |
| AC-06 | 多步 Tool-Calling Agent | 支持 `audit_project`、`inspect_component`、`inspect_net`、`lookup_eda_api`、`diff_with_baseline`、`build_fix_plan` 工具循环并记录完整 `agent_trace` | 可选联网调用 LLM，无 Key 或响应异常时安全降级 | `test_agent_multistep_trace_and_html`、`test_llm_protocols_via_local_mock_http` | ✅ 已通过 |
| AC-07 | 多模型协议与异常安全 | 统一适配 DeepSeek、Qwen、OpenAI、Claude、Gemini、Ollama 与 `mock`；HTTP 429/5xx 自动重试一次，响应结构异常转为 `LLMProviderError` | 仅在用户配置 Key 时发起请求 | `test_llm_protocols_via_local_mock_http`、`test_cli_fallback_when_api_key_missing` | ✅ 已通过 |
| AC-08 | MCP Server & CLI 桥接 | 提供 `jlc_doctor`、`jlc_eda_sessions`、`jlc_eda_api_search`、`jlc_audit`、`jlc_diff`、`jlc_fix_plan`、`jlc_agent_review` 七个 MCP 工具及 `jlc-guard eda` 子命令 | 标准 stdio JSON-RPC 2.0 | `test_mcp_stdio_end_to_end` | ✅ 已通过 |
| AC-09 | 异常处理与 CI 复现 | 损坏归档明确报错（退出码 1）；5 个案例可一键复现；GitHub Actions CI 自动执行单测与样例审查 | 无静默吞错 | `test_case4_corrupt_archive_raises`、`scripts/run_all_cases.ps1` | ✅ 已通过 |
