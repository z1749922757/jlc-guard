# jlc-guard · 嘉立创EDA专业版离线质检、语义 Diff 与多步 AI Agent

`#嘉立创EDA AI生态热身赛`

**jlc-guard** 是面向 **嘉立创EDA专业版（`.eprj3` / `.epro` / `.epro2` / 内置 CLI / MCP）** 的开源 **离线硬件质检、语义级 Git Diff、安全修复补丁与多步 Tool-Calling AI Agent**。

> 与 GitHub 上大多数“依赖桌面端 + 插件实时画图”的 MCP 桥接工具互补，`jlc-guard` 专注解决 **Git / CI 离线审查、版本语义对比与打样前安全把关**：零第三方依赖、无需启动 GUI 即可运行，同时预留 `easyeda-pro` CLI 在线查询与修复闭环接口。

---

## 核心特性

1. **对齐官方 V3 & V2 格式规范**：
   - 解析官方 `easyeda/easyeda-format-skill` V3 `outer||inner|` append-only 日志格式（`DOCHEAD`、`COMPONENT` + 子 `ATTR`、`LINE`、`VIA`、`PAD`、`PAD_NET`、`NET`、`STRING`），支持 **`ticket` 乱序归并**与 **`||""|` 删除标记回放**。
   - 兼容 EasyEDA Pro V2 `.epro` 归档包中的 `.esch` / `.epcb` 数组行格式。
2. **真实几何与跨文档对账**：
   - 自动比对 `SCH` 与 `PCB` 位号，识别真实**未放置器件**（`JLC-ERC-003`）。
   - 计算 PCB 焊盘（`PAD`）与丝印层 `STRING/ATTR` 的真实包围盒重叠（`JLC-DFM-005`）。
   - 仅统计铜层走线（过滤丝印/机械层图形线），严格保留 `0` 线宽 / `0` 孔径等异常值。
3. **20 条 ERC / DFM / BOM / SI-PI / QUALITY 规则**（`jlc-guard rules` 可查看完整清单）：
   - `JLC-ERC-001`：按原理图/PCB 独立检测重复位号
   - `JLC-ERC-002`：悬空单节点网络（按 `(designator, pin)` 去重，排除测试点/NC）
   - `JLC-ERC-003`：真实原理图 ↔ PCB 未放置器件
   - `JLC-BOM-001/002/003`：LCSC 料号缺失/异常与缺失封装（自动排除 `TP/H/MH/FID` 及 `Add into BOM=false` 非贴片件）
   - `JLC-SIPI-001`：IC 电源去耦电容检查（要求跨接至 GND 且容值 >= 10nF，过滤 10pF 等高频小电容）
   - `JLC-SIPI-002~004`：IPC-2221 载流线宽估算、差分走线总长差、晶振与负载电容/主控的 PCB 距离
   - `JLC-DFM-001~005`：最小线宽、电源线宽、过孔钻孔、过孔焊环、真实丝印上焊盘
   - `JLC-DFM-006~009`：异网走线间距、走线到焊盘间距、板框闭合与网络类别最小线宽
   - `JLC-QUA-001`：BOM 器件标称值完整性检查
4. **语义级 Git Diff**：精确输出器件增删改、重复位号变化、网络与引脚连接变化、按图元 ID 追踪的走线/过孔属性修改、设计规则变化与 PCB 指标对比。
5. **多步 Tool-Calling AI Agent（零幻觉 + 优雅降级）**：
   - 内置工具：`audit_project`、`inspect_component`、`inspect_net`、`lookup_eda_api`、`diff_with_baseline`、`build_fix_plan`。
   - 完整记录 `agent_trace`（步骤、思考、工具、观察摘要），并在 HTML/Markdown 报告中展示。
   - 统一适配 **DeepSeek、通义千问 Qwen、智谱 GLM、月之暗面 Kimi、MiniMax、蚂蚁百灵 Ling、OpenAI / 兼容聚合网关（`--base-url`）、Anthropic Claude、Google Gemini、Ollama 本地模型** 与 **`mock` 离线确定性引擎**；内置 400/422 温度自适应重试与多厂商 JSON 容错修复；缺少 Key 或接口返回异常时自动安全降级。
   - **已真机实测通过 6 家大模型厂商**（14/14 全通过，0 幻觉规则），详见 [docs/model-compat.md](docs/model-compat.md) 与 [scripts/eval_models.py](scripts/eval_models.py)。
