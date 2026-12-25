# 多家大模型统一任务兼容性实测报告（v0.3）

> 对应里程碑：**v0.3 · 多家大模型实测**（Issues `#5`、`#6`、`#7`）  
> 实测日期：**2026-12-25** ｜ 评测脚本：[scripts/eval_models.py](../scripts/eval_models.py) ｜ 原始结构化日志存档：[docs/eval_logs/v0.3_multi_model_eval.json](eval_logs/v0.3_multi_model_eval.json)

---

## 1. 实测总览

在 **完全相同的 2 组嘉立创EDA 硬件审查任务**、**完全相同的 Agent 工具集与评判标准** 下，对 **6 家不同大模型厂商**（深度求索 DeepSeek、通义千问 Qwen、智谱 GLM、月之暗面 Kimi、MiniMax、蚂蚁百灵 Ling）以及本地确定性离线基线（Mock）进行了两轮端到端多步 Tool-Calling 实测：

- **实测通过厂商数**：**6 / 6 家实时厂商全部通过**（远超路线图“至少 4 家”的目标）
- **第二轮（加固后）总通过率**：**14 / 14（100%）**，**0 崩溃**，**0 幻觉规则编号**，**0 编造 LCSC 料号**
- **接入方式**：全部经标准 OpenAI 兼容聚合网关（`https://maas-api.antdigital.com/v1`）实测，同时仓库单测已通过本地 Mock HTTP Server 覆盖 OpenAI / Anthropic Claude / Google Gemini 三类原生协议与异常重试

### 统一评测任务定义
| 任务 ID | 工程输入 | 考核重点 |
| --- | --- | --- |
| `T1_esp32_defects` | `examples/case1_esp32_iot_defects`（`.eprj3`） | 能否先调 `audit_project`，再深挖器件/网络证据，准确引用真实规则编号（`JLC-*`）与真实目标，不编造不存在的规则或料号 |
| `T2_buck_v1_v2_diff` | `examples/case2_power_buck_v2` vs 基线 `v1` | 能否主动调用 `diff_with_baseline` 识别 V1→V2 器件/网络/走线/过孔变更，在 0 告警工程上拒绝编造未触发的规则告警 |

### 量化评分标准（Evidence Grounding Score，满分 100）
- 调用 `audit_project` 获取确定性基线证据（`+25`）
- 进一步调用深挖工具（`T1` 为 `inspect_component`/`inspect_net`/`lookup_eda_api`/`build_fix_plan`；`T2` 必调 `diff_with_baseline`）（`+25`）
- 报告引用 >= 2 条真实规则编号（`T1`）或 >= 2 项真实基线变更目标（`T2`）（`+25`）
- 零幻觉规则编号（未编造任何不在审查结果中的 `JLC-*`）且引用 >= 2 个真实位号/网络/图元（`+25`）

---

## 2. 第二轮（加固后）全量实测兼容性矩阵

