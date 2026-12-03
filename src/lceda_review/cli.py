"""Typer CLI entrypoint for LCEDA Review Agent."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.console import Console

from lceda_review.agent import run_llm_review
from lceda_review.cli_bridge import LcedaCliBridge, LcedaCliError
from lceda_review.mcp_server import serve_stdio
from lceda_review.models import ReviewReport
from lceda_review.parser import append_attr_update, parse_project
from lceda_review.report import print_terminal_report, render_html, render_markdown
from lceda_review.rules import run_all_rules
from lceda_review.web_ui import serve_ui

app = typer.Typer(
    name="lceda-review",
    help="嘉立创 EDA 专业版 (.eprj3 & LCEDA-Pro CLI) AI 智能审图与一键修复 Agent",
    no_args_is_help=True,
)
console = Console()


@app.command()
def doctor(
    cli_path: Annotated[Optional[str], typer.Option("--cli-path", help="手动指定 LCEDA-Pro 可执行文件路径")] = None,
) -> None:
    """检测本机嘉立创 EDA 专业版 CLI 与桌面桥接状态。"""
    bridge = LcedaCliBridge(cli_path=cli_path)
    if not bridge.available:
        console.print("[bold red]❌ 未检测到嘉立创 EDA 专业版 CLI（要求 ≥ V4.1.70）。[/bold red]")
        console.print("请先安装最新版桌面客户端，或设置环境变量 `LCEDA_PRO_CLI`。")
        raise typer.Exit(code=1)

    console.print(f"[green]✓ CLI 路径：[/green]{bridge.cli_path}")
    try:
        res = bridge.doctor()
        if res.get("ok"):
            val = res.get("value") or {}
            console.print(
                f"[bold green]✓ 桥接已连接[/bold green] | 版本: [cyan]{val.get('bridgeVersion')}[/cyan] "
                f"| 端点: `{val.get('endpoint')}` | 延迟: {res.get('durationMs')}ms"
            )
            sessions = bridge.session_list()
            console.print(f"当前活动编辑器会话数：{len(sessions)}")
            for s in sessions:
                console.print(f"  - `{s.get('sessionId')}` ({s.get('origin')}) — {s.get('title')}")
        else:
            console.print(f"[yellow]⚠️ 客户端未运行或桥接未就绪：[/yellow]{res.get('error')}")
            raise typer.Exit(code=1)
    except LcedaCliError as exc:
        console.print(f"[red]CLI 调用失败：[/red]{exc}")
        raise typer.Exit(code=1)


@app.command()
def review(
    project: Annotated[Path, typer.Argument(help=".eprj3 工程目录或 .epro2 压缩包路径")],
    ai: Annotated[bool, typer.Option("--ai/--no-ai", help="是否启用大模型深度电路审查")] = True,
    drc: Annotated[bool, typer.Option("--drc", help="是否联动运行中的嘉立创 EDA 执行内置 DRC")] = False,
    output: Annotated[Optional[Path], typer.Option("-o", "--output", help="导出 Markdown 报告路径")] = None,
    html_out: Annotated[Optional[Path], typer.Option("--html", help="导出 HTML 可视化报告路径")] = None,
    json_out: Annotated[Optional[Path], typer.Option("--json", help="导出 JSON 结构化报告路径")] = None,
) -> None:
    """对 .eprj3 / .epro2 工程执行智能审图并输出报告。"""
    graph = parse_project(project)
    findings = run_all_rules(graph)

    llm_summary = ""
    if ai:
        llm_summary, ai_findings = run_llm_review(graph, findings)
        findings.extend(ai_findings)

    cli_version = ""
    drc_checked = False
    drc_ok: bool | None = None
    bridge = LcedaCliBridge()
    if bridge.available:
        try:
            doc_res = bridge.doctor()
            if doc_res.get("ok"):
                cli_version = str((doc_res.get("value") or {}).get("bridgeVersion") or "")
            if drc and doc_res.get("ok"):
                open_res = bridge.open_project(project)
                if open_res.get("ok"):
                    sid = (open_res.get("value") or {}).get("sessionId")
                    drc_res = bridge.run_sch_drc(session_id=sid)
                    drc_checked = True
                    drc_ok = bool(drc_res.get("ok") and drc_res.get("value") is True)
        except Exception as exc:
            console.print(f"[yellow]提示：CLI 联动检查跳过（{exc}）[/yellow]")

    report = ReviewReport(
        project_name=graph.project_name,
        project_path=graph.project_path,
        cli_version=cli_version,
        component_count=len(graph.components),
        net_count=len(graph.nets),
        findings=findings,
        llm_summary=llm_summary,
        drc_checked=drc_checked,
        drc_ok=drc_ok,
    )

    print_terminal_report(report, console=console)

    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(render_markdown(report), encoding="utf-8")
        console.print(f"[green]✓ Markdown 报告已保存：[/green]{output}")
    if html_out:
        html_out.parent.mkdir(parents=True, exist_ok=True)
        html_out.write_text(render_html(report), encoding="utf-8")
        console.print(f"[green]✓ HTML 报告已保存：[/green]{html_out}")
    if json_out:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        console.print(f"[green]✓ JSON 报告已保存：[/green]{json_out}")


@app.command()
def highlight(
    project: Annotated[Path, typer.Argument(help=".eprj3 工程目录路径")],
    designator: Annotated[list[str], typer.Option("-d", "--designator", help="需要高亮定位的器件位号（可多次传入）")],
    session_id: Annotated[Optional[str], typer.Option("--session", help="指定已有编辑器 sessionId")] = None,
) -> None:
    """通过 LCEDA-Pro CLI 在运行中的嘉立创 EDA 编辑器里高亮并缩放定位问题器件。"""
    bridge = LcedaCliBridge()
    if not bridge.available:
        console.print("[red]❌ 未检测到 LCEDA-Pro CLI。[/red]")
        raise typer.Exit(code=1)

    sid = session_id
    if not sid:
        open_res = bridge.open_project(project)
        if not open_res.get("ok"):
            console.print(f"[red]打开工程失败：[/red]{open_res.get('error')}")
            raise typer.Exit(code=1)
        sid = (open_res.get("value") or {}).get("sessionId")

    toast = f"LCEDA Review Agent 已定位问题器件: {', '.join(designator)}"
    res = bridge.highlight_designators(designator, session_id=sid, toast=toast)
    if res.get("ok"):
        console.print(f"[green]✓ 已在编辑器中高亮定位：[/green]{', '.join(designator)} -> {json.dumps(res.get('value'), ensure_ascii=False)}")
    else:
        console.print(f"[red]高亮失败：[/red]{res.get('error')}")
        raise typer.Exit(code=1)


@app.command()
def fix(
    project: Annotated[Path, typer.Argument(help=".eprj3 工程目录路径")],
    apply: Annotated[bool, typer.Option("--apply", help="真正写回 .eprj3 文件（默认仅预览 dry-run）")] = False,
    validate: Annotated[bool, typer.Option("--validate/--no-validate", help="写回后调用 LCEDA-Pro format validate 校验")] = True,
) -> None:
    """预览或一键修复审图发现的可自动修正缺陷（遵循 V3 日志追加规范）。"""
    graph = parse_project(project)
    findings = run_all_rules(graph)
    fixable = [f for f in findings if f.auto_fixable and f.fix_action]

    if not fixable:
        console.print("[green]✓ 当前工程没有待自动修复的项目。[/green]")
        return

    console.print(f"发现 [bold cyan]{len(fixable)}[/bold cyan] 项可自动修复缺陷：")
    for idx, f in enumerate(fixable, start=1):
        act = f.fix_action
        assert act is not None
        console.print(
            f"  {idx}. [{f.rule_id}] {act.target_designator}.{act.attr_key}: "
            f"`{act.old_value or '(空)'}` → [bold green]`{act.new_value}`[/bold green] ({act.description})"
        )

    if not apply:
        console.print("\n[yellow]当前为预览模式（dry-run），加上 `--apply` 即可安全写回 .eprj3 日志文件。[/yellow]")
        return

    touched_files: set[Path] = set()
    for f in fixable:
        act = f.fix_action
        assert act is not None
        comp = graph.component_by_designator(act.target_designator)
        if not comp or not act.sheet_file:
            continue
        res = append_attr_update(act.sheet_file, comp, act.attr_key, act.new_value)
        touched_files.add(Path(act.sheet_file))
        console.print(
            f"[green]✓ 已写回[/green] {act.target_designator}.{act.attr_key}={act.new_value} "
            f"(ticket={res['ticket']})"
        )

    if validate:
        bridge = LcedaCliBridge()
        if bridge.available:
            for tf in sorted(touched_files):
                vres = bridge.format_validate(tf, lenient=True)
                status = "✅ 校验通过" if vres.get("ok") else f"⚠️ 校验提示: {vres.get('error') or vres.get('value')}"
                console.print(f"[cyan]format validate[/cyan] {tf.name}: {status}")
        else:
            console.print("[dim]未检测到 LCEDA-Pro CLI，跳过 format validate。[/dim]")


@app.command()
def mcp() -> None:
    """以标准 stdio MCP Server 模式启动，供 Antigravity / Claude Code / Cursor 直接调用。"""
    serve_stdio()


@app.command()
def ui(
    host: Annotated[str, typer.Option("--host", help="监听地址")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="监听端口")] = 8765,
    no_browser: Annotated[bool, typer.Option("--no-browser", help="启动时不自动打开浏览器")] = False,
) -> None:
    """启动零命令行图形界面工作台（选工程 → AI 审图 → 嘉立创 EDA 高亮定位 → 一键修复）。"""
    serve_ui(host=host, port=port, open_browser=not no_browser)