6. **安全修复计划与在线闭环（默认 Dry-Run + 自动快照回滚）**：
   - 使用 `json.dumps` 安全转义 JS 字面量，全部 7 个扩展 API 均经 JLCEDA Pro 4.1.140 `doc api` 实测核验（`jlc-guard eda verify-apis`）。
   - 支持 `fix-plan --apply --engine auto|cli|source`：执行前自动创建 SHA-256 快照（`.jlc-guard-snapshots/`），支持实时 CLI 会话修改落盘或 V3 协议追加补丁 + 官方 `lceda-pro format validate` 硬门控（校验失败自动回滚），自动重审输出 Before → After 对比，并支持 `jlc-guard rollback` 一键恢复。详见 [docs/cli-apply-verification.md](docs/cli-apply-verification.md)。
7. **原生 MCP Server (`stdio`) & `eda` CLI 桥接**：暴露 **11 个 MCP 工具**（含 `jlc_eda_verify_apis`、`jlc_eda_validate_format`、`jlc_apply_fix_plan`、`jlc_rollback`），并支持 `jlc-guard eda sessions` / `api-search` / `verify-apis` / `validate`。
8. **交互式中文 HTML 报告**：包含健康分、KPI 卡片、Agent 推理轨迹、关键字搜索 + 严重度筛选、目标验收表与可折叠 JS 补丁预览。

---

## 快速开始

要求：**Python >= 3.10**，无强制第三方依赖。Python 3.11+ 使用标准库 `tomllib`；仅在 Python 3.10 读取 TOML 时需安装 `tomli`（`pip install -e ".[toml]"`）。

```powershell
cd jlc-guard
$env:PYTHONPATH = "src"
python -m jlc_guard doctor
```

（可选）可编辑安装：

```powershell
pip install -e .
jlc-guard doctor
```

## v0.5 工艺档位与豁免

将[示例配置](examples/jlc-guard.example.toml)复制为工程根目录的 `jlc-guard.toml`（归档包放在同级目录）。`audit`、`fix-plan` 和 `agent` 共用下列参数，MCP 对应 `config_path`、`profile`。

```powershell
jlc-guard rules --format json
jlc-guard audit examples/case3_sensor_clean --profile high_precision --strict
jlc-guard fix-plan examples/case1_esp32_iot_defects --config examples/jlc-guard.example.toml
```

- `--config` 替代自动发现的文件。未选档位时保留工程内置设计规则，缺省为 `standard`。显式 `--profile` 优先于文件的 `profile`；`[design_rules]` 的单项阈值最后生效。
- `standard`（标准工艺）/ `high_precision`（高精度工艺）的默认线宽和间距分别是 5 / 3.5 mil。`[net_classes.<名称>]` 按不区分大小写的 glob 匹配；重叠时取最严格的线宽要求。`[net_currents]` 精确网络电流优先于类别电流。
- 差分对按板比较两网已布走线总长；`[[diff_pairs]]` 可指定其他名称或覆盖自动配对阈值。晶振只检查有 PCB 坐标及网络连接的器件。板框端点允许 2 mil 误差；无板框图元时可用正的板宽、板高声明。
- `[[waivers]]` 的 `rule_id` 必须是已知规则编号或 `*`，可选的 `target` 按不区分大小写的 glob 匹配。器件属性 `jlc_guard_ignore`、`JLC-GUARD-IGNORE`、`jlc-guard:ignore` 接受逗号、分号或空白分隔的规则编号或 `*`。豁免项不计分、不阻断严格模式、不生成修复动作；在报告与 JSON 的 `metrics.waived_findings` 中可追溯。
- 这些检查不替代 EDA 的完整 DRC。铜间距仅检查有坐标及网络的直线段与圆形、矩形或圆角焊盘，不覆盖铺铜、异形多边形焊盘或过孔间距。

---

## v0.6 Git / PR / CI 深度集成

v0.6 将硬件审查结果接入 GitHub Code Scanning、增量基线、PR Review 与本地提交门禁；运行时仍保持标准库零依赖（Python 3.11+，Python 3.10 可选 `tomli`）。

### SARIF 与基线

