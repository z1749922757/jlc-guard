# 参赛提交终检清单（`#嘉立创EDA AI生态热身赛`）

> 项目：**jlc-guard** ｜ 开源协议：[MIT License](../LICENSE) ｜ 目标提交窗口：**2027-02-11**（2027-02-12 留作应急缓冲）

本清单用于 `v1.0.0` 冻结前的逐项赛规终检，所有已核验项均绑定仓库可复现证据，未完成项明确标出待作者执行动作。

## 一、核心赛规与评审加分项核验矩阵

| 检查项 | 赛规 / 评审关注点 | 当前状态 | 仓库证据 / 一键复现命令 |
| --- | --- | --- | --- |
| **中文 README 完整度** | 架构图、差异化定位、真实工程与多模型实测、安装使用、局限说明 | ✅ 已完成 | [README.md](../README.md)（含 Mermaid 架构图、3 维度对比表、5 条局限说明） |
| **目标验收表** | 每项核心功能对应可执行、可复现的验收命令与测试依据 | ✅ 已完成 | [ACCEPTANCE.md](../ACCEPTANCE.md)（`AC-01` ~ `AC-13`）+ `python scripts/verify_acceptance.py` |
| **>= 3 个可复现案例** | 覆盖正常/缺陷/版本对比/旧版格式/损坏异常处理与真实开源工程 | ✅ 已完成 | `examples/case1~case5` + `tests/fixtures/real/` 4 个立创真实工程 + [scripts/run_all_cases.ps1](../scripts/run_all_cases.ps1)（Cases 0–8） |
| **真实工程格式兼容** | 离线解析 `.eprj3`、`.epro2` 与旧版 V2 `.epro` 且零崩溃 | ✅ 已完成 | [docs/real-project-audit-notes.md](real-project-audit-notes.md)、`tests/test_jlc_guard.py`、`tests/test_v05_rules.py` |
| **多厂商大模型兼容性** | 同一硬件任务实测多家模型、0 幻觉规则、原始日志可查验 | ✅ 已完成 | [docs/model-compat.md](model-compat.md)、[docs/eval_logs/v0.3_multi_model_eval.json](eval_logs/v0.3_multi_model_eval.json)（6 家厂商 + Mock，14/14 全通） |
| **嘉立创EDA CLI 修复闭环** | 扩展 API 核验、自动快照、官方 `format validate` 门控与一键回滚 | ✅ 已完成 | [docs/cli-apply-verification.md](cli-apply-verification.md)（`LED-Board` 55 → 100 → SHA-256 回滚恢复） |
| **Git / PR / CI 差异化能力** | SARIF 2.1.0、基线过滤、可复用 GitHub Action 与自动 PR 评论 | ✅ 已完成 | [action.yml](../action.yml)、[.github/workflows/jlc-guard-pr-review.yml](../.github/workflows/jlc-guard-pr-review.yml)、[.pre-commit-hooks.yaml](../.pre-commit-hooks.yaml) |
| **可视化 PCB 看板** | SVG 图元渲染、点击定位、V1→V2 叠加对比与拖拽工作台 | ✅ 已完成 | [src/jlc_guard/pcb_svg.py](../src/jlc_guard/pcb_svg.py)、[src/jlc_guard/report_html.py](../src/jlc_guard/report_html.py)、[src/jlc_guard/web_viewer.py](../src/jlc_guard/web_viewer.py) |
| **多版本 Python CI 与打包** | Python 3.10–3.13 全矩阵绿灯 + 标准 Wheel 打包与 `jlc-guard` 入口可用 | ✅ 已完成 | [.github/workflows/jlc-guard-ci.yml](../.github/workflows/jlc-guard-ci.yml)、[pyproject.toml](../pyproject.toml) |
| **连续小步提交与版本归档** | 按里程碑分批小步提交并打版本 Tag，无临时文件污染仓库 | ✅ 已完成 | `v0.1.0` → `v0.2.0` → `v0.4.0` → `v0.4.1` → `v0.5.0` → `v0.6.0` → `v0.7.0` → `v0.8.0` → `v1.0.0` → `v1.0.1`，详见 [CHANGELOG.md](../CHANGELOG.md) |
| **演示视频录屏与投稿** | 清晰演示真实运行与异常处理，简介带 `#嘉立创EDA AI生态热身赛` | ✅ 已完成 | 已发布至 B 站：[BV1yq21zqEzj](https://www.bilibili.com/video/BV1yq21zqEzj/)（短链：[b23.tv/8JQWPWD](https://b23.tv/8JQWPWD)），完整脚本见 [docs/demo-video-script.md](demo-video-script.md) |
| **版本冻结与官方平台提交** | 打 `v1.0.0` Tag + GitHub Release 并完成官方赛事平台填报提交 | 🟡 已冻结，待填报 | `v1.0.0` Tag 与 GitHub Release（含 `.whl`）已冻结发布，仅待作者在官方平台完成最终提交（Issue `#27`，截止日 2027-02-12） |

## 二、最终冻结前一键自检命令

```powershell
# 1. 全量验收、文档相对链接、90 项测试与标准 Wheel 打包自检
python scripts/verify_acceptance.py

# 2. 全量 9 组展示案例复现（产出写入 artifacts/）
powershell -ExecutionPolicy Bypass -File scripts/run_all_cases.ps1

# 3. 确认工作区干净、无临时文件或敏感密钥残留
git status -sb
git diff --check
```
