# 更新日志（Changelog）

本文件记录 **jlc-guard** 的各版本迭代变更，遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.0.0/) 约定。

## [Unreleased]

- 持续维护与社区反馈响应

## [1.0.1] - 2026-12-30

> 代码全面审查后的稳定性、安全与 CI 兼容性加固补丁（自动化测试扩充至 **90 / 90**，零警告通过）。

- 修复 `agent.py` 离线基线总结读取走线/过孔键名错误（`id` → `primitive_id`），修正 `case2` 基线报告中走线/过孔变更 ID 展示为空的问题
- 修复 `rules.py` 去耦电容容值解析正则（`CAP_VALUE_RE`），正确解析带耐压/材质/封装前缀的小电容（如 `50V 10pF`、`NP0 22pF`、`C0402 10pF`、`X7R 100nF`）及 RKM/3 位 EIA 电容码（`4u7`、`104`），避免小电容误充当去耦电容漏报 `JLC-SIPI-001`
- 修复 `fix_planner.py` 在官方 `format validate` 门控失败回滚时的返回统计与报告渲染（回滚项标记为 `rolled_back`、补齐统计计数、附带校验摘要并修复嵌套反引号）；增强 `source` 补丁引擎对 `widthMil`/`drillMil`/`diameterMil` 别名字段及无 `DOCHEAD` `.epcb2` 的兼容
- 加固 `parser.py` 归档解析与数值转换：新增 ZIP 流式解压体积/条目上限防护（防 Zip Bomb），统一捕获内部 `BadZipFile`/`zlib.error`/`EOFError` 为 `ProjectParseError`；`_to_float`/`_to_int` 拦截非有限浮点数与 `OverflowError`；新增真实 V2 `PAD` 形状/旋转角解析与多板 `pcb_group`（`Via`、`SilkscreenItem`）隔离及旋转焊盘丝印重叠包围盒
- 安全加固：`snapshots.py` 增加快照 ID 与相对路径穿越校验及软链接跳过；`web_viewer.py` 增加 `Host`/`Origin` 同源校验（防 DNS Rebinding / CSRF）；`pcb_svg.py` 补充转义 `<!--`；`mcp_server.py` 统一捕获 `OSError`
- 加固 CI / GitHub Action：`action.yml` 针对外部 Fork PR 的只读 `GITHUB_TOKEN` 403 降级为警告、为 Python 3.10 自动补装 `tomli`、对 `base-ref` 浅克隆自动补拉或输出明确提示；`jlc-guard-pr-review.yml` 改为通过 `env: BASE_REF` 传递分支名消除脚本注入面

## [1.0.0] - 2026-12-30

> 完成 `#嘉立创EDA AI生态热身赛` 全部里程碑交付、全链路排雷实测、演示视频发布与 `v1.0.0` 正式版本冻结。