```powershell
# GitHub Code Scanning 兼容的 SARIF 2.1.0
python -m jlc_guard audit examples/case1_esp32_iot_defects --format sarif --output artifacts/jlc-guard.sarif

# 生成当前活动问题的确定性基线
python -m jlc_guard audit examples/case3_sensor_clean --save-baseline examples/case3_sensor_clean/.jlc-guard-baseline.json --format json

# 只阻断新增问题；baseline 也可以是旧版 .eprj3 / .epro / .epro2 工程
python -m jlc_guard audit examples/case3_sensor_clean --baseline examples/case3_sensor_clean/.jlc-guard-baseline.json --strict --format md
```

基线按 `(rule_id, target)` 匹配并支持重复项计数；报告中的 `metrics` 会记录抑制与解决数量。`--save-baseline` 保存的是生成基线前的活动问题，不会把旧基线过滤结果写回快照。

### PR Review Comment

```powershell
python -m jlc_guard pr-comment examples/case2_power_buck_v2 `
  --baseline examples/case2_power_buck_v1 `
  --format md --output artifacts/jlc-guard-pr-comment.md --fail-on-findings
```

输出以 `<!-- jlc-guard-pr-comment -->` 开头，包含健康分 Before → After、语义 Diff、New / Resolved / Suppressed / Waived KPI，以及可折叠的问题清单。默认写完评论即返回 0；只有显式传入 `--fail-on-findings` 才会在审查失败时返回 2。

仓库也提供可复用的 `action.yml`：

```yaml
- uses: z1749922757/jlc-guard@main
  with:
    project-path: boards/Power
    baseline-path: boards/Power-base
    strict: "true"
    comment-pr: "true"
    upload-sarif: "true"
    fail-on-findings: "true"
```

该 Action 可自动从 `base-ref` 提取旧工程、追加 `$GITHUB_STEP_SUMMARY`、更新 sticky PR 评论，并按需上传 SARIF。示例 PR 流程见 `.github/workflows/jlc-guard-pr-review.yml`。

### pre-commit

```powershell
# 直接安装无需 pre-commit pip 包的 Git hook
python -m jlc_guard install-hook --repo . --strict

# 手动审查 staged 文件所属的所有 .eprj3 工程
python -m jlc_guard pre-commit --staged --strict
```

也可以在 `.pre-commit-config.yaml` 中引用本仓库的 `.pre-commit-hooks.yaml`；嵌套的 `pcb/*.epcb2` 与 `sch/**/*.esch2` 会自动归并到唯一工程根目录，并优先使用 `<project>/.jlc-guard-baseline.json`。

---

## v0.7 可视化 PCB 审查看板与拖拽工作台

无需安装任何第三方前端框架或桌面软件，直接在浏览器中交互式查看 PCB 铜箔、定位违规图元与对比版本差异：

```powershell
# 1. 生成内嵌交互式 SVG PCB 看板的审查报告（点击问题行自动缩放高亮对应走线/焊盘/过孔）
python -m jlc_guard audit tests/fixtures/real/esphome_weather.epro2 --format html --output artifacts/weather_pcb.html

# 2. 生成 V1 → V2 叠加对比看板（新增标绿、删除标红、修改标橙，支持「叠加 / 仅变更 / 仅 V1 / 仅 V2」切换）
python -m jlc_guard diff examples/case2_power_buck_v1 examples/case2_power_buck_v2 --format html --output artifacts/diff_v1_v2.html

# 3. 启动本地轻量拖拽工作台（支持直接拖入 .epro / .epro2 归档或整个 .eprj3 文件夹进行 20 规则审查与 V1→V2 叠加对比）
python -m jlc_guard serve --port 8765 --open

# 4. 导出纯前端离线拖拽预览页（无需 Python 服务，双击打开即可拖入 .epcb2 / .epcb 渲染 PCB）
python -m jlc_guard viewer --output artifacts/jlc_guard_viewer.html
```

---

## 5 个构造测试案例 + 4 个真实开源工程回归集

- **构造测试案例**：由 [scripts/generate_examples.py](scripts/generate_examples.py) 按官方 V3/V2 格式生成，覆盖缺陷检出、语义 Diff、严格通过、损坏归档与 V2 兼容。
- **真实开源工程验证**（v0.2 新增）：已在 5 个真实开源工程（含 `.eprj3`、`.epro2`、`.epro`）上实测通过，其中 4 个紧凑工程已纳入 [tests/fixtures/real/](tests/fixtures/real/README.md) 随 CI 自动回归，详细前后对比见 [docs/real-project-audit-notes.md](docs/real-project-audit-notes.md)。

