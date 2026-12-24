# 嘉立创EDA CLI 在线修复闭环实测报告（v0.4）

> 对应里程碑：**v0.4 · 嘉立创EDA CLI 在线修复闭环**（Issues `#8`、`#9`、`#10`）  
> 验证环境：Windows 11 · Python 3.12 · **嘉立创EDA专业版 V4.1.140**（`D:\ruan\lceda-pro\lceda-pro.exe`，`bridgeVersion: 4.1.140.8cc86230`）

---

## 1. 补丁扩展 API 签名实测核验（Issue `#8`）

通过 `jlc-guard eda verify-apis` 逐条调用本机 `lceda-pro doc api --class-name <Class> --method-name <Method>`，对全部 PCB 修复补丁与会话控制 API 进行签名核验，**7 / 7 全部通过**：

| API 类 | 方法 | 可见性 | 参数列表 | 单位 / 关键约束 | 实测状态 |
| --- | --- | --- | --- | --- | --- |
| `PCB_PrimitiveLine` | `get` | `beta` | `primitiveIds` | 返回图元实例，通过 `getState_LineWidth()` 读取线宽（`mil`） | ✅ 通过 |
| `PCB_PrimitiveLine` | `modify` | `beta` | `primitiveId`, `property` | 传入 `{ lineWidth }`（`mil`）；修改后需重新 `get()` 回读校验 | ✅ 通过 |
| `PCB_PrimitiveVia` | `get` | `beta` | `primitiveIds` | 通过 `getState_HoleDiameter()` / `getState_Diameter()` 读取（`mil`） | ✅ 通过 |
| `PCB_PrimitiveVia` | `modify` | `beta` | `primitiveId`, `property` | 传入 `{ holeDiameter, diameter }` 或 `{ diameter }`（`mil`） | ✅ 通过 |
| `PCB_Document` | `save` | `public` | `[]` | 异步将内存变更写回 `.eprj3` 磁盘目录，需轮询 `.epcb2` mtime/size | ✅ 通过 |
| `DMT_Pcb` | `getAllPcbsInfo` | `public` | `[]` | 获取工程树内 PCB 文档列表及 `uuid` | ✅ 通过 |
| `DMT_EditorControl` | `openDocument` | `public` | `documentUuid`, `splitScreenId` | 打开目标 PCB 标签页并返回 `tabId`，随后 `activateDocument` + `waitForDocumentReady` | ✅ 通过 |

同时确认了 JLCEDA Pro 4.1.140 CLI 的关键调用约定：
- `invoke` 使用 `lceda-pro invoke --session <id> --code-file - --timeout <ms>` 通过标准输入传递脚本，规避 Windows 命令行 32 KB 长度限制与引号转义问题；
- `open` 路径统一转换为正斜杠（如 `C:/.../Project.eprj3`），退出时统一执行 `session close --session <id> --destroy` 防止泄漏后台无头窗口；
- 修正 `DMT_Project.waitForReady(undefined, 8000)` 参数顺序（第一参数为可选 `projectUuid`，第二参数才是超时毫秒数）。

---

## 2. 双引擎架构与安全门控设计（Issues `#9` & `#10`）

为同时兼容“桌面客户端已登录实时画布编辑”和“未登录 / 无头 CI 环境自动化修复”，`jlc-guard fix-plan --apply` 提供三种引擎模式（默认 `--engine auto`）：

```
jlc-guard fix-plan <project> --apply [--engine auto|cli|source]
  │
  ├─ 1. 自动创建执行前快照（<project>/.jlc-guard-snapshots/<timestamp>/ + SHA-256 清单）
  ├─ 2. 记录修复前审查结果（Before Audit）
  ├─ 3. 执行补丁：
  │     ├─ [cli 引擎] lceda-pro open → ensure_pcb_ready → invoke(modify + readback) → PCB_Document.save() → 轮询落盘 → close --destroy
  │     └─ [source 引擎 / auto 未登录自动回退]
  │           按官方 V3 协议向 `.epcb2` 追加 `ticket + 1` 记录（严格 `|\n` LF 分隔）
  │           → 硬门控：调用官方 `lceda-pro format validate` 做 Schema + 结构校验
  │           → 任何校验失败自动触发 `rollback_snapshot()` 恢复原样
  └─ 4. 重跑 `jlc-guard audit` 输出 Before → After 对比表（健康分、消除项、新增项）
```

