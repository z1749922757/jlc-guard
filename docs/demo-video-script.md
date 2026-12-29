# 演示视频分镜、旁白与实机录屏脚本（v0.8）

> 所属项目：**jlc-guard** — 面向嘉立创EDA专业版的离线硬件质检、语义 Diff、可视化 PCB 看板与安全修复闭环 Agent  
> 赛事话题：`#嘉立创EDA AI生态热身赛`  
> 目标时长：**3 分 45 秒 – 4 分 20 秒**（全程实机运行，节奏紧凑，覆盖痛点 → 真实工程审查 → Agent 推理轨迹 → 在线修复闭环 → PR 机器人 → 可视化看板 → 异常处理）

---

## 一、录屏前 3 分钟准备清单

1. **录屏规格建议**：1920×1080、60fps（OBS Studio），终端字号 `16–18pt`（深色主题），浏览器缩放 `100%`。
2. **终端环境初始化**（打开一个干净的 PowerShell 窗口并进入仓库根目录）：
   ```powershell
   cd C:\Users\yuuka\.gemini\antigravity\scratch\jlc-guard
   $env:PYTHONPATH = "src"
   $env:NO_PROXY = "127.0.0.1,localhost"
   New-Item -ItemType Directory -Force -Path "artifacts\demo" | Out-Null
   ```
3. **可选加分项（可见画布实时修复）**：
   - 如希望在第 3 幕展示嘉立创EDA专业版画布实时变粗走线，可提前打开并登录 **嘉立创EDA专业版 V4.1.70+** 客户端，录屏时将 `--engine auto` 改为 `--engine cli --auto-open --no-headless`。
   - 为避免污染仓库工作区，第 3 幕修复演示统一在临时副本目录执行（下方已给出完整命令，含自动注入演示缺陷）。
4. **可选加分项（实时大模型调用）**：
   - 第 2 幕默认使用 `--provider mock` 零延迟稳定演示；若已设置 `DEEPSEEK_API_KEY` 或 `DASHSCOPE_API_KEY`，可直接切换 `--provider deepseek` 或 `--provider qwen` 录制实时多步工具调用。

---

## 二、分幕脚本与可复制实机命令

### 第 0 幕：开场与工程痛点（0:00 – 0:25）

- **画面**：切至仓库 `README.md` 顶部 Mermaid 架构图与差异对比表，随后切入终端。
- **旁白参考**：
  > 大家好，这是面向 `#嘉立创EDA AI生态热身赛` 开源的 **jlc-guard**。  
  > 在硬件团队协作中，有三个长期痛点：第一，Git 提交原理图和 PCB 时，评审人根本看不出器件、网络、线宽究竟改了什么；第二，传统 DRC 必须打开桌面客户端，没法接入 GitHub CI 自动门禁；第三，让 AI 直接改板风险太高，缺少官方格式校验与一键回滚。  
  > **jlc-guard** 定位为「硬件界的 ESLint + PR 审查机器人 + 可视化 PCB 看板 + 安全修复闭环 Agent」，纯 Python 零强制依赖，离线毫秒级运行。

---

### 第 1 幕：真实开源工程离线审查 & 工艺档位切换（0:25 – 1:05）

- **画面**：终端演示 20 条规则目录，并对两个立创开源广场真实工程（`.epro2` V3 与 `.epro` V2）执行离线审查与工艺档位切换。
- **实机命令**：
  ```powershell
  # 1. 展示 20 条 ERC / BOM / DFM / SI-PI / QUALITY 规则
  python -m jlc_guard rules --format md

  # 2. 真实开源双面板 esphome_weather.epro2：嘉立创标准工艺 (standard)
  python -m jlc_guard audit tests/fixtures/real/esphome_weather.epro2 --format md

  # 3. 一键切换嘉立创高精度工艺 (high_precision)，健康分 79 -> 99
  python -m jlc_guard audit tests/fixtures/real/esphome_weather.epro2 --profile high_precision --format md

  # 4. 兼容旧版 V2 .epro 归档：657 条走线 / 411 个过孔 / 188 段异形板框
  python -m jlc_guard audit tests/fixtures/real/Daaga1.3V.epro --format md
  ```
