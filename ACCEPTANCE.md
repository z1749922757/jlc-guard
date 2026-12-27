# 目标验收表（ACCEPTANCE）

> 所属项目：**jlc-guard** — 面向嘉立创EDA专业版的离线质检、语义 Diff、安全修复与多步 Tool-Calling AI Agent  
> 赛事话题：`#嘉立创EDA AI生态热身赛`

| 编号 | 模块 | 预期目标 | 操作影响范围 | 检验依据 | 状态 |
| --- | --- | --- | --- | --- | --- |
| AC-01 | 官方 V3/V2 工程解析 | 对齐官方 `easyeda/easyeda-format-skill` V3 `outer\|\|inner\|` 日志格式（`DOCHEAD`、`COMPONENT`+`ATTR`、`LINE`、`VIA`、`PAD`、`PAD_NET`、`NET`、`STRING`、`ticket` 归并与 `\|\|""\|` 删除）以及 V2 `.esch/.epcb` 数组行格式 | 只读访问输入路径，不修改源文件 | `test_ticket_replay_and_deletion_tombstone`、`test_case3_clean_v3_eprj3_and_epro`、`test_case5_v2_legacy_epro` | ✅ 已通过 |
| AC-02 | 真实几何与跨文档对账 | 基于 `PAD` 与丝印层 `STRING/ATTR` 包围盒计算真实丝印上焊盘重叠；基于 `SCH` vs `PCB` 位号对账识别真实未放置器件；仅统计铜层走线 | 只读审查 | `test_case1_defects_and_real_checks` | ✅ 已通过 |
| AC-03 | 20 条审查规则与可配置工艺 | 覆盖 ERC、BOM、DFM、SI/PI 与标称值；含异网间距、板框、网络类别、IPC-2221、差分长度与晶振布局。支持两档工艺、配置和器件豁免 | 只读审查，输出 JSON/MD/HTML | `tests/test_v05_rules.py`、`test_case1_defects_and_real_checks`、`test_zero_width_and_zero_drill_not_swallowed` | ✅ 已通过 |
| AC-04 | 语义级 Diff | 识别器件增删改、重复位号变化、网络与引脚连接变化、走线/过孔按图元 ID 修改、设计规则与丝印/未放置指标对比 | 只读对比，输出中文 MD/JSON | `test_case2_semantic_diff_tracks_and_vias` | ✅ 已通过 |
| AC-05 | 安全修复补丁与在线闭环 | 使用 `json.dumps` 安全转义 JS 字面量，全部 7 个扩展 API 经 JLCEDA Pro 4.1.140 `doc api` 核验；默认 `dry-run`，`--apply` 支持 `auto/cli/source` 双引擎、自动创建 SHA-256 快照、官方 `format validate` 硬门控（失败自动回滚）与修复前后对比 | 默认不改写原工程；`--apply` 仅改写目标 `.eprj3` 且可一键回滚 | `test_fix_planner_js_escaping`、`test_apply_fix_plan_source_engine_before_after_and_rollback`、`test_apply_fix_plan_auto_rollback_on_validator_failure`、`test_apply_fix_plan_cli_engine_mocked_closed_loop` | ✅ 已通过 |
| AC-06 | 多步 Tool-Calling Agent | 支持 `audit_project`、`inspect_component`、`inspect_net`、`lookup_eda_api`、`diff_with_baseline`、`build_fix_plan` 工具循环并记录完整 `agent_trace` | 可选联网调用 LLM，无 Key 或响应异常时安全降级 | `test_agent_multistep_trace_and_html`、`test_llm_protocols_via_local_mock_http` | ✅ 已通过 |
| AC-07 | 多模型协议与兼容加固 | 统一适配 DeepSeek、Qwen、GLM、Kimi、MiniMax、Ling、OpenAI/兼容网关、Claude、Gemini、Ollama 与 `mock`；HTTP 429/5xx 自动重试、400/422 温度限制自适应、多厂商畸形 JSON/思考标签容错修复 | 仅在用户配置 Key 时发起请求，严禁密钥落盘 | `test_llm_protocols_via_local_mock_http`、`test_llm_url_normalization_and_temperature_422_retry`、`test_agent_hardened_json_parser_multivendor_quirks`、`test_agent_max_steps_runs_final_synthesis_turn` | ✅ 已通过 |
| AC-08 | MCP Server & CLI 桥接 | 提供 11 个 MCP 工具（`jlc_doctor`、`jlc_eda_sessions`、`jlc_eda_api_search`、`jlc_eda_verify_apis`、`jlc_eda_validate_format`、`jlc_audit`、`jlc_diff`、`jlc_fix_plan`、`jlc_apply_fix_plan`、`jlc_rollback`、`jlc_agent_review`）及 `jlc-guard eda` / `rollback` 子命令 | 标准 stdio JSON-RPC 2.0 | `test_mcp_stdio_end_to_end`、`test_mcp_v04_tools_exposed_and_callable` | ✅ 已通过 |
| AC-09 | 异常处理与 CI 复现 | 损坏归档明确报错（退出码 1）；5 个案例可一键复现；GitHub Actions CI 自动执行单测与样例审查 | 无静默吞错 | `test_case4_corrupt_archive_raises`、`scripts/run_all_cases.ps1` | ✅ 已通过 |
| AC-10 | 快照回滚与真实工程闭环 | 在真实开源工程 `LED-Board` 上完成“缺陷检出（55分）→ 自动快照 → 修复三类 DFM 缺陷 → 官方 `format validate` 0 error / 0 warning → 重审通过（100分）→ SHA-256 一键回滚（恢复 55分）”全闭环 | 快照目录自动从解析器隔离 | `test_snapshot_create_list_rollback_and_parser_ignores_snapshots`、`docs/cli-apply-verification.md` | ✅ 已通过 |
| AC-11 | 6 厂商大模型统一任务实测 | 使用 `scripts/eval_models.py` 在统一任务上实测 DeepSeek、通义千问、智谱 GLM、月之暗面 Kimi、MiniMax、蚂蚁百灵 6 家厂商 + Mock 基线，达成 14/14 通过、0 幻觉规则、0 编造料号并存档原始日志 | Key 仅经环境变量注入，零密钥落盘 | `scripts/eval_models.py`、`docs/model-compat.md`、`docs/eval_logs/v0.3_multi_model_eval.json` | ✅ 已通过 |
| AC-12 | Git / PR / CI 深度集成 | SARIF 2.1.0 输出包含 20 条规则与可追踪物理位置；JSON/工程基线仅报告新增问题并记录抑制/解决；可复用 GitHub Action 生成语义 Diff 与 sticky PR comment；支持 `pre-commit` 与一键 `install-hook` | 默认只读审查；基线文件与报告写入指定路径；Action 可选 SARIF 上传与失败门禁 | `tests/test_v06_ci_integration.py`、`action.yml`、`.github/workflows/jlc-guard-pr-review.yml`、`.pre-commit-hooks.yaml` | ✅ 已通过 |
