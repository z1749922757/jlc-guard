"""Drag-and-drop PCB Audit & V1->V2 Overlay Diff Web Workbench + local HTTP server (v0.7)."""

from __future__ import annotations

import base64
import html
import json
import tempfile
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from typing import Any

from . import __version__
from .baseline import apply_baseline
from .config import PROFILES, ConfigError
from .diff_engine import diff_projects
from .fix_planner import generate_fix_plan
from .parser import ProjectParseError, load_project
from .pcb_svg import build_overlay_scene, build_pcb_scene
from .report_html import PCB_VIEWER_CSS, PCB_VIEWER_JS
from .rule_catalog import RULE_CATALOG
from .rules import run_audit

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MiB


class UploadError(ValueError):
    """Raised when uploaded project files are malformed, empty, or unsafe."""


def _safe_relpath(raw: str) -> PurePosixPath:
    cleaned = str(raw or "").replace("\\", "/").strip()
    if not cleaned or "\x00" in cleaned:
        raise UploadError("上传文件路径不能为空或包含非法字符。")
    while cleaned.startswith("/"):
        cleaned = cleaned[1:]
    parts = [p for p in cleaned.split("/") if p not in {"", "."}]
    if not parts or any(p == ".." or ":" in p for p in parts):
        raise UploadError(f"拒绝不安全的上传路径: {raw}")
    return PurePosixPath(*parts)


def _materialize_uploaded_project(files: list[dict[str, Any]], staging_dir: Path) -> Path:
    """Write base64-encoded uploaded files into staging_dir and return a loadable project path."""
    if not isinstance(files, list) or not files:
        raise UploadError("请至少上传一个嘉立创工程文件（.epro / .epro2 / .eprj3 目录 / .epcb2）。")

    written: list[Path] = []
    total_bytes = 0
    for item in files:
        if not isinstance(item, dict):
            raise UploadError("文件项格式无效。")
        rel = _safe_relpath(str(item.get("path") or item.get("name") or ""))
        b64 = item.get("content_b64")
        if not isinstance(b64, str):
            raise UploadError(f"文件 {rel} 缺少 content_b64 内容。")
        try:
            raw_bytes = base64.b64decode(b64, validate=True)
        except Exception as exc:
            raise UploadError(f"文件 {rel} Base64 解码失败: {exc}") from exc
        total_bytes += len(raw_bytes)
        if total_bytes > MAX_UPLOAD_BYTES:
            raise UploadError(f"上传工程总大小超过限制（最大 {MAX_UPLOAD_BYTES // (1024 * 1024)} MB）。")

        dest = (staging_dir / Path(*rel.parts)).resolve()
        try:
            dest.relative_to(staging_dir.resolve())
        except ValueError as exc:
            raise UploadError(f"检测到越界路径: {rel}") from exc
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw_bytes)
        written.append(dest)

    # Single archive upload (.epro / .epro2 / .zip)
    if len(written) == 1 and written[0].suffix.lower() in {".epro", ".epro2", ".zip"}:
        return written[0]

    # Locate enclosing .eprj3 index if present
    eprj_files = sorted(staging_dir.rglob("*.eprj3"))
    if eprj_files:
        return eprj_files[0].parent

    # Single or multiple loose .epcb2 / .esch2 / .epcb / .esch files -> synthesize minimal .eprj3 root
    design_files = [p for p in written if p.suffix.lower() in {".epcb2", ".esch2", ".epru", ".epcb", ".esch"}]
    if design_files:
        proj_root = staging_dir
        # If all files share a single top-level folder, use it
        top_dirs = {p.relative_to(staging_dir).parts[0] for p in written if len(p.relative_to(staging_dir).parts) > 1}
        if len(top_dirs) == 1 and not any(len(p.relative_to(staging_dir).parts) == 1 for p in written):
            proj_root = staging_dir / next(iter(top_dirs))
        index_name = f"{proj_root.name or 'uploaded_board'}.eprj3"
        (proj_root / index_name).write_text("{}", encoding="utf-8")
        return proj_root

    raise UploadError("未在上传文件中找到有效的嘉立创工程（支持 .epro / .epro2 / .eprj3 / .epcb2 / .esch2）。")


