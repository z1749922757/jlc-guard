# 目标验收表（ACCEPTANCE）

> 所属项目：**jlc-guard** — 面向嘉立创EDA专业版的 AI 硬件质检、语义 Diff、安全修复与 MCP 闭环 Agent  
> 赛事话题：`#嘉立创EDA AI生态热身赛`

在执行评测或修复动作前，下表逐项声明本工具的**预期目标、操作影响范围、检验依据与当前实测状态**：

| 编号 | 模块 | 预期目标 | 操作影响范围 | 检验依据 | 状态 |
| --- | --- | --- | --- | --- | --- |
| AC-01 | 离线工程解析 | 直接解析 `.eprj3` 目录（`.esch2`/`.epcb2` 的 `outer\|\|inner\|` 日志格式）及 `.epro`/`.zip` 归档包，无需启动 GUI | 只读访问输入路径，不修改源文件 | `test_parse_outer_inner_log_format` 与 `test_case3_clean_eprj3_and_epro` 通过 | ✅ 已通过 |
| AC-02 | ERC/DFM/BOM/SI-PI 审查 | 覆盖 LCSC 料号缺失/格式异常、封装缺失、位号重复、悬空单节点网络、未放置器件、IC 去耦电容、最小线宽、电源线宽、过孔孔径、过孔焊环、丝印上焊盘等 12 条规则 | 只读审查，输出结构化 JSON / Markdown / 交互式 HTML 报告 | `test_case1_defects_detected` 命中全部预期规则 | ✅ 已通过 |
| AC-03 | 语义级 Diff | 识别两版工程间的器件增删改、LCSC 料号与标称值变更、网络增删与引脚连接变化、PCB 最小线宽/孔径指标对比 | 只读对比，输出中文 Markdown / JSON | `test_case2_semantic_diff` 精确匹配 `C2` 新增、`D1` 删除、`L1`/`R1` 修改及 `PG` 网络新增 | ✅ 已通过 |
| AC-04 | 安全修复计划 | 针对每条审查告警生成含预期目标、影响范围、检验依据、风险等级与回滚说明的 `easyeda-pro invoke` JS 补丁脚本 | 默认 `dry-run` 只生成补丁与验收表，绝不擅自改写用户源文件 | `test_agent_fix_plan_and_html` 验证补丁与 HTML 报告生成 | ✅ 已通过 |
| AC-05 | 多大模型 Agent 兼容 | 统一适配 DeepSeek、通义千问 Qwen、OpenAI、Claude、Gemini、Ollama 本地模型及 `mock` 离线确定性推理；缺少 API Key 时优雅降级 | 可选联网调用对应模型 API，未配置 Key 时无崩溃降级 | `test_cli_fallback_when_api_key_missing` 通过 | ✅ 已通过 |
| AC-06 | MCP Server 协议 | 提供标准 JSON-RPC 2.0 `stdio` MCP 服务，暴露 `jlc_doctor`、`jlc_audit`、`jlc_diff`、`jlc_fix_plan`、`jlc_agent_review` 五个工具 | 仅响应 stdin MCP 请求，通过 stdout 返回结构化结果 | `test_mcp_protocol_handlers` 通过 | ✅ 已通过 |
| AC-07 | 异常处理与可复现 | 遇到损坏的 `.epro` 或缺失路径时抛出明确中文报错并返回非零退出码；所有 4 个案例可一键复现 | 不产生脏文件或误导性“通过”结果 | `test_case4_corrupt_archive_raises` 通过 | ✅ 已通过 |
| AC-08 | 嘉立创EDA CLI 桥接 | 自动探测本地 `easyeda-pro` CLI 并报告能力状态；未安装客户端时仍支持完整离线流程 | 只读探测，不修改系统环境 | `python -m jlc_guard doctor` 输出清晰状态 | ✅ 已通过 |