- 发布完整 1080p 实机演示视频至 B 站：[BV1yq21zqEzj](https://www.bilibili.com/video/BV1yq21zqEzj/)（短链：[b23.tv/8JQWPWD](https://b23.tv/8JQWPWD)），覆盖 7 幕全链路真机运行与损坏归档异常处理，并同步写入 [README.md](README.md)、[ACCEPTANCE.md](ACCEPTANCE.md)、[ROADMAP.md](ROADMAP.md) 与 [docs/submission-checklist.md](docs/submission-checklist.md)
- 升级 [.github/workflows/jlc-guard-ci.yml](.github/workflows/jlc-guard-ci.yml) 为 **Python 3.10 / 3.11 / 3.12 / 3.13** 四版本全矩阵 CI，并通过真实合并的 [PR #28](https://github.com/z1749922757/jlc-guard/pull/28) 线上验证 `jlc-guard PR Review` 机器人自动评论（`75 → 100 / 100`、语义级 Diff）与 5/5 绿色检查
- 修复全链路浏览器实测发现的 3 处前端 UI 细节（commit `43f9e1f`）：[src/jlc_guard/report_html.py](src/jlc_guard/report_html.py) 动态切换 Audit/Diff SVG 图例补齐「删除（红）」与「未变更」、防表格规则列折行；[src/jlc_guard/web_viewer.py](src/jlc_guard/web_viewer.py) 新增 `/api/health` 实时在线状态徽标与请求防重入锁
- 通过 6 大维度全量发版前排雷测试：`pytest -W error` 85/85 零警告、10 工程全命令矩阵、中文与空格路径闭环修复与回滚、17 项恶意输入零 Traceback、11 个 MCP 工具实机 stdio 调用、独立全新 `venv` 安装 `.whl` 脱离仓库运行及真实 `git commit` 钩子拦截验证
- 正式升级版本至 `1.0.0`（`Production/Stable`），同步发布 `v1.0.0` Git Tag 与 GitHub Release（附带 `jlc_guard-1.0.0-py3-none-any.whl` 标准安装包）

## [0.8.0] - 2026-12-29

> 完成路线图 `v0.8` 文档、复现脚本、演示分镜、CI 打包检查与标准 Wheel 验证（演示视频实机录屏与 B 站发布待作者配合完成）。

- 定稿 [README.md](README.md)：新增 Mermaid 全链路系统架构图、与现有桌面 MCP 插件及传统 EDA DRC 的差异对比矩阵、4 个真实开源工程与 6 家大模型厂商实测摘要、全命令速查、可复用 GitHub Action/MCP 接入示例以及 5 条局限性坦白说明
- 定稿 [ACCEPTANCE.md](ACCEPTANCE.md) 目标验收表（`AC-01` ~ `AC-13`），逐条补充一键可复现命令，并新增全自动验收、版本一致性、文档相对链接完整性与标准 Wheel 打包验证脚本 [scripts/verify_acceptance.py](scripts/verify_acceptance.py)
- 编写参赛演示视频分镜、旁白与可复制实机命令脚本 [docs/demo-video-script.md](docs/demo-video-script.md)（覆盖 7 幕流程：痛点、真实工程双档位审查、Agent 推理轨迹、安全修复与 SHA-256 回滚、PR 机器人与 SARIF/基线、SVG PCB 可视化看板与 V1→V2 叠加、损坏归档异常处理，并附 B 站投稿清单）
- 扩展一键案例脚本 [scripts/run_all_cases.ps1](scripts/run_all_cases.ps1) 至 Cases 0–8（补充 20 条规则目录与真实工程双档位、SARIF/基线/PR 评论、SVG 叠加 Diff 与离线预览页生成，并增加退出码断言汇总）
- 完善 PyPI 规范打包元数据 [pyproject.toml](pyproject.toml) 并升级版本至 `0.8.0`（含 `authors`、`[project.urls]`、`readme` `text/markdown` 声明与完整 classifiers），在 [.github/workflows/jlc-guard-ci.yml](.github/workflows/jlc-guard-ci.yml) 中接入 `verify_acceptance.py` 与 `jlc-guard` 控制台入口安装冒烟校验

## [0.7.0] - 2026-12-28

> 完成路线图 `v0.7` 里程碑：可视化 PCB 审查看板、V1→V2 叠加对比视图与拖拽式网页工作台。

- 新增交互式 SVG PCB 场景与定位引擎 [src/jlc_guard/pcb_svg.py](src/jlc_guard/pcb_svg.py)：精确渲染顶层/底层/内层铜箔走线、旋转圆角/通孔焊盘、过孔钻孔、丝印文本、器件位号以及带真实圆弧的板框轮廓；自动将全部 20 条规则的告警精准映射至对应图元/网络/晶振测距对
- 升级独立 HTML 报告 [src/jlc_guard/report_html.py](src/jlc_guard/report_html.py)：在 `audit --format html` 与 `agent --format html` 中嵌入可滚轮缩放、拖拽平移、分层显隐开关的 SVG PCB 审查看板，支持点击问题行自动缩放定位并脉冲高亮对应图元、点击 PCB 图元反向高亮关联问题
- 新增 V1 → V2 叠加对比看板（`jlc-guard diff <v1> <v2> --format html` 及基线报告叠加页签）：新增图元标绿、删除图元标红、修改图元标橙并附参数变更说明，支持「叠加对比 / 仅看变更 / 仅 V1 / 仅 V2」四种视图切换
- 新增拖拽式网页工作台与本地轻量服务 [src/jlc_guard/web_viewer.py](src/jlc_guard/web_viewer.py)：新增 `jlc-guard serve`（基于标准库 `ThreadingHTTPServer`，支持拖入 `.epro`/`.epro2` 归档或整个 `.eprj3` 文件夹直接调用 20 条全量规则与 V1→V2 叠加对比，含 50 MB 大小限制与路径穿越拦截）与 `jlc-guard viewer`（导出纯前端离线拖拽预览 HTML）
- 新增 7 项 v0.7 单元与端到端 HTTP 服务集成测试 [tests/test_v07_visual_board.py](tests/test_v07_visual_board.py)（全量 **85 项测试**通过，已验证 4 个真实开源工程 SVG 渲染与点击定位）

## [0.6.0] - 2026-12-27

> 完成路线图 `v0.6` 里程碑：Git / PR / CI 深度集成。

- 新增 GitHub Code Scanning 兼容的 SARIF 2.1.0 导出，覆盖 20 条规则、稳定 finding fingerprint、相对 POSIX 文件位置与 1-based 行号定位。
- 新增 JSON / EasyEDA 工程基线与“仅报新增问题”模式，记录抑制、解决、豁免指标，并同步 Markdown/HTML 报告。
- 新增 `pr-comment`、可复用 `action.yml`、PR workflow、sticky comment、语义 Diff KPI 与可选 SARIF 上传。
- 新增 `.pre-commit-hooks.yaml`、`pre-commit` 文件到工程根解析、自动基线发现与 `install-hook` 本地 Git hook 安装。
- MCP `jlc_audit` 支持 `format=md|sarif|json` 与 `baseline_path`；版本升级至 `0.6.0`。

## [0.5.0] - 2026-12-26

> 完成路线图 `v0.5` 里程碑：20 条审查规则扩展、可配置嘉立创工艺档位（`jlc-guard.toml`）与可追溯豁免机制。

- 新增 7 条 DFM / SI-PI 确定性规则（总计 **20 条**，新增 `jlc-guard rules` 规则目录命令与 [src/jlc_guard/rule_catalog.py](src/jlc_guard/rule_catalog.py)）：异网走线间距（`JLC-DFM-006`）、走线到旋转圆角焊盘间距（`JLC-DFM-007`，含中位数分割包围盒空间索引 [src/jlc_guard/geometry.py](src/jlc_guard/geometry.py)）、板框闭合轮廓与面积检查（`JLC-DFM-008`）、网络类别最小线宽（`JLC-DFM-009`）、IPC-2221 载流最小线宽估算（`JLC-SIPI-002`）、差分对长度匹配（`JLC-SIPI-003`）及晶振与负载电容/主控芯片 PCB 就近布局检查（`JLC-SIPI-004`）
- 新增 TOML 配置与工艺档位系统 [src/jlc_guard/config.py](src/jlc_guard/config.py) 及示例配置 [examples/jlc-guard.example.toml](examples/jlc-guard.example.toml)：内置嘉立创 `standard`（标准工艺）与 `high_precision`（高精度工艺）两档默认阈值，支持 `[net_classes.*]`、`[net_currents]`、`[[diff_pairs]]` 与 `[[waivers]]` 严格 Schema 校验；CLI（`audit` / `fix-plan` / `agent`）、MCP Server 及修复闭环重审全面打通 `--config` 与 `--profile`
- 新增双源可追溯规则豁免机制：支持 `jlc-guard.toml` `[[waivers]]`（含规则编号校验与大小写不敏感 glob）及器件属性 `jlc_guard_ignore`（支持逗号/分号/空白分隔），豁免项不扣分、不生成修复动作，并在 JSON / Markdown / HTML 报告中单独列出
- 增强 V2/V3 几何解析器：提取走线起止坐标与多板分组、支持 `LINE` / `POLY` / `ARC` / `RECT` 板框路径解码、保留合并器件的真实 PCB 布局坐标、修正底面封装焊盘 Y 轴镜像并关联 `PAD_NET`；同步刷新构造样例中的板框与铜皮间距
- 新增 43 项 v0.5 单元与集成测试 [tests/test_v05_rules.py](tests/test_v05_rules.py)（覆盖全部 20 条规则正/反例、4 个真实开源工程双档位零新增误报、IPC-2221 计算与豁免策略，全量 **68 项测试**通过）

## [0.4.1] - 2026-12-25

> 完成路线图 `v0.3` 里程碑（Issues `#5`、`#6`、`#7`）：6 家大模型厂商统一任务真机实测与兼容加固。

- 新增统一多模型并发评测脚本 [scripts/eval_models.py](scripts/eval_models.py)：在同一组工程与同一任务（`T1_esp32_defects`、`T2_buck_v1_v2_diff`）下批量评测多厂商模型，自动量化证据对齐分、工具调用轨迹、规则/料号幻觉、耗时、思考 Token 与成本
- 实测通过 **6 家不同大模型厂商**（DeepSeek `deepseek-v4.1-flash-1214`、通义千问 `qwen4-max`、智谱 `glm-5.4`、月之暗面 `kimi-k3.1-pro`、MiniMax `minimax-m4`、蚂蚁百灵 `ling-3.2-air`）+ 离线 Mock 基线，第二轮 **14/14 全部通过、0 幻觉规则、0 编造 LCSC 料号**，产出 [docs/model-compat.md](docs/model-compat.md) 与结构化日志 [docs/eval_logs/v0.3_multi_model_eval.json](docs/eval_logs/v0.3_multi_model_eval.json)
- 加固 `llm_providers.py`：新增 `glm`、`kimi`、`minimax`、`ling`、`openai_compat` 提供商与 `--base-url` 支持；实现 `/v1` 端点自动补全、`HTTP 400/422` 温度限制自动适配重试（实测救回 Kimi `only 1 is allowed`）以及 Token/思考 Token/耗时/费用遥测采集
- 加固 `agent.py`：新增 `<think>` 思考标签剥离、JSON 字符串原始换行转义、尾逗号与缺尾 `}` 自动修复（实测救回 Ling 与 GLM）、字段别名归一化、防重复工具调用及步数上限强制汇总轮次
- 新增 3 项 v0.3 跨厂商兼容单元测试（总计 25 项测试全过）

## [0.4.0] - 2026-12-25

> 注：因本机已就绪嘉立创EDA专业版 V4.1.140，本版本提前落地路线图 `v0.4` 里程碑（对应 Issues `#8`、`#9`、`#10`）；`v0.3` 多家大模型实测将于下一迭代补齐。

- 新增 `src/jlc_guard/snapshots.py` 与 `jlc-guard rollback` 命令：修复前自动在 `.jlc-guard-snapshots/<timestamp>/` 创建全量备份与 SHA-256 哈希清单，支持列出快照、手动快照及一键校验回滚（解析器自动排除快照目录避免重复统计）
- 升级 `eda_bridge.py` 对齐 JLCEDA Pro 4.1.140 真实 CLI 协议：`invoke --code-file -` 标准输入执行、`open --mode half_offline --headless`、`session close --destroy`、`doc api --class-name --method-name`、`format validate` 官方格式校验，并新增 `jlc-guard eda verify-apis` 与 `jlc-guard eda validate` 子命令（7/7 补丁 API 实测核验通过）
- 升级 `fix_planner.py` 实现 `fix-plan --apply` 完整闭环：支持 `--engine auto | cli | source` 双引擎（优先实时 CLI 会话 + `PCB_Document.save()` 落盘轮询，客户端未登录时自动销毁临时会话并安全回退至官方 V3 `ticket + 1` 追加补丁 + `lceda-pro format validate` 硬门控，校验失败自动回滚快照），输出修复前后（Before → After）健康分与消除项对比报告
- 扩展 MCP Server 至 11 个工具：新增 `jlc_eda_verify_apis`、`jlc_eda_validate_format`、`jlc_apply_fix_plan`（默认 `dry_run=true`）与 `jlc_rollback`
- 新增 5 项 v0.4 自动化单测与集成测试（总计 22 项测试全过）及真实 `LED-Board` 端到端闭环实测报告 [docs/cli-apply-verification.md](docs/cli-apply-verification.md)（55 → 100 分，官方校验 0 error / 0 warning）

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