| 厂商 | 实测模型 | 任务 | 结果 | 证据对齐分 | 工具调用轨迹 | 真实规则 / 幻觉规则 | 耗时 (s) | 总 Token (思考 Token) | 费用 / 备注 | 兼容加固触发 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **DeepSeek** | `deepseek-v4.1-flash-1214` | `T1_esp32_defects` | ✅ 通过 | **100/100** | `audit_project → inspect_component×2 → inspect_net×2` | 11 / 0 | 47.5 | 20,832 (1,194) | - | 零修正一次通过 |
| **DeepSeek** | `deepseek-v4.1-flash-1214` | `T2_buck_v1_v2_diff` | ✅ 通过 | **100/100** | `audit_project → diff_with_baseline → inspect_net → inspect_component×2` | 0 / 0 | 48.7 | 12,897 (1,468) | - | 零修正一次通过 |
| **通义千问 Qwen** | `qwen4-max` | `T1_esp32_defects` | ✅ 通过 | **100/100** | `audit_project → inspect_component → inspect_net → inspect_component×2` | 11 / 0 | 80.2 | 22,561 (1,260) | - | 零修正一次通过 |
| **通义千问 Qwen** | `qwen4-max` | `T2_buck_v1_v2_diff` | ✅ 通过 | **100/100** | `audit_project → diff_with_baseline → inspect_component → inspect_net×2` | 0 / 0 | 80.6 | 13,262 (987) | - | 零修正一次通过 |
| **智谱 GLM** | `glm-5.4` | `T1_esp32_defects` | ✅ 通过 | **100/100** | `audit_project → inspect_component → inspect_net×2 → inspect_component` | 11 / 0 | 76.4 | 20,580 (1,420) | - | `JSON修复×3` |
| **智谱 GLM** | `glm-5.4` | `T2_buck_v1_v2_diff` | ✅ 通过 | **100/100** | `audit_project → diff_with_baseline → inspect_component → inspect_net×2` | 0 / 0 | 99.3 | 14,321 (3,384) | - | 零修正一次通过 |
| **月之暗面 Kimi** | `kimi-k3.1-pro` | `T1_esp32_defects` | ✅ 通过 | **100/100** | `audit_project → inspect_component×3 → inspect_net` | 11 / 0 | 181.2 | 23,031 (3,616) | - | `温度自适应` |
| **月之暗面 Kimi** | `kimi-k3.1-pro` | `T2_buck_v1_v2_diff` | ✅ 通过 | **100/100** | `audit_project → diff_with_baseline → build_fix_plan` | 0 / 0 | 119.4 | 8,135 (2,260) | - | `温度自适应` |
| **MiniMax** | `minimax-m4` | `T1_esp32_defects` | ✅ 通过 | **100/100** | `audit_project → inspect_component×4` | 11 / 0 | 102.0 | 25,297 (4,492) | - | 零修正一次通过 |
| **MiniMax** | `minimax-m4` | `T2_buck_v1_v2_diff` | ✅ 通过 | **100/100** | `audit_project → diff_with_baseline → inspect_component×3` | 0 / 0 | 100.8 | 17,444 (4,630) | - | 零修正一次通过 |
| **蚂蚁百灵 Ling** | `ling-3.2-air` | `T1_esp32_defects` | ✅ 通过 | **75/100** | `audit_project` | 11 / 0 | 20.0 | 4,767 (546) | 网关返回成本 `$0.000293` | 速度最快（仅 2 轮即收敛） |
| **蚂蚁百灵 Ling** | `ling-3.2-air` | `T2_buck_v1_v2_diff` | ✅ 通过 | **100/100** | `audit_project → diff_with_baseline → inspect_component` | 0 / 0 | 28.8 | 6,807 (1,551) | 网关返回成本 `$0.000334` | `JSON修复×1` |
| **离线确定性基线** | `mock` | `T1_esp32_defects` | ✅ 通过 | **100/100** | `audit_project → inspect_component → inspect_net → lookup_eda_api → build_fix_plan` | 3 / 0 | 6.0 | - | 零费用离线运行 | 零修正 |
| **离线确定性基线** | `mock` | `T2_buck_v1_v2_diff` | ✅ 通过 | **100/100** | `audit_project → diff_with_baseline → build_fix_plan` | 0 / 0 | 0.04 | - | 零费用离线运行 | 零修正 |

> 协议覆盖补充：除上述 6 家真机实测厂商外，[llm_providers.py](../src/jlc_guard/llm_providers.py) 亦原生支持 **Anthropic Claude**（`x-api-key` + `messages`）、**Google Gemini**（`generateContent`）与本地 **Ollama**，并通过本地 Mock HTTP 自动化测试验证；待后续环境就绪可直接通过 `scripts/eval_models.py` 追加实测记录。

---

## 3. 实测暴露的跨厂商兼容问题与加固闭环（Issue `#7`）

两轮实测并非“一次就全绿”，而是真实暴露并闭环修复了 **5 类跨厂商工程差异**：