def handle_api_audit(payload: dict[str, Any]) -> dict[str, Any]:
    """Execute full 20-rule audit + SVG scene generation on uploaded project files."""
    files = payload.get("files") or []
    profile = payload.get("profile") or "standard"
    strict = bool(payload.get("strict", False))
    if profile not in PROFILES:
        raise ConfigError(f"未知工艺档位: {profile}")

    with tempfile.TemporaryDirectory(prefix="jlc-guard-web-") as tmp:
        proj_path = _materialize_uploaded_project(files, Path(tmp))
        project = load_project(proj_path)
        audit = run_audit(project, strict=strict, profile=profile)
        scene = build_pcb_scene(project, audit)
        fix_plan = generate_fix_plan(audit)
        return {
            "ok": True,
            "audit": audit.to_dict(),
            "scene": scene,
            "fix_plan": fix_plan,
        }


def handle_api_diff(payload: dict[str, Any]) -> dict[str, Any]:
    """Execute V1 -> V2 semantic diff + overlay SVG scene + incremental audit."""
    old_files = payload.get("old_files") or []
    new_files = payload.get("new_files") or []
    profile = payload.get("profile") or "standard"
    strict = bool(payload.get("strict", False))
    if profile not in PROFILES:
        raise ConfigError(f"未知工艺档位: {profile}")

    with tempfile.TemporaryDirectory(prefix="jlc-guard-diff-") as tmp:
        tmp_root = Path(tmp)
        old_dir = tmp_root / "v1"
        new_dir = tmp_root / "v2"
        old_dir.mkdir()
        new_dir.mkdir()
        old_path = _materialize_uploaded_project(old_files, old_dir)
        new_path = _materialize_uploaded_project(new_files, new_dir)

        old_proj = load_project(old_path)
        new_proj = load_project(new_path)
        diff = diff_projects(old_proj, new_proj)
        old_audit = run_audit(old_proj, strict=strict, profile=profile)
        new_raw_audit = run_audit(new_proj, strict=strict, profile=profile)
        new_inc_audit = apply_baseline(new_raw_audit, old_audit.findings, baseline_path=old_proj.name)

        return {
            "ok": True,
            "diff": diff,
            "old_score": old_audit.score,
            "new_score": new_raw_audit.score,
            "audit": new_inc_audit.to_dict(),
            "audit_scene": build_pcb_scene(new_proj, new_inc_audit),
            "overlay_scene": build_overlay_scene(old_proj, new_proj, diff=diff),
        }


