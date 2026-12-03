"""Markdown, HTML, and Rich terminal formatters for ReviewReport."""

from __future__ import annotations

import html

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from lceda_review.models import ReviewReport, Severity

SEV_EMOJI = {
    Severity.ERROR: "🔴 ERROR",
    Severity.WARN: "🟡 WARN",
    Severity.INFO: "🔵 INFO",
}

SEV_COLOR = {
    Severity.ERROR: "bold red",
    Severity.WARN: "bold yellow",
    Severity.INFO: "cyan",
}


def render_markdown(report: ReviewReport) -> str:
    """Render a clean GitHub-flavored Markdown review report."""
    lines: list[str] = [
        f"# 嘉立创 EDA 智能审图报告 — `{report.project_name}`",
        "",
        f"- **工程路径**：`{report.project_path}`",
        f"- **生成时间**：{report.timestamp}",
        f"- **器件 / 网络数**：{report.component_count} 个器件 / {report.net_count} 条网络",
        f"- **检出统计**：🔴 ERROR `{report.error_count}` ｜ 🟡 WARN `{report.warn_count}` ｜ 🔵 INFO `{report.info_count}`",
    ]
    if report.cli_version:
        lines.append(f"- **嘉立创 EDA CLI 版本**：`{report.cli_version}`")
    if report.drc_checked:
        lines.append(f"- **编辑器内置 DRC**：{'✅ 通过' if report.drc_ok else '⚠️ 存在违规或未通过'}")

    if report.llm_summary:
        lines.extend(["", "## AI 综合评估摘要", "", f"> {report.llm_summary}"])

    lines.extend(["", "## 审图问题清单", ""])
    if not report.findings:
        lines.append("✅ 未发现明显电路逻辑或 DFM 问题！")
        return "\n".join(lines) + "\n"

    lines.extend(
        [
            "| 级别 | 规则 | 分类 | 问题标题 | 涉及位号 | 自动修复 |",
            "| :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for f in report.findings:
        des = ", ".join(f"`{d}`" for d in f.designators) if f.designators else "-"
        fix_tag = "✅ 支持" if f.auto_fixable else "手动"
        lines.append(
            f"| {SEV_EMOJI[f.severity]} | `{f.rule_id}` | {f.category} | {f.title} | {des} | {fix_tag} |"
        )

    lines.extend(["", "## 详细分析与修复建议", ""])
    for idx, f in enumerate(report.findings, start=1):
        lines.append(f"### {idx}. [{f.severity.value}] {f.title}")
        lines.append(f"- **规则 / 来源**：`{f.rule_id}` ({f.source})")
        if f.designators:
            lines.append(f"- **涉及器件**：{', '.join(f'`{d}`' for d in f.designators)}")
        if f.nets:
            lines.append(f"- **涉及网络**：{', '.join(f'`{n}`' for n in f.nets)}")
        lines.append(f"- **问题分析**：{f.description}")
        if f.suggestion:
            lines.append(f"- **修复建议**：{f.suggestion}")
        if f.auto_fixable and f.fix_action:
            lines.append(
                f"- **一键修复动作**：`{f.fix_action.target_designator}.{f.fix_action.attr_key}`: "
                f"`{f.fix_action.old_value or '(空)'}` → `{f.fix_action.new_value}`"
            )
        lines.append("")

    return "\n".join(lines)


def render_html(report: ReviewReport) -> str:
    """Render a standalone, visually polished HTML review report."""
    cards: list[str] = []
    for f in report.findings:
        badge_cls = f.severity.value.lower()
        des = html.escape(", ".join(f.designators) or "-")
        nets = html.escape(", ".join(f.nets) or "-")
        fix_html = ""
        if f.auto_fixable and f.fix_action:
            fix_html = (
                f"<div class='fix-box'>⚡ <strong>可一键修复</strong>："
                f"{html.escape(f.fix_action.description)}</div>"
            )
        cards.append(
            f"""
            <div class="card {badge_cls}">
              <div class="card-head">
                <span class="badge {badge_cls}">{html.escape(f.severity.value)}</span>
                <span class="rule">{html.escape(f.rule_id)} · {html.escape(f.category)}</span>
              </div>
              <h3>{html.escape(f.title)}</h3>
              <p class="meta">器件：<code>{des}</code> ｜ 网络：<code>{nets}</code></p>
              <p>{html.escape(f.description)}</p>
              <p class="suggestion"><strong>建议：</strong>{html.escape(f.suggestion)}</p>
              {fix_html}
            </div>
            """
        )

    summary_html = (
        f"<div class='summary'><strong>AI 综合评估：</strong>{html.escape(report.llm_summary)}</div>"
        if report.llm_summary
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>LCEDA Review Report - {html.escape(report.project_name)}</title>
<style>
  :root {{ --bg:#0f172a; --card:#1e293b; --text:#e2e8f0; --muted:#94a3b8; --err:#ef4444; --warn:#f59e0b; --info:#38bdf8; --ok:#22c55e; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Segoe UI", sans-serif; background: var(--bg); color: var(--text); margin: 0; padding: 32px; line-height: 1.6; }}
  .wrap {{ max-width: 960px; margin: 0 auto; }}
  h1 {{ margin: 0 0 8px; font-size: 26px; }}
  .sub {{ color: var(--muted); font-size: 14px; margin-bottom: 24px; }}
  .stats {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 24px; }}
  .stat {{ background: var(--card); border-radius: 10px; padding: 14px 16px; border: 1px solid #334155; }}
  .stat .num {{ font-size: 24px; font-weight: 700; }}
  .stat .lbl {{ color: var(--muted); font-size: 12px; }}
  .summary {{ background: #172554; border-left: 4px solid var(--info); padding: 14px 16px; border-radius: 8px; margin-bottom: 24px; }}
  .card {{ background: var(--card); border-radius: 10px; padding: 18px 20px; margin-bottom: 14px; border-left: 4px solid var(--info); }}
  .card.error {{ border-left-color: var(--err); }}
  .card.warn {{ border-left-color: var(--warn); }}
  .card-head {{ display: flex; align-items: center; gap: 10px; margin-bottom: 6px; }}
  .badge {{ font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 999px; color: #0f172a; }}
  .badge.error {{ background: var(--err); color: #fff; }}
  .badge.warn {{ background: var(--warn); }}
  .badge.info {{ background: var(--info); }}
  .rule {{ color: var(--muted); font-size: 12px; }}
  .card h3 {{ margin: 4px 0 8px; font-size: 17px; }}
  .meta {{ color: var(--muted); font-size: 13px; margin: 0 0 8px; }}
  code {{ background: #0f172a; padding: 2px 6px; border-radius: 4px; font-size: 12px; }}
  .suggestion {{ color: #bae6fd; }}
  .fix-box {{ margin-top: 10px; background: #052e16; border: 1px solid #166534; color: #bbf7d0; padding: 8px 12px; border-radius: 6px; font-size: 13px; }}
</style>
</head>
<body>
  <div class="wrap">
    <h1>嘉立创 EDA 智能审图报告 · {html.escape(report.project_name)}</h1>
    <div class="sub">工程路径：{html.escape(report.project_path)} ｜ 生成时间：{html.escape(report.timestamp)}</div>
    <div class="stats">
      <div class="stat"><div class="num" style="color:var(--err)">{report.error_count}</div><div class="lbl">ERROR 严重缺陷</div></div>
      <div class="stat"><div class="num" style="color:var(--warn)">{report.warn_count}</div><div class="lbl">WARN 风险提醒</div></div>
      <div class="stat"><div class="num" style="color:var(--info)">{report.info_count}</div><div class="lbl">INFO 优化建议</div></div>
      <div class="stat"><div class="num" style="color:var(--ok)">{report.component_count} / {report.net_count}</div><div class="lbl">器件数 / 网络数</div></div>
    </div>
    {summary_html}
    {''.join(cards) if cards else '<div class="card"><h3>✅ 未发现明显电路逻辑或 DFM 问题</h3></div>'}
  </div>
</body>
</html>
"""


def print_terminal_report(report: ReviewReport, console: Console | None = None) -> None:
    """Display a clean Rich summary table in the terminal."""
    con = console or Console()
    header = (
        f"[bold]{report.project_name}[/bold]  |  "
        f"器件: {report.component_count}  网络: {report.net_count}  |  "
        f"[red]ERROR: {report.error_count}[/red]  "
        f"[yellow]WARN: {report.warn_count}[/yellow]  "
        f"[cyan]INFO: {report.info_count}[/cyan]"
    )
    con.print(Panel(header, title="LCEDA Review Agent 审图结果", border_style="blue"))

    if report.llm_summary:
        con.print(f"[dim]AI 摘要：[/dim]{report.llm_summary}\n")

    if not report.findings:
        con.print("[bold green]✅ 未发现明显电路逻辑或 DFM 问题！[/bold green]")
        return

    table = Table(show_header=True, header_style="bold magenta", expand=True)
    table.add_column("级别", width=8)
    table.add_column("规则", width=10)
    table.add_column("分类", width=16)
    table.add_column("问题说明", ratio=3)
    table.add_column("位号", width=14)
    table.add_column("自动修复", width=8)

    for f in report.findings:
        table.add_row(
            f"[{SEV_COLOR[f.severity]}]{f.severity.value}[/{SEV_COLOR[f.severity]}]",
            f.rule_id,
            f.category,
            f.title,
            ", ".join(f.designators) or "-",
            "[green]支持[/green]" if f.auto_fixable else "手动",
        )
    con.print(table)
