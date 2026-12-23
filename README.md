# jlc-guard · 嘉立创EDA专业版 AI 硬件质检与安全修复 Agent

`#嘉立创EDA AI生态热身赛`

**jlc-guard** 是面向 **嘉立创EDA专业版（`.eprj3` / `.epro` / 内置 CLI / MCP）** 的开源 **AI 硬件质检、语义 Diff、安全修复与 MCP 闭环 Agent**。

> 在 “Vibe Hardware / 许愿式硬件开发” 时代，AI 写原理图与 PCB 很快，但容易**漏接去耦电容、漏绑或错填 LCSC 料号、违反嘉立创 DFM 工艺下限、产生悬空网络**，且 `.eprj3` 变更难以做 Git 评审。  
> `jlc-guard` 在打样前为你把好最后一道关：**零第三方依赖开箱即用，既支持离线 CI 批跑，也支持多模型 AI Agent 推理与 MCP 挂载，还预留了 `easyeda-pro invoke` 在线修复补丁接口。**

---

## 核心亮点

1. **直接解析 `.eprj3` / `.epro`（无需 GUI）**：原生支持嘉立创EDA专业版 `.eprj3` 目录（`.esch2` / `.epcb2` 的 `outer||inner|` 日志格式）与 `.epro` / `.zip` 归档包，适合本地自检与 GitHub Actions CI。
2. **12 条高价值 ERC / DFM / BOM / SI-PI 规则**：
   - `JLC-BOM-001/002/003`：LCSC 料号缺失/格式异常、封装缺失
   - `JLC-ERC-001/002/003`：位号重复、悬空单节点网络、器件未放置到 PCB
   - `JLC-SIPI-001`：芯片电源网络去耦电容检查
   - `JLC-DFM-001~005`：最小线宽、电源走线宽度、过孔钻孔下限、过孔焊环宽度、丝印上焊盘
   - `JLC-QUA-001`：器件标称值完整性检查
3. **语义级 Git Diff**：不再对着原始 JSON 肉眼找不同——精确对比器件增删改、LCSC 料号变化、网络与引脚连接变化、PCB 最小线宽/孔径指标。
4. **安全修复计划（默认 Dry-Run）**：每条告警自动附带**目标验收表、影响范围、检验依据、回滚说明与 `easyeda-pro invoke` JS 补丁脚本**。
5. **多厂商大模型 Agent 统一适配**：内置统一协议层（零第三方依赖），支持 **DeepSeek、通义千问 Qwen、OpenAI、Anthropic Claude、Google Gemini、Ollama 本地模型**，以及 **`mock` 离线确定性推理引擎**（缺少 API Key 时自动优雅降级，确保评委与 CI 100% 可复现）。
6. **原生 MCP Server (`stdio`)**：直接挂载到 Cursor、Claude Code、Codex、Google Antigravity 等 AI 客户端。
7. **交互式中文 HTML 审查报告**：带健康分、KPI 卡片、严重度一键筛选与 AI 分析摘要，适合团队审阅与录屏演示。

---

## 快速安装与环境检查

要求：**Python >= 3.10**（核心功能零第三方依赖，不需要 `pip install` 任何外部库）。

```powershell
# 1. 克隆仓库后进入目录
cd jlc-guard

# 2. 环境自检（自动探测嘉立创EDA CLI 与大模型 Key 状态）
$env:PYTHONPATH = "src"
python -m jlc_guard doctor
```

（可选）安装为命令行工具：

```powershell
pip install -e .
jlc-guard doctor
```

---

## 4 个可复现测试案例

项目内置 `scripts/generate_examples.py` 与 `examples/` 目录，覆盖**缺陷检测、版本对比、干净工程严格通过、损坏文件异常处理**四类真实场景：

| 案例 | 输入工程 | 运行命令 | 预期结果 |
| --- | --- | --- | --- |
| **案例 1：缺陷检出与修复闭环** | `examples/case1_esp32_iot_defects` | `python -m jlc_guard agent examples/case1_esp32_iot_defects --provider mock --format html --output artifacts/case1_esp32_report.html` | 退出码 `2`；准确检出缺失去耦电容、LCSC 异常/缺失、缺失封装、悬空网络、未放置器件、过细线宽、过小过孔/焊环与丝印上焊盘，并生成修复计划与交互式 HTML 报告 |
| **案例 2：电源板 V1 → V2 语义 Diff** | `case2_power_buck_v1` vs `v2` | `python -m jlc_guard diff examples/case2_power_buck_v1 examples/case2_power_buck_v2 --format md --output artifacts/case2_diff_v1_v2.md` | 退出码 `0`；精确识别新增 `C2`、删除 `D1`、修改 `L1` 料号与 `R1` 阻值、新增 `PG` 网络以及最小线宽/孔径改善 |
| **案例 3：干净传感器板严格通过（`.eprj3` & `.epro`）** | `examples/case3_sensor_clean` 及 `.epro` | `python -m jlc_guard audit examples/case3_sensor_clean --strict --format html --output artifacts/case3_sensor_report.html` | 退出码 `0`；健康分 **100/100**，LCSC 覆盖率 **100%**，零误报 |
| **案例 4：损坏归档异常处理** | `examples/case4_corrupt_archive.epro` | `python -m jlc_guard audit examples/case4_corrupt_archive.epro` | 退出码 `1`；输出清晰中文报错信息，拒绝静默吞错 |

一键跑完上述全部案例（Windows PowerShell）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_all_cases.ps1
```

运行完整自动化测试套件：

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

---

## 接入主流大模型（AI Agent 赛道）

设置对应环境变量即可启用真实大模型分析（未设置时自动回退至离线确定性推理，绝不崩溃）：

| 提供商 | `--provider` | 环境变量 | 默认模型 |
| --- | --- | --- | --- |
| DeepSeek | `deepseek` | `DEEPSEEK_API_KEY` | `deepseek-chat` |
| 通义千问 Qwen | `qwen` | `DASHSCOPE_API_KEY` | `qwen-plus` |
| OpenAI | `openai` | `OPENAI_API_KEY` | `gpt-4o-mini` |
| Anthropic Claude | `claude` | `ANTHROPIC_API_KEY` | `claude-sonnet-4-20250514` |
| Google Gemini | `gemini` | `GEMINI_API_KEY` | `gemini-2.5-flash` |
| Ollama 本地模型 | `ollama` | 无需（默认 `localhost:11434`） | `qwen2.5-coder:7b` |
| 离线确定性引擎 | `mock` | 无需 | `deterministic-offline-v1` |

示例：

```powershell
$env:DEEPSEEK_API_KEY = "sk-your-key"
python -m jlc_guard agent examples/case1_esp32_iot_defects --provider deepseek --format html --output artifacts/case1_deepseek.html
```

---

## 挂载为 MCP Server

在 Cursor / Claude Code / Codex / Antigravity 的 MCP 配置中添加：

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

暴露的 MCP 工具：
- `jlc_doctor`：检测本地 CLI 与大模型配置
- `jlc_audit`：审查 `.eprj3` / `.epro` 工程
- `jlc_diff`：输出两版工程语义 Diff
- `jlc_fix_plan`：生成目标验收表与 JS 修复补丁
- `jlc_agent_review`：运行完整 AI Agent 审查闭环

---

## 目标验收表

详见 [ACCEPTANCE.md](ACCEPTANCE.md)。

## 开源协议

[MIT License](LICENSE) · 欢迎 Star / Issue / PR！