def render_workbench_html(*, server_mode: bool = True) -> str:
    """Render the interactive Drag-and-Drop PCB Audit & V1->V2 Diff Web Workbench HTML."""
    mode_badge = "本地轻量服务模式（支持 .epro / .epro2 / .eprj3 文件夹 20 条全量规则审查 + V1→V2 叠加对比）" if server_mode else "纯前端离线预览模式（支持直接拖入 .epcb2 / .epcb 文件渲染 PCB）"
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>jlc-guard 可视化 PCB 审查工作台 · v{html.escape(__version__)}</title>
  <style>
    :root {{
      --bg: #0b1220; --panel: #121b2e; --panel-2: #17233b; --text: #e6edf7; --muted: #93a4bf;
      --border: #24334f; --critical: #ef4444; --warning: #f59e0b; --info: #38bdf8; --pass: #10b981;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
      background: radial-gradient(circle at top right, #1a2947, var(--bg) 55%);
      color: var(--text); padding: 24px; line-height: 1.55;
    }}
    .container {{ max-width: 1280px; margin: 0 auto; }}
    header {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 14px; margin-bottom: 18px; }}
    h1 {{ margin: 0; font-size: 24px; }}
    .meta {{ color: var(--muted); font-size: 13px; margin-top: 4px; }}
    .card {{ background: var(--panel); border: 1px solid var(--border); border-radius: 14px; padding: 18px 20px; margin-bottom: 18px; overflow-x: auto; }}
    .health-pill {{
      display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px; border-radius: 999px;
      font-size: 12px; font-weight: 600; border: 1px solid rgba(16,185,129,.4);
      background: rgba(16,185,129,.16); color: #34d399; white-space: nowrap;
    }}
    .health-pill.offline {{ border-color: rgba(56,189,248,.4); background: rgba(56,189,248,.14); color: #7dd3fc; }}
    .health-pill.err {{ border-color: rgba(239,68,68,.4); background: rgba(239,68,68,.16); color: #f87171; }}
    .card h2 {{ margin: 0 0 12px 0; font-size: 17px; }}
    .drop-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 14px; }}
    .dropzone {{
      border: 2px dashed #33507f; border-radius: 12px; padding: 22px 16px; text-align: center;
      background: rgba(23, 35, 59, 0.55); cursor: pointer; transition: all .15s ease;
    }}
    .dropzone:hover, .dropzone.drag-over {{ border-color: #38bdf8; background: rgba(37, 99, 235, 0.14); }}
    .dropzone strong {{ display: block; font-size: 15px; margin-bottom: 6px; color: #dbeafe; }}
    .dropzone span {{ font-size: 12px; color: var(--muted); }}
    .dropzone .picked {{ margin-top: 8px; font-size: 12px; color: #4ade80; font-family: Consolas, monospace; }}
    .controls-row {{ display: flex; gap: 12px; align-items: center; flex-wrap: wrap; margin-top: 14px; }}
    select, .primary-btn {{
      border-radius: 8px; font-size: 13px; padding: 7px 14px; border: 1px solid var(--border);
      background: var(--panel-2); color: var(--text); cursor: pointer;
    }}
    .primary-btn {{ background: #2563eb; border-color: #3b82f6; font-weight: 600; }}
    .primary-btn:hover {{ background: #1d4ed8; }}
    .primary-btn:disabled {{ opacity: 0.5; cursor: not-allowed; }}
    .status-msg {{ font-size: 13px; color: #93c5fd; }}
    .status-msg.err {{ color: #f87171; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(165px, 1fr)); gap: 12px; margin-bottom: 18px; }}
    .kpi {{ background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }}
    .kpi .label {{ color: var(--muted); font-size: 12px; }}
    .kpi .value {{ font-size: 26px; font-weight: 700; margin-top: 4px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }}
    th {{ color: var(--muted); font-size: 12px; white-space: nowrap; }}
    .sub {{ color: var(--muted); margin-top: 4px; font-size: 12px; }}
    code {{ background: rgba(255,255,255,.06); padding: 2px 6px; border-radius: 5px; font-family: Consolas, monospace; font-size: 12px; }}
    .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; white-space: nowrap; }}
    .badge-critical {{ background: rgba(239,68,68,.2); color: #f87171; }}
    .badge-warning {{ background: rgba(245,158,11,.2); color: #fbbf24; }}
    .badge-info {{ background: rgba(56,189,248,.2); color: #7dd3fc; }}
    .empty {{ text-align: center; color: #34d399; padding: 22px; }}
    footer {{ color: var(--muted); font-size: 12px; text-align: center; margin-top: 20px; }}
    {PCB_VIEWER_CSS}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>jlc-guard 可视化 PCB 审查工作台</h1>
        <div class="meta">v{html.escape(__version__)} · {html.escape(mode_badge)}</div>
      </div>
      <div class="health-pill{' offline' if not server_mode else ''}" id="health-badge">
        {'● 正在检测本地服务...' if server_mode else '● 离线纯前端预览模式'}
      </div>
    </header>

    <section class="card">
      <h2>拖入嘉立创工程文件即刻审查 / 叠加对比</h2>
      <div class="drop-grid">
        <div class="dropzone" id="dz-main">
          <strong>📂 拖入目标工程（支持单板审查 / V2）</strong>
          <span>支持拖入 .epro / .epro2 归档包、整个 .eprj3 文件夹，或单个 .epcb2 / .epcb 文件</span>
          <div class="picked" id="picked-main">尚未选择文件</div>
          <input type="file" id="input-main" multiple accept=".epro,.epro2,.zip,.eprj3,.epcb2,.esch2,.epru,.epcb,.esch" style="display:none" />
        </div>
        <div class="dropzone" id="dz-base">
          <strong>🆚 （可选）拖入基线工程 V1 开启叠加对比</strong>
          <span>拖入旧版本后自动计算语义 Diff，并在 SVG 看板中以 新增标绿 / 删除标红 叠加高亮</span>
          <div class="picked" id="picked-base">可选：未选择基线</div>
          <input type="file" id="input-base" multiple accept=".epro,.epro2,.zip,.eprj3,.epcb2,.esch2,.epru,.epcb,.esch" style="display:none" />
        </div>
      </div>
      <div class="controls-row">
        <label>工艺档位：
          <select id="sel-profile">
            <option value="standard">嘉立创标准工艺 (standard)</option>
            <option value="high_precision">嘉立创高精度工艺 (high_precision)</option>
          </select>
        </label>
        <label class="layer-chip"><input type="checkbox" id="chk-strict" /> 严格模式（警告视为不通过）</label>
        <button class="primary-btn" id="btn-run" disabled>开始审查 / 渲染 PCB</button>
        <button class="pcb-btn" id="btn-clear">清空</button>
        <span class="status-msg" id="status-msg">请先拖入或点击选择工程文件。</span>
      </div>
    </section>

    <div class="grid" id="kpi-grid" style="display:none"></div>

    <section class="card pcb-card" id="pcb-viewer-root" style="display:none">
      <div class="pcb-header">
        <h2 class="pcb-scene-title">PCB 交互审查看板</h2>
        <div class="pcb-tabs" id="scene-tabs" style="display:none">
          <button class="pcb-btn active" data-scene-tab="audit">当前 PCB 审查看板</button>
          <button class="pcb-btn" data-scene-tab="overlay">V1 → V2 叠加对比</button>
        </div>
        <div class="pcb-tabs overlay-modes" style="display:none">
          <button class="pcb-btn active" data-ov-mode="all">叠加对比</button>
          <button class="pcb-btn" data-ov-mode="changes">仅看变更</button>
          <button class="pcb-btn" data-ov-mode="v1">仅 V1</button>
          <button class="pcb-btn" data-ov-mode="v2">仅 V2</button>
        </div>
        <div class="pcb-tabs">
          <button class="pcb-btn" data-action="zoom-in">放大 +</button>
          <button class="pcb-btn" data-action="zoom-out">缩小 -</button>
          <button class="pcb-btn" data-action="reset">重置视图</button>
        </div>
      </div>
      <div class="pcb-controls">
        <div class="layer-toggles">
          <label class="layer-chip"><input type="checkbox" data-layer="top" checked /><span class="swatch" style="background:#ef4444"></span>顶层铜</label>
          <label class="layer-chip"><input type="checkbox" data-layer="bottom" checked /><span class="swatch" style="background:#3b82f6"></span>底层铜</label>
          <label class="layer-chip"><input type="checkbox" data-layer="inner" checked /><span class="swatch" style="background:#a855f7"></span>内层</label>
          <label class="layer-chip"><input type="checkbox" data-layer="multi" checked /><span class="swatch" style="background:#eab308"></span>通孔焊盘</label>
          <label class="layer-chip"><input type="checkbox" data-layer="vias" checked /><span class="swatch" style="background:#cbd5e1"></span>过孔</label>
          <label class="layer-chip"><input type="checkbox" data-layer="outline" checked /><span class="swatch" style="background:#facc15"></span>板框</label>
          <label class="layer-chip"><input type="checkbox" data-layer="silk" checked /><span class="swatch" style="background:#e2e8f0"></span>丝印</label>
          <label class="layer-chip"><input type="checkbox" data-layer="comps" checked /><span class="swatch" style="background:#38bdf8"></span>器件位号</label>
        </div>
      </div>
      <div class="pcb-stage-wrap">
        <svg class="pcb-svg" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="PCB SVG 视图"></svg>
        <div class="pcb-hud">
          <div class="pcb-inspector"><div class="ins-title">等待加载工程...</div><div class="ins-meta"></div></div>
          <div class="pcb-legend">
            <span class="swatch" style="background:#ef4444"></span>顶层
            <span class="swatch" style="background:#3b82f6"></span>底层
            <span class="swatch" style="background:#eab308"></span>通孔焊盘
            <span class="swatch" style="background:#cbd5e1"></span>过孔
            <span class="swatch" style="background:#facc15"></span>板框
          </div>
        </div>
      </div>
    </section>

    <section class="card" id="findings-card" style="display:none">
      <h2>问题清单（点击任意问题行自动高亮定位 PCB 图元）</h2>
      <table>
        <thead><tr><th>级别</th><th>规则</th><th>类别</th><th>问题描述</th><th>目标</th><th>建议</th></tr></thead>
        <tbody id="findings-body"></tbody>
      </table>
    </section>

    <footer>由 <strong>jlc-guard</strong> 可视化 PCB 工作台驱动 · #嘉立创EDA AI生态热身赛</footer>
  </div>

  <script>
    {PCB_VIEWER_JS}
    const SERVER_MODE = {"true" if server_mode else "false"};
    let mainFiles = [];
    let baseFiles = [];
    let viewer = null;
    let inFlight = false;

    if (SERVER_MODE) {{
      fetch('/api/health').then((r) => r.json()).then((d) => {{
        const b = document.getElementById('health-badge');
        if (b && d && d.ok) b.textContent = `● 本地服务在线 v${{d.version || '{html.escape(__version__)}'}}`;
      }}).catch(() => {{
        const b = document.getElementById('health-badge');
        if (b) {{ b.textContent = '● 本地服务未连接'; b.className = 'health-pill err'; }}
      }});
    }}

    function setStatus(text, isErr) {{
      const el = document.getElementById('status-msg');
      el.textContent = text;
      el.className = isErr ? 'status-msg err' : 'status-msg';
    }}

    async function readEntryFiles(entry, prefix) {{
      if (entry.isFile) {{
        return new Promise((resolve) => entry.file((file) => resolve([{{ file, path: prefix ? prefix + '/' + file.name : file.name }}])));
      }}
      if (entry.isDirectory) {{
        const reader = entry.createReader();
        const out = [];
        const readBatch = () => new Promise((resolve) => reader.readEntries(resolve));
        while (true) {{
          const batch = await readBatch();
          if (!batch.length) break;
          for (const child of batch) {{
            const nested = await readEntryFiles(child, prefix ? prefix + '/' + entry.name : entry.name);
            out.push(...nested);
          }}
        }}
        return out;
      }}
      return [];
    }}

    async function extractDropItems(dataTransfer) {{
      const items = dataTransfer.items ? Array.from(dataTransfer.items) : [];
      const entries = items.map((i) => (i.webkitGetAsEntry ? i.webkitGetAsEntry() : null)).filter(Boolean);
      if (entries.length) {{
        const out = [];
        for (const e of entries) out.push(...(await readEntryFiles(e, '')));
        return out;
      }}
      return Array.from(dataTransfer.files || []).map((f) => ({{ file: f, path: f.webkitRelativePath || f.name }}));
    }}

    function arrayBufferToBase64(buf) {{
      const bytes = new Uint8Array(buf);
      let binary = '';
      const chunk = 0x8000;
      for (let i = 0; i < bytes.length; i += chunk) {{
        binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
      }}
      return btoa(binary);
    }}

    async function serializeFiles(wrapped) {{
      const out = [];
      for (const item of wrapped) {{
        const buf = await item.file.arrayBuffer();
        out.push({{ path: item.path, content_b64: arrayBufferToBase64(buf) }});
      }}
      return out;
    }}

    function bindDropzone(dzId, inputId, pickedId, setter) {{
      const dz = document.getElementById(dzId);
      const inp = document.getElementById(inputId);
      const picked = document.getElementById(pickedId);
      dz.addEventListener('click', () => inp.click());
      inp.addEventListener('change', () => {{
        const wrapped = Array.from(inp.files || []).map((f) => ({{ file: f, path: f.webkitRelativePath || f.name }}));
        setter(wrapped);
        picked.textContent = wrapped.length ? `已选 ${{wrapped.length}} 个文件（${{wrapped[0].path}}）` : '尚未选择文件';
        document.getElementById('btn-run').disabled = !mainFiles.length;
      }});
      ['dragenter', 'dragover'].forEach((ev) => dz.addEventListener(ev, (e) => {{ e.preventDefault(); dz.classList.add('drag-over'); }}));
      ['dragleave', 'drop'].forEach((ev) => dz.addEventListener(ev, (e) => {{ e.preventDefault(); dz.classList.remove('drag-over'); }}));
      dz.addEventListener('drop', async (e) => {{
        const wrapped = await extractDropItems(e.dataTransfer);
        if (!wrapped.length) return;
        setter(wrapped);
        picked.textContent = `已拖入 ${{wrapped.length}} 个文件（${{wrapped[0].path}}）`;
        document.getElementById('btn-run').disabled = !mainFiles.length;
        runWorkbench();
      }});
    }}

    bindDropzone('dz-main', 'input-main', 'picked-main', (f) => {{ mainFiles = f; }});
    bindDropzone('dz-base', 'input-base', 'picked-base', (f) => {{ baseFiles = f; }});

    document.getElementById('btn-clear').addEventListener('click', () => {{
      mainFiles = []; baseFiles = [];
      document.getElementById('picked-main').textContent = '尚未选择文件';
      document.getElementById('picked-base').textContent = '可选：未选择基线';
      document.getElementById('btn-run').disabled = true;
      document.getElementById('kpi-grid').style.display = 'none';
      document.getElementById('pcb-viewer-root').style.display = 'none';
      document.getElementById('findings-card').style.display = 'none';
      setStatus('已清空，请拖入工程文件。');
    }});

    document.getElementById('btn-run').addEventListener('click', runWorkbench);

    function renderResults(audit, scenes, extraKpis) {{
      const kpiGrid = document.getElementById('kpi-grid');
      kpiGrid.style.display = 'grid';
      const scoreColor = audit.score >= 85 ? '#10b981' : (audit.score >= 60 ? '#f59e0b' : '#ef4444');
      const cards = [
        {{ label: '工程健康分', value: extraKpis && extraKpis.scoreLabel ? extraKpis.scoreLabel : audit.score, color: scoreColor }},
        {{ label: '严重 (Critical)', value: audit.summary.critical, color: '#ef4444' }},
        {{ label: '警告 (Warning)', value: audit.summary.warning, color: '#f59e0b' }},
        {{ label: '提示 (Info)', value: audit.summary.info, color: '#38bdf8' }},
        {{ label: '规则总数', value: (audit.metrics && audit.metrics.rule_count) || 20, color: '#e6edf7' }},
      ];
      kpiGrid.innerHTML = cards.map((c) => `<div class="kpi"><div class="label">${{c.label}}</div><div class="value" style="color:${{c.color}}">${{c.value}}</div></div>`).join('');

      const rootEl = document.getElementById('pcb-viewer-root');
      rootEl.style.display = 'block';
      const tabsEl = document.getElementById('scene-tabs');
      tabsEl.style.display = (scenes.audit && scenes.overlay) ? 'flex' : 'none';
      if (viewer) {{
        viewer.loadScenes(scenes);
      }} else {{
        viewer = new window.JlcPcbViewer(rootEl, scenes);
      }}
      if (scenes.overlay) viewer.setScene('overlay');

      const fc = document.getElementById('findings-card');
      const tbody = document.getElementById('findings-body');
      fc.style.display = 'block';
      tbody.innerHTML = '';
      const locators = (scenes.audit && scenes.audit.locators) || [];
      if (!audit.findings.length) {{
        tbody.innerHTML = '<tr><td colspan="6" class="empty">没有待处理的 ERC / DFM / BOM / SI-PI 问题！</td></tr>';
        return;
      }}
      const sevMap = {{ critical: '严重', warning: '警告', info: '提示' }};
      audit.findings.forEach((f, idx) => {{
        const tr = document.createElement('tr');
        tr.className = 'finding-row';
        tr.dataset.findingIndex = String(idx);
        const canLocate = locators[idx] && locators[idx].locatable;
        tr.innerHTML = `<td><span class="badge badge-${{f.severity}}">${{sevMap[f.severity] || f.severity}}</span></td><td><code></code></td><td></td><td><strong></strong>${{canLocate ? '<span class="locate-pill">🎯 定位</span>' : ''}}<div class="sub"></div></td><td><code></code></td><td></td>`;
        tr.children[1].querySelector('code').textContent = f.rule_id;
        tr.children[2].textContent = f.category;
        tr.children[3].querySelector('strong').textContent = f.title;
        tr.children[3].querySelector('.sub').textContent = f.message;
        tr.children[4].querySelector('code').textContent = f.target;
        tr.children[5].textContent = f.suggestion;
        tr.addEventListener('click', () => viewer && viewer.focusFinding(idx, tr));
        tbody.appendChild(tr);
      }});
    }}

    async function runWorkbench() {{
      if (!mainFiles.length || inFlight) return;
      inFlight = true;
      const btnRun = document.getElementById('btn-run');
      if (btnRun) btnRun.disabled = true;
      const profile = document.getElementById('sel-profile').value;
      const strict = document.getElementById('chk-strict').checked;
      setStatus('正在解析并审查工程...');
      try {{
        if (!SERVER_MODE) {{
          const pcb = mainFiles.find((x) => /\\.(epcb2|epcb|epru)$/i.test(x.path)) || mainFiles[0];
          if (/\\.(epro|epro2|zip)$/i.test(pcb.path)) {{
            setStatus('离线静态模式请拖入解包后的 .epcb2 / .epcb 文件，或运行 jlc-guard serve 支持 .epro/.epro2 全量审查。', true);
            return;
          }}
          const scene = window.parseClientPcbText(await pcb.file.text(), pcb.path);
          renderResults({{ score: 100, summary: {{ critical: 0, warning: 0, info: 0 }}, findings: [], metrics: {{ rule_count: 20 }} }}, {{ audit: scene }});
          setStatus(`离线预览完成：${{pcb.path}}`);
          return;
        }}
        if (baseFiles.length) {{
          const resp = await fetch('/api/diff', {{
            method: 'POST', headers: {{ 'Content-Type': 'application/json' }},
            body: JSON.stringify({{ old_files: await serializeFiles(baseFiles), new_files: await serializeFiles(mainFiles), profile, strict }}),
          }});
          const data = await resp.json();
          if (!resp.ok || !data.ok) throw new Error(data.error || '叠加对比失败');
          renderResults(data.audit, {{ audit: data.audit_scene, overlay: data.overlay_scene }}, {{ scoreLabel: `${{data.old_score}} → ${{data.new_score}}` }});
          setStatus(`V1 → V2 叠加对比完成（新增图元 +${{data.overlay_scene.diff_stats.added}} / 删除 -${{data.overlay_scene.diff_stats.removed}} / 修改 ~${{data.overlay_scene.diff_stats.modified}}）`);
        }} else {{
          const resp = await fetch('/api/audit', {{
            method: 'POST', headers: {{ 'Content-Type': 'application/json' }},
            body: JSON.stringify({{ files: await serializeFiles(mainFiles), profile, strict }}),
          }});
          const data = await resp.json();
          if (!resp.ok || !data.ok) throw new Error(data.error || '审查失败');
          renderResults(data.audit, {{ audit: data.scene }});
          setStatus(`审查完成：${{data.audit.project_name}} · 健康分 ${{data.audit.score}}/100 · 问题 ${{data.audit.findings.length}} 条`);
        }}
      }} catch (err) {{
        setStatus('错误：' + err.message, true);
      }} finally {{
        inFlight = false;
        if (btnRun) btnRun.disabled = !mainFiles.length;
      }}
    }}
  </script>
</body>
</html>
"""


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _parse_host_header(raw_host: str) -> str:
    """Extract normalized lowercase hostname from an HTTP Host header."""
    text = (raw_host or "").strip().lower()
    if not text:
        return ""
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            return ""
        return text[1:end]
    return text.split(":", 1)[0]


def _make_handler(bind_host: str = "127.0.0.1") -> type[BaseHTTPRequestHandler]:
    norm_bind = bind_host.strip().lower().strip("[]")
    wildcard_bind = norm_bind in {"", "0.0.0.0", "::"}
    allowed_hosts = set(_LOOPBACK_HOSTS)
    if norm_bind and not wildcard_bind:
        allowed_hosts.add(norm_bind)

    class WorkbenchHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _check_host_and_origin(self, *, require_origin_match: bool = False) -> bool:
            req_host = _parse_host_header(self.headers.get("Host") or "")
            if not wildcard_bind and req_host and req_host not in allowed_hosts:
                self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": f"Forbidden Host header: {req_host}"})
                return False
            origin = (self.headers.get("Origin") or "").strip()
            if require_origin_match and origin:
                parsed = urllib.parse.urlparse(origin)
                origin_host = (parsed.hostname or "").lower()
                if not origin_host:
                    self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Forbidden Origin header"})
                    return False
                if wildcard_bind:
                    if req_host and origin_host != req_host:
                        self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": f"Cross-origin request blocked: {origin_host}"})
                        return False
                elif origin_host not in allowed_hosts:
                    self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": f"Cross-origin request blocked: {origin_host}"})
                    return False
            return True

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, body: str) -> None:
            raw = body.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if not self._check_host_and_origin(require_origin_match=False):
                return
            if self.path in {"/", "/index.html"}:
                self._send_html(render_workbench_html(server_mode=True))
                return
            if self.path == "/api/health":
                self._send_json(HTTPStatus.OK, {"ok": True, "version": __version__, "rules": len(RULE_CATALOG)})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_host_and_origin(require_origin_match=True):
                return
            if self.path not in {"/api/audit", "/api/diff"}:
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid Content-Length"})
                return
            if length <= 0 or length > int(MAX_UPLOAD_BYTES * 1.4):
                self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"ok": False, "error": "Payload size out of bounds"})
                return
            try:
                body = self.rfile.read(length)
                payload = json.loads(body.decode("utf-8"))
                if not isinstance(payload, dict):
                    raise UploadError("请求体必须为 JSON 对象。")
                result = handle_api_audit(payload) if self.path == "/api/audit" else handle_api_diff(payload)
                self._send_json(HTTPStatus.OK, result)
            except (UploadError, ProjectParseError, ConfigError, ValueError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            except OSError as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"内部 I/O 错误: {exc}"})

    return WorkbenchHandler


def create_workbench_server(host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    """Create a local ThreadingHTTPServer hosting the drag-and-drop PCB audit workbench."""
    return ThreadingHTTPServer((host, port), _make_handler(bind_host=host))


def serve_workbench(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = False) -> int:
    """Run the local drag-and-drop PCB workbench until interrupted."""
    server = create_workbench_server(host=host, port=port)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    print(f"jlc-guard 可视化 PCB 工作台已启动: {url}（按 Ctrl+C 停止）")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
