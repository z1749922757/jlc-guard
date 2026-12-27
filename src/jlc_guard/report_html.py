"""Interactive standalone Chinese HTML report generator for jlc-guard audit results."""

from __future__ import annotations

import html
import json
from typing import Any

from .models import AuditResult


def render_audit_html(
    audit: AuditResult,
    fix_plan: dict[str, Any] | None = None,
    analysis_md: str = "",
    agent_trace: list[dict[str, Any]] | None = None,
) -> str:
    """Render an attractive, self-contained interactive HTML audit dashboard."""
    status_text = "通过打样基础检查" if audit.passed else "存在阻断性问题"
    status_cls = "pass" if audit.passed else "fail"
    score_color = "#10b981" if audit.score >= 85 else ("#f59e0b" if audit.score >= 60 else "#ef4444")

    rows_html = []
    for f in audit.findings:
        sev_label = {"critical": "严重", "warning": "警告", "info": "提示"}.get(f.severity, f.severity)
        search_blob = f"{f.rule_id} {f.category} {f.title} {f.message} {f.target} {f.suggestion}".lower()
        rows_html.append(
            f"""
            <tr data-severity="{html.escape(f.severity)}" data-search="{html.escape(search_blob)}">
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
            '<tr><td colspan="6" class="empty">没有待处理的 ERC / DFM / BOM / SI-PI 问题。</td></tr>'
        )

    metrics = audit.metrics
    baseline_block = ""
    if metrics.get("baseline_path"):
        baseline_block = f"""
        <section class="card"><h2>Baseline 增量审查</h2>
          <p>基线：<code>{html.escape(str(metrics['baseline_path']))}</code>；
          已抑制 <strong>{metrics.get('baseline_suppressed_count', 0)}</strong> 个既有问题，
          已解决 <strong>{metrics.get('baseline_resolved_count', 0)}</strong> 个问题。</p>
        </section>"""
    waived_block = ""
    if metrics.get("waived_findings"):
        waived_rows = "".join(
            f"<tr><td><code>{html.escape(item['rule_id'])}</code></td><td>{html.escape(item['target'])}</td>"
            f"<td>{html.escape(item['title'])}</td><td>{html.escape(item['source'])}</td>"
            f"<td>{html.escape(item['reason'] or '未注明原因')}</td></tr>"
            for item in metrics["waived_findings"]
        )
        waived_block = f"""
        <section class="card"><h2>已豁免问题（不计分）</h2>
          <table><thead><tr><th>规则</th><th>目标</th><th>问题</th><th>来源</th><th>原因</th></tr></thead>
          <tbody>{waived_rows}</tbody></table>
        </section>"""

    cat_counts: dict[str, int] = {}
    for f in audit.findings:
        cat_counts[f.category] = cat_counts.get(f.category, 0) + 1

    action_count = len(fix_plan["actions"]) if fix_plan else 0
    auto_count = fix_plan.get("automatable_actions", 0) if fix_plan else 0

    analysis_block = ""
    if analysis_md:
        analysis_block = f"""
        <section class="card">
          <h2>AI Agent 审查总结</h2>
          <pre class="analysis">{html.escape(analysis_md)}</pre>
        </section>
        """

    trace_block = ""
    if agent_trace:
        trace_rows = []
        for t in agent_trace:
            trace_rows.append(
                f"""
                <tr>
                  <td>{html.escape(str(t.get('step', '')))}</td>
                  <td><code>{html.escape(str(t.get('tool', '')))}</code></td>
                  <td>{html.escape(str(t.get('thought', '')))}</td>
                  <td><code>{html.escape(str(t.get('observation_summary', '')))}</code></td>
                </tr>
                """
            )
        trace_block = f"""
        <section class="card">
          <h2>Agent 多步推理轨迹（Tool-Calling Trace）</h2>
          <table>
            <thead>
              <tr><th>步骤</th><th>调用工具</th><th>思考依据</th><th>观察摘要</th></tr>
            </thead>
            <tbody>{''.join(trace_rows)}</tbody>
          </table>
        </section>
        """

    acceptance_block = ""
    if fix_plan and fix_plan.get("acceptance_table"):
        acc_rows = []
        for row in fix_plan["acceptance_table"]:
            auto_badge = '<span class="badge badge-info">可自动</span>' if row.get("automatable") else '<span class="badge badge-warning">人工</span>'
            acc_rows.append(
                f"""
                <tr>
                  <td><code>{html.escape(row['action_id'])}</code></td>
                  <td><code>{html.escape(row['rule_id'])}</code></td>
                  <td><code>{html.escape(row['target'])}</code></td>
                  <td>{html.escape(row['expected_goal'])}</td>
                  <td>{html.escape(row['impact_scope'])}</td>
                  <td>{html.escape(row['verification_basis'])}</td>
                  <td>{auto_badge}</td>
                </tr>
                """
            )
        acceptance_block = f"""
        <section class="card">
          <h2>目标验收表（默认 Dry-Run · 可自动补丁 {auto_count} / {action_count}）</h2>
          <table>
            <thead>
              <tr><th>编号</th><th>规则</th><th>目标</th><th>预期目标</th><th>操作影响范围</th><th>检验依据</th><th>执行方式</th></tr>
            </thead>
            <tbody>{''.join(acc_rows)}</tbody>
          </table>
        </section>
        """

    patches_block = ""
    if fix_plan and fix_plan.get("actions"):
        details_list = []
        for action in fix_plan["actions"][:12]:
            details_list.append(
                f"""
                <details class="patch-item">
                  <summary><code>{html.escape(action['action_id'])}</code> · <code>{html.escape(action['rule_id'])}</code> → <code>{html.escape(action['target'])}</code>（风险：{html.escape(action['risk'])}）</summary>
                  <div class="sub">回滚方式：{html.escape(action['rollback_note'])}</div>
                  <pre class="code">{html.escape(action['easyeda_js'])}</pre>
                </details>
                """
            )
        patches_block = f"""
        <section class="card">
          <h2>可审阅 JS 补丁预览（供 <code>easyeda-pro invoke</code> 执行）</h2>
          {''.join(details_list)}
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
    .container {{ max-width: 1220px; margin: 0 auto; }}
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
    .card {{ background: var(--panel); border: 1px solid var(--border); border-radius: 14px; padding: 20px; margin-bottom: 20px; overflow-x: auto; }}
    .card h2 {{ margin: 0 0 14px 0; font-size: 17px; }}
    .toolbar {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 14px; }}
    .filters {{ display: flex; gap: 8px; flex-wrap: wrap; }}
    .filters button {{
      background: var(--panel-2); color: var(--text); border: 1px solid var(--border);
      padding: 6px 14px; border-radius: 8px; cursor: pointer; font-size: 13px;
    }}
    .filters button.active {{ background: #2563eb; border-color: #3b82f6; }}
    .search-input {{
      background: var(--panel-2); color: var(--text); border: 1px solid var(--border);
      padding: 7px 12px; border-radius: 8px; font-size: 13px; min-width: 240px;
    }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ text-align: left; padding: 10px; border-bottom: 1px solid var(--border); vertical-align: top; }}
    th {{ color: var(--muted); font-weight: 600; font-size: 12px; }}
    .sub {{ color: var(--muted); margin-top: 4px; font-size: 12px; }}
    code {{ background: rgba(255,255,255,.06); padding: 2px 6px; border-radius: 5px; font-family: Consolas, monospace; font-size: 12px; }}
    .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; white-space: nowrap; }}
    .badge-critical {{ background: rgba(239,68,68,.2); color: #f87171; }}
    .badge-warning {{ background: rgba(245,158,11,.2); color: #fbbf24; }}
    .badge-info {{ background: rgba(56,189,248,.2); color: #7dd3fc; }}
    .empty {{ text-align: center; color: #34d399; padding: 28px; }}
    .analysis {{ white-space: pre-wrap; margin: 0; font-family: inherit; color: var(--text); background: var(--panel-2); padding: 14px; border-radius: 10px; }}
    .patch-item {{ border: 1px solid var(--border); border-radius: 10px; padding: 10px 14px; margin-bottom: 10px; background: var(--panel-2); }}
    .patch-item summary {{ cursor: pointer; font-size: 13px; font-weight: 600; }}
    .code {{ white-space: pre-wrap; background: #0a101d; border: 1px solid var(--border); border-radius: 8px; padding: 10px; font-family: Consolas, monospace; font-size: 12px; margin: 8px 0 0 0; overflow-x: auto; }}
    footer {{ color: var(--muted); font-size: 12px; text-align: center; margin-top: 24px; }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>jlc-guard 工程审查报告 · {html.escape(audit.project_name)}</h1>
        <div class="meta">工艺档位：<code>{html.escape(metrics.get('profile', 'standard'))}</code> ｜ 配置文件：{html.escape(metrics.get('config_path') or '内置默认')} ｜ 规则数：{metrics.get('rule_count', 0)} ｜ 已豁免：{metrics.get('waived_count', 0)}</div>
        <div class="meta">路径：{html.escape(audit.source_path)} ｜ 格式：<code>.{html.escape(audit.source_format)}</code> / <code>{html.escape(str(audit.metrics.get('format_dialect', 'v3_log')))}</code> ｜ 解析文件：{audit.metrics.get('files_parsed', 0)} 个</div>
      </div>
      <div class="status {status_cls}">{status_text}</div>
    </header>

    <div class="grid">
      <div class="kpi"><div class="label">工程健康分</div><div class="value" style="color:{score_color}">{audit.score}</div></div>
      <div class="kpi"><div class="label">严重 (Critical)</div><div class="value" style="color:var(--critical)">{audit.summary['critical']}</div></div>
      <div class="kpi"><div class="label">警告 (Warning)</div><div class="value" style="color:var(--warning)">{audit.summary['warning']}</div></div>
      <div class="kpi"><div class="label">提示 (Info)</div><div class="value" style="color:var(--info)">{audit.summary['info']}</div></div>
      <div class="kpi"><div class="label">LCSC 料号覆盖率</div><div class="value">{audit.metrics.get('lcsc_coverage_pct', 0)}%</div></div>
      <div class="kpi"><div class="label">器件 / 网络 / 焊盘</div><div class="value" style="font-size:20px;padding-top:8px">{audit.metrics.get('active_component_count', 0)} / {audit.metrics.get('net_count', 0)} / {audit.metrics.get('pad_count', 0)}</div></div>
    </div>

    {analysis_block}
    {trace_block}

    <section class="card">
      <h2>问题清单与修复建议</h2>
      <div class="toolbar">
        <div class="filters">
          <button class="active" onclick="setSeverity('all', this)">全部 ({len(audit.findings)})</button>
          <button onclick="setSeverity('critical', this)">严重 ({audit.summary['critical']})</button>
          <button onclick="setSeverity('warning', this)">警告 ({audit.summary['warning']})</button>
          <button onclick="setSeverity('info', this)">提示 ({audit.summary['info']})</button>
        </div>
        <input type="text" class="search-input" id="search-box" placeholder="搜索规则、位号、网络或关键词..." oninput="applyFilters()" />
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

    {waived_block}
    {baseline_block}
    {acceptance_block}
    {patches_block}

    <footer>
      由 <strong>jlc-guard</strong> 自动生成 · #嘉立创EDA AI生态热身赛 · 类别统计：{html.escape(json.dumps(cat_counts, ensure_ascii=False))}
    </footer>
  </div>
  <script>
    let currentSev = 'all';
    function setSeverity(sev, btn) {{
      currentSev = sev;
      document.querySelectorAll('.filters button').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      applyFilters();
    }}
    function applyFilters() {{
      const q = (document.getElementById('search-box').value || '').trim().toLowerCase();
      document.querySelectorAll('#findings-body tr[data-severity]').forEach(tr => {{
        const matchSev = (currentSev === 'all' || tr.dataset.severity === currentSev);
        const matchQ = (!q || (tr.dataset.search || '').includes(q));
        tr.style.display = (matchSev && matchQ) ? '' : 'none';
      }});
    }}
  </script>
</body>
</html>
"""