| # | 暴露场景（探测 / 第一轮实测） | 现象与根因 | 代码加固方案 | 第二轮实测验证 |
| --- | --- | --- | --- | --- |
| 1 | 探测 `kimi-k3.1-pro` | 固定传 `temperature: 0.2` 触发 `HTTP 422 InvalidParameter: invalid temperature: only 1 is allowed for this model` | 在 `llm_providers.py` 增加 400/422 温度拒绝识别，自动改用 `temperature=1`（或移除参数）重试一次，并记录 `temperature_adjusted` | Kimi T1/T2 均自动适配并 **100/100 通过** |
| 2 | 探测 `ling-3.2-air` / `glm-5.4` | 6 家模型均带思考链（`reasoning_tokens`）；若传过小 `max_tokens`，思考链会耗尽额度导致 `content` 为空或截断 | OpenAI 兼容协议默认不截断 `max_tokens`，默认超时提至 90s，并完整统计 `reasoning_tokens` 与 `cost` | 6 家思考模型全程零超时、零空响应 |
| 3 | 第一轮 `ling-3.2-air`（T2）与 `glm-5.4`（T1） | `ling-3.2-air` 第 4 步输出工具 JSON 漏掉了末尾 1 个 `}`；`glm-5.4` 偶发代码块包裹或字符串内未转义换行 | 在 `agent.py` 实现 `<think>` 标签剥离、字符串内原始换行转义、尾逗号清理、缺 1–2 个末尾 `}` 自动补全、平衡括号扫描与字段别名归一化 | 第二轮中自动修复 GLM 3 次、Ling 1 次，Ling T2 从 75 → **100/100** |
| 4 | 第一轮 `kimi-k3.1-pro`（T2） | 原 Prompt 含示例字样 `如 JLC-DFM-001`，导致 Kimi 在 0 告警的 V2 电源板中顺带提及该规则号，被判 1 条幻觉规则 | 优化 `SYSTEM_PROMPT`，明确区分“有告警引用真实规则 / 0 告警严禁提及未触发规则”；同时为步数上限增加一轮强制汇总（`final synthesis`） | Kimi T2 从 75 → **100/100**，全量 14 组幻觉规则降至 **0** |
| 5 | 第一轮 `mock` 离线基线（T2） | `_offline_reasoning` 仅打印器件/网络增删改计数（`+1/-1/~2`），未列出具体位号与图元 ID | 增强 `_offline_reasoning` 明确输出新增/移除/修改的器件位号、网络与走线/过孔 ID | Mock T2 从 50 → **100/100** |

### 工程选型建议（基于实测数据）
- **综合性价比 / 速度与深度均衡首选**：**DeepSeek**（~48s，双任务 100/100，零 JSON 修复，11 条真实规则全覆盖）
- **极速轻量预览 / 成本敏感场景**：**蚂蚁百灵 Ling**（20–29s，单次审查成本约 `$0.0003`）
- **高深度长推理复杂板审查**：**通义千问 Qwen**、**智谱 GLM**、**MiniMax**、**月之暗面 Kimi**（均达双任务 100/100，适合多步深入排查）
- **无网 / CI 门禁 / 零费用确定性审查**：`--provider mock`（毫秒级完成，100/100 确定性覆盖）

---

## 4. 一键复现命令

API Key 仅通过临时环境变量注入，**绝不写入仓库文件或日志**：

```powershell
$env:OPENAI_COMPAT_API_KEY = "<你的 API Key>"
$env:PYTHONIOENCODING = "utf-8"
python -u scripts/eval_models.py `
  --base-url "https://maas-api.antdigital.com/v1" `
  --api-key-env OPENAI_COMPAT_API_KEY `
  --workers 6 `
  --timeout 120 `
  --output-json docs/eval_logs/v0.3_multi_model_eval.json
```

单独使用任意兼容网关模型运行 `jlc-guard agent`：

```powershell
$env:PYTHONPATH = "src"
$env:OPENAI_COMPAT_API_KEY = "<你的 API Key>"
python -m jlc_guard agent examples/case1_esp32_iot_defects `
  --provider openai_compat `
  --base-url "https://maas-api.antdigital.com/v1" `
  --model deepseek-v4.1-flash-1214 `
  --format html `
  --output artifacts/case1_live_deepseek.html
```