- **旁白参考**：
  > 首先我们不启动任何 GUI，直接离线审查来自立创开源广场的真实工程。  
  > `jlc-guard` 内置 20 条覆盖 ERC、DFM、BOM、SI/PI 的确定性规则，原生兼容 `.eprj3`、`.epro2` 与旧版 V2 `.epro`。  
  > 对这块真实的气象站主板 `esphome_weather.epro2`，标准工艺下检测到 10 mil 电源线告警，健康分 79；通过 `--profile high_precision` 切换嘉立创高精度工艺后，阈值自动适配，健康分立刻提升到 99，零误报。  
  > 对含 657 条走线、411 个过孔的旧版 V2 复杂板卡，同样在 1 秒内完成全量几何与网络解析。

---

### 第 2 幕：多步 Tool-Calling AI Agent 推理轨迹 & 6 厂商兼容实测（1:05 – 1:45）

- **画面**：终端运行 `agent` 生成 HTML 报告，打开浏览器展示「Agent 多步推理轨迹」，并快速切换展示 `docs/model-compat.md` 中 6 家厂商 14/14 通过的实测矩阵。
- **实机命令**：
  ```powershell
  # 离线稳定演示（有 Key 时可替换为 --provider deepseek 或 --provider qwen）
  python -m jlc_guard agent examples/case1_esp32_iot_defects --provider mock --format html --output artifacts/demo/case1_agent.html
  Start-Process artifacts/demo/case1_agent.html
  ```
- **旁白参考**：
  > 确定性规则负责“零幻觉查准”，多步 Tool-Calling Agent 负责“串起根因与修复优先级”。  
  > 在生成的中文报告中，可以看到完整的 Agent 推理轨迹：依次调用 `audit_project`、`inspect_component`、`inspect_net` 与 `build_fix_plan`，每一条结论都严格绑定真实规则编号与位号。  
  > 我们已经用统一评测脚本 `scripts/eval_models.py` 真机跑通了 DeepSeek、通义千问、智谱 GLM、月之暗面 Kimi、MiniMax、蚂蚁百灵 6 家主流厂商，达成 14/14 全部通过、0 幻觉规则、0 编造 LCSC 料号。

---

### 第 3 幕：安全修复闭环 + 官方格式校验 + SHA-256 一键回滚（1:45 – 2:30）

- **画面**：先核验本机嘉立创EDA专业版 7 个扩展 API，然后在真实开源工程 `LED-Board` 的临时副本中注入 3 类 DFM 缺陷，演示 `dry-run` → `--apply` 自动快照+修复+官方 `format validate` 校验+重审（55 → 100）→ `rollback` 一键回滚。
- **实机命令**：
  ```powershell
  # 1. 核验本机嘉立创EDA专业版扩展 API（7/7 通过）
  python -m jlc_guard eda verify-apis

  # 2. 在临时目录准备真实工程 LED-Board 副本并注入 3 类 DFM 缺陷（线宽/过孔钻孔/焊环，健康分 100 -> 55）
  $demoDir = "artifacts\demo\led_board_apply"
  if (Test-Path $demoDir) { Remove-Item -Recurse -Force $demoDir }
  Copy-Item -Recurse "tests\fixtures\real\LED-Board" $demoDir
  @'
  from pathlib import Path
  p = Path("artifacts/demo/led_board_apply/pcb/PCB1.epcb2")
  lines = p.read_text(encoding="utf-8").splitlines()
  out = [
      l.replace('"width":12', '"width":3.5') if "2d9d228e25ce3ff3" in l
      else l.replace('"holeDiameter":12,"viaDiameter":28', '"holeDiameter":8,"viaDiameter":16') if "0aecff5bfa2a4c56" in l
      else l.replace('"holeDiameter":12,"viaDiameter":28', '"holeDiameter":12,"viaDiameter":16') if "6681f34341eebfc0" in l
      else l
      for l in lines
  ]
  p.write_bytes("\n".join(out).encode("utf-8"))
  '@ | python -

  # 3. 默认 Dry-Run：仅输出目标验收表与待执行 JS 补丁，零修改
  python -m jlc_guard fix-plan $demoDir --format md

  # 4. 执行闭环修复：自动快照 -> 修复 -> 官方 format validate 校验 -> 重审
  #    （若已登录桌面客户端，可附加 --engine cli --auto-open --no-headless 观看画布实时修改）
  python -m jlc_guard fix-plan $demoDir --apply --auto-open --format md

  # 5. 一键 SHA-256 校验回滚，瞬间还原工程原貌
  python -m jlc_guard rollback $demoDir
  ```