| 案例 | 输入工程 | 运行命令 | 预期结果 |
| --- | --- | --- | --- |
| **案例 1：缺陷检出与多步 Agent** | `examples/case1_esp32_iot_defects`（V3 `.eprj3`） | `python -m jlc_guard agent examples/case1_esp32_iot_defects --provider mock --format html --output artifacts/case1_esp32_report.html` | 退出码 `2`；检出重复位号 `R1`、未放置 `LED1`、10pF 非去耦电容、LCSC/封装/悬空网络/线宽/过孔/焊环/真实丝印重叠；`U99` 已被 `ticket` 删除；`TP1`/`H1` 零误报 |
| **案例 2：电源板 V1 → V2 语义 Diff** | `case2_power_buck_v1` vs `v2`（V3 `.eprj3`） | `python -m jlc_guard diff examples/case2_power_buck_v1 examples/case2_power_buck_v2 --format md --output artifacts/case2_diff_v1_v2.md` | 退出码 `0`；精确识别器件增删改、LCSC/阻值变更、新增 `PG` 网络及 `t1`/`t2`/`v1` 尺寸变更 |
| **案例 3：干净传感器板（`.eprj3` & `.epro`）** | `examples/case3_sensor_clean` 及 `.epro` | `python -m jlc_guard audit examples/case3_sensor_clean --strict --format html --output artifacts/case3_sensor_report.html` | 退出码 `0`；健康分 **100/100**，LCSC 覆盖率 **100%**，零误报 |
| **案例 4：损坏归档异常处理** | `examples/case4_corrupt_archive.epro` | `python -m jlc_guard audit examples/case4_corrupt_archive.epro` | 退出码 `1`；输出清晰中文报错，拒绝静默吞错 |
| **案例 5：V2 旧版 `.epro` 数组行兼容** | `examples/case5_v2_legacy.epro` | `python -m jlc_guard audit examples/case5_v2_legacy.epro --strict --format md --output artifacts/case5_v2_report.md` | 退出码 `0`；识别为 `v2_array`，严格模式 **100/100** 通过 |

一键复现全部案例：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_all_cases.ps1
```

运行完整单元测试（含本地 Mock HTTP 协议测试、v0.4 快照/修复/官方校验/回滚闭环测试与 MCP `stdio` 端到端管道测试）：

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

体验 v0.4 在线修复闭环（建议在工程副本上运行）：

```powershell
# 1. 核验本机嘉立创EDA专业版补丁 API 签名
python -m jlc_guard eda verify-apis
# 2. 执行修复闭环（自动创建快照 -> 执行补丁 -> 官方 format validate 门控 -> 重审前后对比）
python -m jlc_guard fix-plan <你的.eprj3工程目录> --apply --auto-open --format md
# 3. 如有需要，一键 SHA-256 校验回滚至修复前状态
python -m jlc_guard rollback <你的.eprj3工程目录>
```

---

## 大模型配置与 MCP 挂载

支持的环境变量：`DEEPSEEK_API_KEY`（`deepseek`）、`DASHSCOPE_API_KEY`（`qwen`）、`ZHIPU_API_KEY`（`glm`）、`MOONSHOT_API_KEY`（`kimi`）、`MINIMAX_API_KEY`（`minimax`）、`ANT_MAAS_API_KEY`（`ling`）、`OPENAI_API_KEY`（`openai`）、`OPENAI_COMPAT_API_KEY`（`openai_compat` 配合 `--base-url`）、`ANTHROPIC_API_KEY`（`claude`）、`GEMINI_API_KEY`（`gemini`）、`ollama` 本地服务。

> 说明：项目已完成 **6 家大模型厂商统一任务真机实测**（[docs/model-compat.md](docs/model-compat.md)），同时单测覆盖 OpenAI / Anthropic / Gemini 三类原生协议、Kimi 422 温度自适应重试与多厂商畸形 JSON 修复。

MCP 配置示例：

```json
{
  "mcpServers": {
    "jlc-guard": {
      "command": "python",
      "args": ["-m", "jlc_guard", "mcp"],
      "env": {
        "PYTHONPATH": "<仓库绝对路径>/src"
      }
    }
  }
}
```

## 迭代路线图

详见 [ROADMAP.md](ROADMAP.md) 与 [GitHub Milestones](https://github.com/z1749922757/jlc-guard/milestones)。

## 目标验收表

详见 [ACCEPTANCE.md](ACCEPTANCE.md)。

## 开源协议

[MIT License](LICENSE)