### 真实联调发现：未登录客户端行为与 `auto` 优雅回退
在本机未登录立创账号的 JLCEDA Pro 4.1.140 客户端中实测发现：`lceda-pro open --path <file.eprj3> --mode half_offline --headless` 可以成功创建会话，但工程树 `DMT_Project.getReadyState()` 保持 `notLoaded`、`DMT_Pcb.getAllPcbsInfo()` 返回 `null`。
- `auto` 模式在探测到未登录/工程树未就绪后，**立即销毁临时无头会话（零窗口残留）**，并无缝切换至 `source` 引擎；
- `source` 引擎严格按 EasyEDA Pro V3 最终一致性日志协议追加更高 `ticket` 记录，并**强制经过官方 `lceda-pro format validate` 校验门控**；
- 在桌面端登录立创账号后，可直接传入 `--engine cli --auto-open --no-headless` 在真实嘉立创EDA 窗口中实时执行画布级修改。

### 真实工程收获：官方 `format validate` 捕获的 V3 分隔符缺陷
首轮联调中，`source` 引擎写出 `.epcb2` 时使用了 `\n` 拼接并在末尾附加 `|`，导致官方 `lceda-pro format validate` 报出 `warning: 1 (RAW_NEWLINE_OR_GLUED)`。经逐字节比对原始真实 `LED-Board/pcb/PCB1.epcb2` 发现：EasyEDA Pro V3 协议使用 **`|\n`（LF）作为记录间分隔符，且文件末尾最后一条记录不带尾部 `|`**。修正写出格式后，官方校验器恢复为 **`error: 0, warning: 0`**（与原始工程完全一致）。

---

## 3. 真实工程 `LED-Board` 端到端闭环实测记录

在真实开源工程 `tests/fixtures/real/LED-Board` 的独立副本上注入三类典型嘉立创打样高危 DFM 缺陷：
1. 走线 `2d9d228e25ce3ff3`（网络 `A1`）：线宽改为 `3.50 mil`（触发 `JLC-DFM-001`）
2. 过孔 `0aecff5bfa2a4c56`（网络 `GND`）：钻孔 `8.00 mil` / 外径 `16.00 mil`（触发 `JLC-DFM-003`）
3. 过孔 `6681f34341eebfc0`：钻孔 `12.00 mil` / 外径 `16.00 mil`，单边焊环 `2.00 mil`（触发 `JLC-DFM-004`）

### 全流程实测结果

| 步骤 | 执行命令 | 退出码 | 核心输出 |
| --- | --- | --- | --- |
| 1. 修复前审查 | `jlc-guard audit <work> --format md` | `2` | 健康分 **55 / 100**（未通过），3 条 `critical`（`JLC-DFM-001`/`003`/`004`） |
| 2. 执行在线修复闭环 | `jlc-guard fix-plan <work> --apply --auto-open --format md` | `0` | 自动创建快照 `20261224T065823_946984Z`（4 文件）；打开并安全关闭会话 `55448102-...`；追加 `ticket 2197/2198/2199`；官方 `format validate` 通过；健康分 **55 → 100（+45）**，消除 **3** 项 / 新增 **0** 项 |
| 3. 严格模式复审 | `jlc-guard audit <work> --strict --format md` | `0` | 健康分 **100 / 100**（通过），严重 0 / 警告 0 / 提示 0 |
| 4. 官方格式校验 | `jlc-guard eda validate <work>/pcb/PCB1.epcb2` | `0` | `ok: true`，`records: 799`（原 796 + 追加 3），`atoms: 329`（归并一致），**`error: 0, warning: 0, info: 1`** |
| 5. 一键回滚 | `jlc-guard rollback <work>` | `0` | `restored_files: 4`，`verified_sha256: true` |
| 6. 回滚后复审 | `jlc-guard audit <work> --format md` | `2` | 完整恢复至修复前状态：健康分 **55 / 100**（3 条原始 `critical`） |

### 自动化测试覆盖
上述全流程及校验失败自动回滚、CLI 会话 Mock 闭环、快照目录解析隔离、MCP 新工具均已固化到 `tests/test_jlc_guard.py`（共 22 项测试全部通过）。