- **旁白参考**：
  > 接下来展示最关键的安全修复闭环。首先 `eda verify-apis` 会直接查询本机嘉立创EDA专业版文档接口，确保补丁里的 7 个 API 全部真实存在。  
  > `fix-plan` 默认处于只读 `dry-run` 模式，先给出目标验收表和回滚说明；加上 `--apply` 后，工具会先做 SHA-256 全量快照，再通过 CLI 或官方 V3 追加引擎修复线宽与过孔，随后用官方 `lceda-pro format validate` 做零报错硬门控，并自动重审确认健康分拉回满分。  
  > 哪怕执行后想反悔，一条 `jlc-guard rollback` 即可按 SHA-256 校验秒级无损回滚。

---

### 第 4 幕：Git / PR 审查机器人、SARIF 2.1.0 与增量基线（2:30 – 3:05）

- **画面**：终端演示 `pr-comment` 中文评论输出、SARIF 2.1.0 导出及 `--save-baseline` / `--baseline` 增量门禁；可短暂切到 GitHub 仓库 PR 评论或 `action.yml`。
- **实机命令**：
  ```powershell
  # 1. 生成 GitHub PR 中文 Sticky Review Comment（含语义 Diff 与健康分对比 75 -> 100）
  python -m jlc_guard pr-comment examples/case2_power_buck_v2 --baseline examples/case2_power_buck_v1 --format md

  # 2. 导出 GitHub Code Scanning 标准 SARIF 2.1.0
  python -m jlc_guard audit examples/case1_esp32_iot_defects --format sarif --output artifacts/demo/case1.sarif

  # 3. 历史基线模式：老问题记录进 baseline，仅对 PR 新增缺陷返回非零退出码
  python -m jlc_guard audit examples/case1_esp32_iot_defects --save-baseline artifacts/demo/baseline.json --format json | Out-Null
  python -m jlc_guard audit examples/case1_esp32_iot_defects --baseline artifacts/demo/baseline.json --strict --format md
  Write-Host "Baseline exit code: $LASTEXITCODE (expected 0)"
  ```
- **旁白参考**：
  > 在团队 Git 协作中，`jlc-guard` 提供可复用 GitHub Action 与免依赖本地 `pre-commit` 钩子。  
  > 每次提 PR，机器人会自动评论出语义级 Diff——精确到哪个器件增删、哪条走线和过孔加粗、健康分从 75 升到 100；同时导出 SARIF 2.1.0 接入 GitHub Code Scanning，直接定位到源文件精确行号。  
  > 面对存量老项目，通过 `--baseline` 增量基线模式做到「老债不误拦、新增问题零放过」。

---

### 第 5 幕：可视化 SVG PCB 看板、V1→V2 叠加对比与拖拽工作台（3:05 – 3:55）

- **画面**：全程浏览器高光演示——（1）点击问题行自动缩放并脉冲高亮 PCB 图元；（2）V1→V2 红绿橙叠加对比；（3）`jlc-guard serve` 拖拽 `.epro2` 秒出交互看板。
- **实机命令**：
  ```powershell
  # 1. 生成真实工程内嵌 SVG PCB 报告并在浏览器打开
  python -m jlc_guard audit tests/fixtures/real/esphome_weather.epro2 --format html --output artifacts/demo/weather_pcb.html
  Start-Process artifacts/demo/weather_pcb.html

  # 2. 生成 V1 -> V2 语义叠加对比 HTML 并在浏览器打开
  python -m jlc_guard diff examples/case2_power_buck_v1 examples/case2_power_buck_v2 --format html --output artifacts/demo/diff_v1_v2.html
  Start-Process artifacts/demo/diff_v1_v2.html

  # 3. 启动本地拖拽工作台并自动打开浏览器（把 esphome_weather.epro2 拖进页面！）
  python -m jlc_guard serve --port 8765 --open
  ```
