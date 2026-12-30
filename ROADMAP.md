# jlc-guard 迭代路线图

> 赛事截止日期：**2027-02-12** ｜ 赛事话题：`#嘉立创EDA AI生态热身赛`  
> 进度跟踪：[GitHub Milestones](https://github.com/z1749922757/jlc-guard/milestones)

## 总览

| 版本 | 时间 | 主题 | 解决的评审风险 |
| --- | --- | --- | --- |
| v0.2 | 12/24 – 12/30 | 真实工程验证 | “只在自造样例上能跑” |
| v0.3 | 12/31 – 1/06 | 多家大模型实测 | 兼容性加分、Agent 真实性 |
| v0.4 | 1/07 – 1/13 | 嘉立创EDA CLI 在线修复闭环 | 说了能修但没真修过 |
| v0.5 | 1/14 – 1/20 | 规则扩展 + 可配置工艺档位 | 规则太少、阈值写死 |
| v0.6 | 1/21 – 1/27 | Git / PR / CI 深度集成 | 突出与现有 MCP 工具的差异 |
| v0.7 | 1/28 – 2/03 | 可视化 PCB 审查看板 | 演示效果、大众评审 |
| v0.8 | 2/04 – 2/09 | 文档、视频、打包 | 材料完整性 |
| v1.0 | 2/10 – 2/11 | 冻结并提交（2/12 留作缓冲） | 避免卡在截止日 |

---

## v0.2 · 真实工程验证（12/24 – 12/30）

### 目标
证明工具能解析真实导出的嘉立创工程，不只是按规范构造的样例。

### 任务
- [x] 从立创开源广场下载 3–5 个真实开源工程（ESP32 / STM32 / 电源 / 传感器各一个），覆盖 `.eprj3` 和 `.epro` 格式（已验证 5 个公开真实开源工程：`.eprj3` / `.epro2` / `.epro`）
- [x] 逐个运行 `audit`，记录真实字段差异（ATTR 键名、原理图连线 WIRE + 网络标签、PAD_NET、多页原理图、多块 PCB）— 详见 [docs/real-project-audit-notes.md](docs/real-project-audit-notes.md)
- [x] 适配解析器并将脱敏后的真实工程（或片段）加入 `tests/fixtures/real/` 作为回归测试
- [x] 升级 CI 工作流中的 action 到支持 Node 24 的版本，消除弃用警告

### 验收标准
至少 3 个真实工程解析成功、无崩溃；人工抽查误报率不超过 20%；新增回归测试全部通过。

### 需要作者配合
安装嘉立创EDA专业版（V4.1.70 以上）；协助从立创开源广场下载或导出真实工程。

---

## v0.3 · 多家大模型实测（12/31 – 1/06，已提前完成 6 家厂商实测）

### 目标
拿到“同一任务、多家模型”的实测记录，冲刺兼容性加分并验证 Agent 真实性。

### 任务
- [x] 编写评测脚本 `scripts/eval_models.py`，在同一组工程与同一任务下运行各家模型，记录工具调用、证据对齐、幻觉情况、耗时、思考 Token 与费用
- [x] 输出多模型兼容性矩阵与实测报告 [docs/model-compat.md](docs/model-compat.md)（并存档原始日志 [docs/eval_logs/v0.3_multi_model_eval.json](docs/eval_logs/v0.3_multi_model_eval.json)）
- [x] 根据实测结果加固 Prompt、温度参数自适应与 JSON 输出解析（处理 Kimi HTTP 422 温度限制、Ling 缺尾 `}`、GLM 换行转义与 `<think>` 标签剥离）

### 验收标准
已实测跑通 **6 家不同大模型厂商**（DeepSeek、通义千问 Qwen、智谱 GLM、月之暗面 Kimi、MiniMax、蚂蚁百灵 Ling）+ 离线 Mock 基线，14/14 全部通过，0 幻觉规则，保留完整可查验日志存档。

### 需要作者配合
后续如补充 Claude / Gemini / Ollama 实测，仅需配置对应环境变量后再次运行 `scripts/eval_models.py` 即可。

---

## v0.4 · 嘉立创EDA CLI 在线修复闭环（1/07 – 1/13，已提前完成代码与实测）

### 目标
真正完成一次“审查 → 生成补丁 → 在嘉立创EDA里执行 → 回读确认 → 再次审查”的完整闭环。

### 任务
- [x] 使用 `lceda-pro doc api` 核对补丁中每个扩展 API 的真实签名、属性名与单位（7/7 实测通过，详见 [docs/cli-apply-verification.md](docs/cli-apply-verification.md)）
- [x] 增强 `fix-plan --apply`：支持 `auto` / `cli` / `source` 双引擎、官方 `format validate` 校验门控、自动落盘校验与修复前后对比（Before → After）
- [x] 增加执行前工程快照（`.jlc-guard-snapshots/` + SHA-256 校验）与 `jlc-guard rollback` 一键回滚能力

### 验收标准
在真实开源工程 `LED-Board` 上自动修好线宽（`JLC-DFM-001`）、过孔钻孔（`JLC-DFM-003`）、过孔焊环（`JLC-DFM-004`）三类问题（健康分 55 → 100，官方 `format validate` 0 error / 0 warning，回滚 SHA-256 一致）；登录客户端后的可见画布录屏留待 v0.8 统一录制。

### 需要作者配合
后续录制演示视频时在嘉立创EDA专业版客户端登录账号，即可直接用 `--engine cli --auto-open --no-headless` 录屏展示画布实时修改。

---

## v0.5 · 规则扩展 + 可配置工艺档位（1/14 – 1/20）

### 目标
提升工具的硬件工程专业深度，强化“工具生态赛道”的实用价值。

### 任务
- [x] 新增 `jlc-guard.toml` 配置文件：支持嘉立创“标准 / 高精度”工艺档位及按网络类别配置线宽规则
- [x] 新增最小间距检查（走线到焊盘、走线到走线）与基于 IPC-2221 电流反推最小线宽规则
- [x] 新增板框完整性、差分对长度匹配、晶振负载电容与芯片就近程度检查规则
- [x] 支持规则豁免机制（在配置文件或器件属性中标记已知例外）

### 验收标准
规则总数达到 18 条以上，每条规则均具备正例与反例单元测试。

---

## v0.6 · Git / PR / CI 深度集成（1/21 – 1/27）

### 目标
把“硬件界的 ESLint + 代码审查”这一差异化定位做实，拉开与纯桌面 MCP 工具的差距。

### 任务
- [x] 支持 SARIF 格式输出，审查结果可直接接入 GitHub Code Scanning 展示
- [x] 提供可复用 GitHub Action，在 PR 中自动评论语义 Diff 与新增问题清单
- [x] 提供 `pre-commit` 钩子以及“仅报新增问题”的基线模式

### 验收标准
在示例仓库中发起测试 PR，机器人自动评论出语义 Diff 与问题清单并保留截图证据；已提供可复用 Action、PR workflow、SARIF、JSON 基线与本地 hook 实现。

---

## v0.7 · 可视化 PCB 审查看板（1/28 – 2/03）

### 目标
显著提升演示观感与大众评审得分。

### 任务
- [x] 在 HTML 报告中用 SVG 绘制 PCB 焊盘、走线、过孔，点击问题项自动定位并高亮对应图元
- [x] 实现 V1 → V2 叠加对比视图（新增标绿、删除标红）
- [x] 支持将工程文件直接拖入网页查看（纯前端或本地轻量服务）

### 验收标准
在真实工程（`LED-Board`、`eprj3-example`、`esphome_weather.epro2`、`Daaga1.3V.epro`）上流畅打开，点击问题能够准确高亮定位对应图元，支持 V1→V2 叠加对比与本地拖拽式审查工作台。

---

## v0.8 · 文档、视频、打包（2/04 – 2/09，已全部完成）

### 目标
补齐全部参赛提交材料，确保工程复现体验流畅。

### 任务
- [x] 定稿 `README.md`（Mermaid 架构图、3 维度差异对比表、4 个真实开源工程与 6 厂商模型实测结果、5 条局限性坦白说明）
- [x] 定稿 `ACCEPTANCE.md` 目标验收表（AC-01 ~ AC-13 逐条附可复现命令，并新增一键自动化自检脚本 [scripts/verify_acceptance.py](scripts/verify_acceptance.py) 与全案例脚本 [scripts/run_all_cases.ps1](scripts/run_all_cases.ps1)）
- [x] 完善 PyPI 打包元数据（`pyproject.toml`、作者/URL/分类/Markdown README 声明）并通过标准 Wheel 构建、CI 四版本安装验证与 GitHub Release 资产发布
- [x] 录制演示视频并发布至 B 站（痛点 → 真实工程审查 → Agent 推理轨迹 → 在线修复闭环 → PR 机器人 → 可视化看板 → 异常处理；脚本见 [docs/demo-video-script.md](docs/demo-video-script.md)，已发布：[BV1yq21zqEzj](https://www.bilibili.com/video/BV1yq21zqEzj/) / [b23.tv/8JQWPWD](https://b23.tv/8JQWPWD)）

### 验收标准
所有文档与复现命令逐条验证通过，演示视频清晰呈现真实运行与异常处理。

### 需要作者配合
完成录屏与配音；在 B 站或比赛页面发布，简介带 `#嘉立创EDA AI生态热身赛`。

---

## v1.0 · 冻结并提交（2/10 – 2/11，2/12 留作缓冲，已提前冻结发布 `v1.0.0`）

### 目标
版本冻结、发布 Release 并按赛规完成最终提交。

### 任务
- [x] 打 `v1.0.0` Git tag 并发布 GitHub Release（含 `jlc_guard-1.0.0-py3-none-any.whl` 资产包与 B 站演示视频链接）
- [x] 对照赛规逐项终检（中文 README、目标验收表、>=3 可复现案例、B 站 1080p 演示视频、话题标签、连续提交记录、Python 3.10–3.13 四版本 CI 全绿；详见 [docs/submission-checklist.md](docs/submission-checklist.md)）
- [ ] 于 2027-02-11 前完成官方赛事平台最终填报提交（2027-02-12 留作应急缓冲）

### 验收标准
全部赛规红线项 100% 达标，CI 全绿，公开仓库状态整洁无遗留临时文件。

---

## 贯穿全程的规范

- **连续小步提交**：几乎每天保持真实、有意义的小步提交，不攒到最后一次性打包上传（符合赛规连续 commit 要求）。
- **版本归档**：每个版本收尾时打一个 Git tag（如 `v0.2.0`），并同步更新 [CHANGELOG.md](CHANGELOG.md)。

---

## 风险与预案

- **真实工程格式差异大**：将 v0.2 排在最前面留足适配时间；若个别内部结构难以离线解析，退回走 CLI 导出路线。
- **没有 API Key 或额度不足**：优先用 DeepSeek、通义千问（低成本）与 Ollama（本地免费）。
- **CLI 联调卡住**：v0.4 可缩小范围，优先跑通线宽一类修复，确保完整闭环可演示。
- **时间不够**：v0.7 可视化可降级为“静态 SVG 定位”，v0.6 优先保 SARIF 与 PR 自动评论。
