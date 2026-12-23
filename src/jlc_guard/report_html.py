"""Interactive standalone Chinese HTML report generator for jlc-guard audit results."""

from __future__ import annotations

import html
import json
from typing import Any

from .models import AuditResult


def render_audit_html(audit: AuditResult, fix_plan: dict[str, Any] | None = None, analysis_md: str = "") -> str:
    """Render an attractive, self-contained interactive HTML audit dashboard."""
    status_text = "通过打样基础检查" if audit.passed else "存在阻断性问题"
    status_cls = "pass" if audit.passed else "fail"
    score_color = "#10b981" if audit.score >= 85 else ("#f59e0b" if audit.score >= 60 else "#ef4444")

    rows_html = []
    for f in audit.findings:
        sev_label = {"critical": "严重", "warning": "警告", "info": "提示"}.get(f.severity, f.severity)
        rows_html.append(
            f"""
            <tr data-severity="{html.escape(f.severity)}">
              <td><span class="badge badge-{html.escape(f.severity)}">{sev_label}</span></td>
              <td><code>{html.escape(f.rule_id)}</code></td>
              <td>{html.escape(f.category)}</td>
              <td><strong>{html.escape(f.title)}</strong><div class="sub">{html.escape(f.message)}</div></td>
              <td><code>{html.escape(f.target)}</code></td>
              <td>{html.escape(f.suggestion)}</td>
            </tr>
            """
        )

    if not rows_html:
        rows_html.append(
            '<tr><td colspan="6" class="empty">🎉 未检测到 ERC / DFM / BOM / SI-PI 异常，当前工程状态优秀！</td></tr>'
        )

    cat_counts: dict[str, int] = {}
    for f in audit.findings:
        cat_counts[f.category] = cat_counts.get(f.category, 0) + 1

    action_count = len(fix_plan["actions"]) if fix_plan else 0
    analysis_block = ""
    if analysis_md:
        analysis_block = f"""
        <section class="card">
          <h2>AI Agent 审查总结</h2>
          <pre class="analysis">{html.escape(analysis_md)}</pre>
        </section>
        """

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>jlc-guard 审查报告 · {html.escape(audit.project_name)}</title>
  <style>
    :root {{
      --bg: #0b1220;
      --panel: #121b2e;
      --panel-2: #17233b;
      --text: #e6edf7;
      --muted: #93a4bf;
      --border: #24334f;
      --critical: #ef4444;
      --warning: #f59e0b;
      --info: #38bdf8;
      --pass: #10b981;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
      background: radial-gradient(circle at top right, #1a2947, var(--bg) 55%);
      color: var(--text); padding: 28px; line-height: 1.55;
    }}
    .container {{ max-width: 1180px; margin: 0 auto; }}
    header {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 16px; margin-bottom: 24px; }}
    h1 {{ margin: 0; font-size: 24px; }}
    .meta {{ color: var(--muted); font-size: 13px; margin-top: 6px; }}
    .status {{ padding: 8px 16px; border-radius: 999px; font-weight: 600; font-size: 14px; }}
    .status.pass {{ background: rgba(16,185,129,.18); color: #34d399; border: 1px solid rgba(16,185,129,.4); }}
    .status.fail {{ background: rgba(239,68,68,.18); color: #f87171; border: 1px solid rgba(239,68,68,.4); }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 14px; margin-bottom: 22px; }}
    .kpi {{ background: var(--panel); border: 1px solid var(--border); border-radius: 14px; padding: 16px 18px; }}
    .kpi .label {{ color: var(--muted); font-size: 12px; }}
    .kpi .value {{ font-size: 28px; font-weight: 700; margin-top: 4px; }}
    .card {{ background: var(--panel); border: 1px solid var(--border); border-radius: 14px; padding: 20px; margin-bottom: 20px; }}
    .card h2 {{ margin: 0 0 14px 0; font-size: 17px; }}
    .filters {{ display: flex; gap: 8px; margin-bottom: 14px; flex-wrap: wrap; }}
    .filters button {{
      background: var(--panel-2); color: var(--text); border: 1px solid var(--border);
      padding: 6px 14px; border-radius: 8px; cursor: pointer; font-size: 13px;
    }}
    .filters button.active {{ background: #2563eb; border-color: #3b82f6; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ text-align: left; padding: 11px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }}
    th {{ color: var(--muted); font-weight: 600; font-size: 12px; }}
    .sub {{ color: var(--muted); margin-top: 4px; font-size: 12px; }}
    code {{ background: rgba(255,255,255,.06); padding: 2px 6px; border-radius: 5px; font-family: Consolas, monospace; font-size: 12px; }}
    .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; }}
    .badge-critical {{ background: rgba(239,68,68,.2); color: #f87171; }}
    .badge-warning {{ background: rgba(245,158,11,.2); color: #fbbf24; }}
    .badge-info {{ background: rgba(56,189,248,.2); color: #7dd3fc; }}
    .empty {{ text-align: center; color: #34d399; padding: 28px; }}
    .analysis {{ white-space: pre-wrap; margin: 0; font-family: inherit; color: var(--text); background: var(--panel-2); padding: 14px; border-radius: 10px; }}
    footer {{ color: var(--muted); font-size: 12px; text-align: center; margin-top: 24px; }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>jlc-guard 工程审查报告 · {html.escape(audit.project_name)}</h1>
        <div class="meta">路径：{html.escape(audit.source_path)} ｜ 格式：<code>.{html.escape(audit.source_format)}</code> ｜ 解析文件：{audit.metrics.get('files_parsed', 0)} 个</div>
      </div>
      <div class="status {status_cls}">{status_text}</div>
    </header>

    <div class="grid">
      <div class="kpi"><div class="label">工程健康分</div><div class="value" style="color:{score_color}">{audit.score}</div></div>
      <div class="kpi"><div class="label">严重 (Critical)</div><div class="value" style="color:var(--critical)">{audit.summary['critical']}</div></div>
      <div class="kpi"><div class="label">警告 (Warning)</div><div class="value" style="color:var(--warning)">{audit.summary['warning']}</div></div>
      <div class="kpi"><div class="label">提示 (Info)</div><div class="value" style="color:var(--info)">{audit.summary['info']}</div></div>
      <div class="kpi"><div class="label">LCSC 料号覆盖率</div><div class="value">{audit.metrics.get('lcsc_coverage_pct', 0)}%</div></div>
      <div class="kpi"><div class="label">器件 / 网络 / 补丁</div><div class="value" style="font-size:20px;padding-top:8px">{audit.metrics.get('active_component_count', 0)} / {audit.metrics.get('net_count', 0)} / {action_count}</div></div>
    </div>

    {analysis_block}

    <section class="card">
      <h2>问题清单与修复建议</h2>
      <div class="filters">
        <button class="active" onclick="filterRows('all', this)">全部 ({len(audit.findings)})</button>
        <button onclick="filterRows('critical', this)">严重 ({audit.summary['critical']})</button>
        <button onclick="filterRows('warning', this)">警告 ({audit.summary['warning']})</button>
        <button onclick="filterRows('info', this)">提示 ({audit.summary['info']})</button>
      </div>
      <table>
        <thead>
          <tr><th>级别</th><th>规则</th><th>类别</th><th>问题描述</th><th>目标对象</th><th>建议动作</th></tr>
        </thead>
        <tbody id="findings-body">
          {''.join(rows_html)}
        </tbody>
      </table>
    </section>

    <footer>
      由 <strong>jlc-guard</strong> 自动生成 · #嘉立创EDA AI生态热身赛 · 类别统计：{html.escape(json.dumps(cat_counts, ensure_ascii=False))}
    </footer>
  </div>
  <script>
    function filterRows(sev, btn) {{
      document.querySelectorAll('.filters button').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      document.querySelectorAll('#findings-body tr[data-severity]').forEach(tr => {{
        tr.style.display = (sev === 'all' || tr.dataset.severity === sev) ? '' : 'none';
      }});
    }}
  </script>
</body>
</html>
"""
