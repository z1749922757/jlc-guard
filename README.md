# jlc-guard · 面向嘉立创EDA专业版的离线硬件质检、语义 Diff、可视化看板与 AI 闭环 Agent

`#嘉立创EDA AI生态热身赛` · **v1.0.1** · **Python 3.10–3.13** · **零强制第三方运行时依赖** · **MIT License** · **20 条规则 / 90 项自动化测试 / 6 家大模型实测**

> 🎬 **实机演示视频（B 站 1080p，含配音字幕）**：[点击观看完整 3 分 53 秒实机演示（BV1yq21zqEzj）](https://www.bilibili.com/video/BV1yq21zqEzj/)（短链：[b23.tv/8JQWPWD](https://b23.tv/8JQWPWD)）

**jlc-guard** 是面向 **嘉立创EDA专业版（`.eprj3` / `.epro` / `.epro2` / `lceda-pro` CLI / MCP）** 的开源 **“硬件界 ESLint + Git PR 审查机器人 + 可视化 PCB 看板 + 安全修复闭环 Agent”**。

> 与常见的“依赖桌面端运行 + 实时画图”的 MCP 桥接插件互补，`jlc-guard` 专注打通 **离线无 GUI 审查、Git/CI 增量门禁、PR 语义级 Diff、网页可视化图元定位与可回滚修复闭环**——无需打开桌面编辑器即可在 CI、终端、本地网页与 AI Agent 中全链路运行。

---

## 系统架构

```mermaid
flowchart LR
    Input["嘉立创工程输入<br/>.eprj3 目录 / .epro / .epro2"] --> Parser["V3 & V2 多子文档解析器<br/>ticket 归并 · 删除回放 · 几何提取"]
    Config["jlc-guard.toml<br/>标准/高精度档位 · 网络类别 · 豁免"] --> Engine["20 条确定性规则引擎<br/>ERC / DFM / BOM / SI-PI / QUALITY"]
    Parser --> Engine
    Parser --> Diff["语义级版本 Diff 引擎<br/>器件 / 网络 / 走线 / 过孔 / 规则"]

    Engine --> Baseline["Baseline 增量过滤<br/>仅拦截新增问题"]
    Baseline --> CI["Git / PR / CI 集成<br/>SARIF 2.1.0 · GitHub Action · pre-commit"]
    Diff --> CI

    Engine --> Visual["可视化 PCB 看板 (SVG)<br/>点击定位 · V1→V2 叠加 · 拖拽工作台"]
    Diff --> Visual

    Engine --> Agent["多步 Tool-Calling Agent & MCP<br/>6 厂商实测 · 11 个 MCP 工具"]
    Diff --> Agent

    Engine --> Fix["安全修复闭环 (Dry-Run 默认)<br/>SHA-256 快照 · 双引擎补丁 · format validate 门控"]
    Fix --> CLI["嘉立创EDA专业版 CLI<br/>lceda-pro invoke / validate / rollback"]
```

---

## 与现有项目的差异对比

| 能力维度 | **jlc-guard** | 纯桌面端画图 MCP 插件 | 传统 EDA 客户端基础 DRC |
| --- | --- | --- | --- |
| **离线无 GUI 运行（Linux CI / 容器）** | ✅ 零依赖纯 Python，毫秒级离线审查 | ❌ 强依赖运行中的桌面端与插件 | ❌ 需本地安装并启动桌面 GUI |
| **Git PR 语义级 Diff 与自动评论** | ✅ 可复用 `action.yml`，自动评论器件/网络/走线/过孔 Diff 与健康分变化 | ❌ 面向交互式画图，非 CI 审查 | ❌ 仅本地比对，无法接入 PR 门禁 |
| **GitHub Code Scanning (SARIF 2.1.0)** | ✅ 原生导出，精确映射 `.esch2/.epcb2` 行号与稳定指纹 | ❌ 不支持 | ❌ 不支持 |
| **增量基线（仅报新增）与可追溯豁免** | ✅ 支持 JSON/工程基线、TOML 豁免与器件属性豁免 | ❌ 通常无基线/豁免审计 | ⚠️ 局部规则屏蔽，难跨 Git 团队追踪 |
| **网页可视化 PCB 看板 & V1→V2 叠加** | ✅ 独立 HTML/SVG 点击高亮定位 + 新增标绿/删除标红 + 拖拽工作台 | ⚠️ 依赖主程序画布 | ⚠️ 仅客户端内部可见，难分享审阅 |
| **AI 修复安全门控与一键回滚** | ✅ 默认 Dry-Run + SHA-256 快照 + 官方 `format validate` 失败自动回滚 | ⚠️ 直接操作画布，多依赖手动 Ctrl+Z | ❌ 仅提示，无 AI 补丁规划 |
| **多厂商大模型真机兼容性实测** | ✅ 已实测 6 家厂商 14/14 全部通过，0 幻觉规则，支持离线 `mock` | ⚠️ 通常仅验证单一模型 | ❌ 无 AI Agent |

---

## 核心特性总览

1. **官方 V3 & V2 全量格式解析**（[parser.py](src/jlc_guard/parser.py)）：
   - 对齐 `easyeda/easyeda-format-skill` V3 `outer||inner|` 多子文档日志格式，支持 `DOCHEAD` 拆分、`ticket` 乱序归并、`||""|` / `DELETE_DOC` 删除回放、`DEVICE`/`FOOTPRINT` 库映射、底层焊盘 Y 轴镜像与 `PAD_NET` 解析。
   - 兼容 EasyEDA Pro `.epro2`（`project2.json` + `.epru`）与 V2 `.epro`（`.esch`/`.epcb` 数组行），自动过滤图框、电源网标与仿真目录。
2. **20 条硬件质检规则 + 可配置工艺档位与豁免**（[rules.py](src/jlc_guard/rules.py)、[config.py](src/jlc_guard/config.py)、[geometry.py](src/jlc_guard/geometry.py)）：
   - **ERC（3 条）**：`JLC-ERC-001` 原理图/PCB 独立位号重复（兼容多单元符号 `LM358.1/.2`）、`JLC-ERC-002` 悬空单节点网络、`JLC-ERC-003` 原理图 ↔ PCB 未放置器件。
   - **BOM & 质量（4 条）**：`JLC-BOM-001/002/003` LCSC 料号与封装完整性（排除 `TP/H/MH/FID` 及 `Add into BOM=false`）、`JLC-QUA-001` 标称值完整性。
   - **DFM（9 条）**：`JLC-DFM-001~005` 最小线宽/电源线宽/过孔孔径/过孔焊环/真实丝印上焊盘重叠；`JLC-DFM-006/007` 异网走线间及走线到旋转圆角/通孔焊盘最小间距（中位数分割空间索引加速）；`JLC-DFM-008` 板框闭合与面积检查；`JLC-DFM-009` 自定义网络类别最小线宽。
   - **SI/PI（4 条）**：`JLC-SIPI-001` IC 电源去耦电容（跨接 GND 且 ≥10nF）；`JLC-SIPI-002` IPC-2221 载流最小线宽；`JLC-SIPI-003` 差分对长度匹配；`JLC-SIPI-004` 晶振到负载电容及主控芯片 PCB 实测距离。
   - 支持 `jlc-guard.toml` 配置嘉立创 `standard`（标准 5 mil）/ `high_precision`（高精度 3.5 mil）两档工艺、`[net_classes.*]`、`[net_currents]`、`[[diff_pairs]]`，以及配置/器件属性双源可追溯豁免。
3. **Git / PR / CI 深度集成**（[sarif.py](src/jlc_guard/sarif.py)、[baseline.py](src/jlc_guard/baseline.py)、[pr_comment.py](src/jlc_guard/pr_comment.py)、[precommit.py](src/jlc_guard/precommit.py)、[action.yml](action.yml)）：
   - 导出 GitHub Code Scanning 兼容的 **SARIF 2.1.0**，精确回溯 `.esch2`/`.epcb2` 真实记录行号与稳定指纹。
   - 支持 JSON 快照或旧版工程作为 `--baseline`（仅报新增问题），提供 `jlc-guard pr-comment`、可复用复合 **GitHub Action**（支持自动提取 `base-ref`、Sticky PR 评论与可选 SARIF 上传）、`.pre-commit-hooks.yaml` 及免依赖 `jlc-guard install-hook`。
4. **可视化 PCB 审查看板与拖拽式工作台**（[pcb_svg.py](src/jlc_guard/pcb_svg.py)、[report_html.py](src/jlc_guard/report_html.py)、[web_viewer.py](src/jlc_guard/web_viewer.py)）：
   - HTML 报告内嵌高帧率 SVG PCB 画布（顶层/底层/内层铜箔、通孔/旋转圆角焊盘、过孔、丝印、圆弧板框），支持滚轮缩放、拖拽平移、分层开关与 **点击问题行自动居中高亮定位图元**（并支持点击图元反向定位问题行）。
   - `jlc-guard diff --format html` 提供 **V1 → V2 叠加对比视图**（新增标绿、删除标红、修改标橙，支持「叠加 / 仅变更 / 仅 V1 / 仅 V2」四种模式）。
   - `jlc-guard serve` 启动本地轻量拖拽工作台（支持直接拖入 `.epro`/`.epro2` 归档或 `.eprj3` 文件夹）；`jlc-guard viewer` 导出纯前端离线拖拽预览页。
5. **安全修复闭环、多步 AI Agent 与 11 工具 MCP Server**：
   - `fix-plan --apply` 默认安全 `dry-run`；执行前自动创建 SHA-256 快照（`.jlc-guard-snapshots/`），支持 `cli`（实时客户端）/ `source`（V3 追加补丁 + 官方 `lceda-pro format validate` 硬门控，失败自动回滚）双引擎及 `jlc-guard rollback` 一键恢复。
   - 多步 Tool-Calling Agent 统一适配 10+ 厂商与离线 `mock`，原生提供 11 个 stdio MCP 工具。

---

## 真实开源工程与多模型实测结果

### 1. 4 个真实开源工程回归集实测（详见 [docs/real-project-audit-notes.md](docs/real-project-audit-notes.md)）

| 真实开源工程 | 格式 | 走线 / 焊盘 / 过孔 / 板框段 | 标准工艺 (`standard`) | 高精度工艺 (`high_precision`) | 说明 |
| --- | --- | --- | --- | --- | --- |
| `tests/fixtures/real/LED-Board` | `.eprj3` (V3) | `41 / 37 / 4 / 4` | **100 / 100**（0 告警） | **100 / 100**（0 告警） | 完整验证 `fix-plan --apply` 闭环：**55 → 100**，官方 `format validate` 0 error / 0 warning，SHA-256 一键回滚恢复（[实测报告](docs/cli-apply-verification.md)） |
| `tests/fixtures/real/eprj3-example` | `.eprj3` (V3) | `2 / 25 / 0 / 4` | **99 / 100**（仅 1 条丝印提示） | **99 / 100** | 覆盖多页原理图 + 仿真目录过滤 + 真实封装焊盘重建 |
| `tests/fixtures/real/esphome_weather.epro2` | `.epro2` (V3) | `217 / 145 / 40 / 8` | **79 / 100**（电源线宽 + 丝印） | **99 / 100**（仅丝印） | 真实圆角板框 `ARC` + 高密度双面板，高精度档位自动适配 10 mil 电源线 |
| `tests/fixtures/real/Daaga1.3V.epro` | `.epro` (V2) | `657 / 0 / 411 / 188` | **20 / 100**（真实缺 LCSC/悬空/去耦） | **20 / 100** | 657 条走线 / 411 过孔 / 188 段复杂异形板框零误报 |

### 2. 6 家大模型厂商统一任务实测（详见 [docs/model-compat.md](docs/model-compat.md)）

在 `T1_esp32_defects` 与 `T2_buck_v1_v2_diff` 两组任务下完成两轮端到端实测（原始日志存档 [docs/eval_logs/v0.3_multi_model_eval.json](docs/eval_logs/v0.3_multi_model_eval.json)）：
- **DeepSeek (`deepseek-v4.1-flash-1214`)**、**通义千问 (`qwen4-max`)**、**智谱 (`glm-5.4`)**、**月之暗面 (`kimi-k3.1-pro`)**、**MiniMax (`minimax-m4`)**、**蚂蚁百灵 (`ling-3.2-air`)** + **离线 Mock 基线**，第二轮 **14 / 14 全部通过**，**0 幻觉规则编号**，**0 编造 LCSC 料号**。

---

## 快速开始

### 安装

要求 **Python >= 3.10**，零强制第三方依赖（Python 3.11+ 直接使用标准库 `tomllib`；仅 Python 3.10 读取 TOML 需可选安装 `tomli`）。

```powershell
# 源码直接运行
cd jlc-guard
$env:PYTHONPATH = "src"
python -m jlc_guard doctor

# 或可编辑安装 / 构建标准 wheel 安装
pip install -e .
# Python 3.10 如需读取 jlc-guard.toml：pip install -e ".[toml]"
jlc-guard --version
```

### 常用命令速查

```powershell
# 1. 查看全部 20 条规则目录
jlc-guard rules --format md

# 2. 离线审查并生成内嵌 SVG PCB 交互看板（点击问题行自动高亮定位）
jlc-guard audit tests/fixtures/real/esphome_weather.epro2 --format html --output artifacts/weather_pcb.html
jlc-guard audit examples/case3_sensor_clean --profile high_precision --strict

# 3. 导出 SARIF 2.1.0 与“仅报新增问题”增量基线
jlc-guard audit examples/case1_esp32_iot_defects --format sarif --output artifacts/jlc-guard.sarif
jlc-guard audit examples/case1_esp32_iot_defects --save-baseline artifacts/baseline.json --format json
jlc-guard audit examples/case1_esp32_iot_defects --baseline artifacts/baseline.json --strict

# 4. V1 → V2 语义 Diff（Markdown 与交互式 SVG 叠加对比看板）
jlc-guard diff examples/case2_power_buck_v1 examples/case2_power_buck_v2 --format html --output artifacts/diff_v1_v2.html

# 5. 生成 GitHub PR Sticky Review Comment
jlc-guard pr-comment examples/case2_power_buck_v2 --baseline examples/case2_power_buck_v1 --format md

# 6. 启动本地拖拽式可视化 PCB 工作台 / 导出纯前端离线预览页
jlc-guard serve --port 8765 --open
jlc-guard viewer --output artifacts/jlc_guard_offline_viewer.html

# 7. 本地 Git pre-commit 钩子（免 pre-commit pip 包）
jlc-guard install-hook --repo . --strict
jlc-guard pre-commit --staged --strict

# 8. 安全修复闭环与 SHA-256 一键回滚（建议在真实立创 .eprj3 工程副本运行，例如 tests/fixtures/real/LED-Board）
jlc-guard eda verify-apis
jlc-guard fix-plan <真实.eprj3工程副本目录> --apply --auto-open --format md
jlc-guard rollback <真实.eprj3工程副本目录>
```

---

## 可复用 GitHub Action & MCP 挂载

### GitHub Action（在 PR 中自动评论语义 Diff 与新增问题）

```yaml
- uses: actions/checkout@v7
  with:
    fetch-depth: 0 # 允许 base-ref 从 Git 历史提取基线版本
- uses: z1749922757/jlc-guard@v1.0.1
  with:
    project-path: boards/Power
    base-ref: origin/${{ github.base_ref }}
    profile: standard
    strict: "true"
    comment-pr: "true"
    upload-sarif: "true"
    fail-on-findings: "true"
```

示例工作流见 [.github/workflows/jlc-guard-pr-review.yml](.github/workflows/jlc-guard-pr-review.yml) 与 [.github/workflows/jlc-guard-ci.yml](.github/workflows/jlc-guard-ci.yml)。

### MCP Server (`stdio` JSON-RPC 2.0，11 个工具)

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

支持大模型环境变量：`DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY`、`ZHIPU_API_KEY`、`MOONSHOT_API_KEY`、`MINIMAX_API_KEY`、`ANT_MAAS_API_KEY`、`OPENAI_API_KEY`、`OPENAI_COMPAT_API_KEY`（配合 `--base-url`）、`ANTHROPIC_API_KEY`、`GEMINI_API_KEY` 与本地 `ollama`。

---

## 一键验证与测试案例

- **目标验收表（每项附独立可复现命令）**：详见 [ACCEPTANCE.md](ACCEPTANCE.md)
- **一键运行全部验收命令与打包自检**：
  ```powershell
  python scripts/verify_acceptance.py
  ```
- **一键复现全部案例报告**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts/run_all_cases.ps1
  ```
- **运行全部 90 项单元测试与集成测试**：
  ```powershell
  $env:PYTHONPATH = "src"
  python -m unittest discover -s tests -v
  ```

---

## 局限性坦白说明

为帮助硬件工程师理性评估使用边界，以下明确列出当前版本的已知局限：

1. **离线几何间距不能替代 EDA 全量 DRC**：`JLC-DFM-006/007` 覆盖带几何坐标的直线铜箔走线及圆形/矩形/圆角焊盘间距，暂不覆盖动态覆铜（Copper Pour）、异形多边形焊盘、孤岛铜皮与过孔间间距；正式投板前仍应执行嘉立创EDA专业版内置全量 DRC。
2. **实时画布 `cli` 引擎依赖桌面客户端登录状态**：当本机未登录嘉立创EDA专业版账号时，`--engine auto` 会自动关闭临时无头会话并回退至官方 V3 `ticket + 1` 追加补丁 + `lceda-pro format validate` 硬门控；需在可见画布实时录屏修改时请先登录桌面端并传入 `--engine cli --auto-open --no-headless`。
3. **规则启发式匹配边界**：差分对自动识别与晶振识别基于常见硬件命名/属性约定；对于非标准命名、特殊拓扑或单板无嵌入式焊盘的旧版 V2 工程，建议在 [jlc-guard.toml](examples/jlc-guard.example.toml) 中显式声明 `[[diff_pairs]]`、`[net_classes.*]` 或 `[[waivers]]`。
4. **本地网页工作台定位**：`jlc-guard serve` 默认仅绑定 `127.0.0.1`、限制单次上传 ≤ 50 MB 且自动销毁临时目录，定位为本机个人/局域网受控审阅工具，不建议直接暴露至公网。
5. **纯前端离线预览能力边界**：`jlc-guard viewer` 导出的静态 HTML 可脱离 Python 直接解析 `.epcb2` / `.epcb` 渲染 PCB，但 `.epro` / `.epro2` 压缩包解析与完整 20 条规则审查需通过 CLI 或 `jlc-guard serve` 本地服务执行。

---

## 相关文档与路线图

- 迭代路线图：[ROADMAP.md](ROADMAP.md)
- 目标验收表（含逐条复现命令）：[ACCEPTANCE.md](ACCEPTANCE.md)
- 更新日志：[CHANGELOG.md](CHANGELOG.md)
- 真实工程差异分析：[docs/real-project-audit-notes.md](docs/real-project-audit-notes.md)
- 6 厂商大模型实测报告：[docs/model-compat.md](docs/model-compat.md)
- 嘉立创EDA CLI 在线修复实测：[docs/cli-apply-verification.md](docs/cli-apply-verification.md)
- 实机演示视频（B 站 1080p）：[BV1yq21zqEzj](https://www.bilibili.com/video/BV1yq21zqEzj/)（短链：[b23.tv/8JQWPWD](https://b23.tv/8JQWPWD)）
- 演示视频分镜与录屏脚本：[docs/demo-video-script.md](docs/demo-video-script.md)
- 参赛提交前终检清单：[docs/submission-checklist.md](docs/submission-checklist.md)
- 开源协议：[MIT License](LICENSE)