- **页面演示操作点**：
  1. 在 `weather_pcb.html` 中演示滚轮缩放、拖拽、勾选/取消底层铜箔与丝印图层，**点击问题列表中的告警行** → 画布自动居中并脉冲高亮对应走线/丝印；再点击画布图元反向高亮问题行。
  2. 在 `diff_v1_v2.html` 中演示 **新增标绿、删除标红、修改标橙**，点击「叠加对比 / 仅看变更 / 仅 V1 / 仅 V2」四个模式按钮。
  3. 在 `http://127.0.0.1:8765` 工作台把资源管理器里的 `esphome_weather.epro2` 直接拖入上传框，切换工艺档位实时重审。
- **旁白参考**：
  > 为了让评审直观可见，`jlc-guard` 在零外部前端依赖下内置了交互式 SVG PCB 看板。  
  > 支持顶底层、焊盘、过孔、丝印和圆弧板框渲染；点击任意一条告警，画布自动居中缩放并脉冲高亮目标图元。  
  > 版本对比模式支持 V1 到 V2 叠加高亮——新增标绿、删除标红、线宽或过孔修改标橙，一眼看清改板细节。  
  > 不习惯命令行也没关系，运行 `jlc-guard serve`，把工程包直接拖进浏览器即可完成全量审查与对比。

---

### 第 6 幕：异常处理展示 & 一键验收收尾（3:55 – 4:20）

- **画面**：先故意传入损坏的 `.epro` 归档展示清晰中文错误与非零退出码，再运行 `scripts/verify_acceptance.py` 展示全部验收项 + 85 项测试 + Wheel 打包全绿通过。
- **实机命令**：
  ```powershell
  # 1. 损坏归档异常处理（显式中文诊断 + 退出码 1，拒绝静默吞错）
  python -m jlc_guard audit examples/case4_corrupt_archive.epro
  Write-Host "Corrupt archive exit code: $LASTEXITCODE (expected 1)"

  # 2. 一键验收与 Wheel 打包全量自检
  python scripts/verify_acceptance.py
  ```
- **旁白参考**：
  > 最后展示边界异常处理：面对损坏的工程压缩包，`jlc-guard` 不会静默跳过，而是给出清晰中文诊断并返回明确错误码。  
  > 运行 `verify_acceptance.py`，13 项验收目标、全部 85 项自动化测试以及标准 Wheel 打包一键 100% 通过。  
  > 项目已以 MIT 协议完整开源在 GitHub，欢迎各位硬件工程师与开发者体验和 Star，谢谢观看！

---

## 三、B 站 / 赛事投稿检查清单

- **标题参考**：`【开源】jlc-guard：嘉立创EDA专业版离线硬件质检、PR语义Diff、可视化PCB看板与安全修复Agent`
- **简介必含项**：
  - 赛事话题标签：`#嘉立创EDA AI生态热身赛`
  - 开源仓库地址：`https://github.com/z1749922757/jlc-guard`
  - 视频章节时间戳（方便评委跳转核验）：
    - `00:00` 痛点与系统架构
    - `00:25` 真实开源工程离线审查与工艺档位
    - `01:05` 多步 Tool-Calling Agent 与 6 厂商实测
    - `01:45` 安全修复闭环、官方格式校验与 SHA-256 回滚
    - `02:30` GitHub PR 机器人、SARIF 2.1.0 与增量基线
    - `03:05` SVG PCB 审查看板、V1→V2 叠加与拖拽工作台
    - `03:55` 损坏归档异常处理与一键验收全绿
- **封面建议**：深蓝极客底色 + 左侧真实 `esphome_weather.epro2` 高亮 SVG PCB 截图 + 右侧红绿 V1→V2 叠加对比 + 醒目大字「嘉立创EDA 离线质检 · PR机器人 · 安全修复Agent」。
