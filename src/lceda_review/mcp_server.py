"""Lightweight JSON-RPC 2.0 stdio MCP Server for LCEDA Review Agent.

Exposes hardware schematic/PCB review, live editor highlighting, and safe V3
auto-fix tools to MCP-compatible AI assistants (Antigravity, Claude Code, Cursor, etc.).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from lceda_review import __version__
from lceda_review.agent import run_llm_review
from lceda_review.cli_bridge import LcedaCliBridge
from lceda_review.models import ReviewReport
from lceda_review.parser import append_attr_update, parse_project
from lceda_review.report import render_markdown
from lceda_review.rules import run_all_rules

TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "lceda_doctor",
        "description": "检测本机嘉立创 EDA 专业版 CLI (LCEDA-Pro >= V4.1.70) 与桌面桥接会话状态。",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "lceda_review_project",
        "description": "解析嘉立创 EDA .eprj3 工程或 .epro2 压缩包，执行 9 条确定性硬件/DFM 规则与可选大模型深度电路审查，返回结构化报告。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": ".eprj3 工程目录或 .epro2 文件路径"},
                "use_ai": {"type": "boolean", "description": "是否调用大模型执行深度电路审图（默认 true）", "default": True},
                "format": {
                    "type": "string",
                    "enum": ["markdown", "json"],
                    "description": "返回报告格式（markdown 或 json）",
                    "default": "markdown",
                },
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "lceda_highlight_components",
        "description": "通过 LCEDA-Pro CLI 在运行中的嘉立创 EDA 专业版编辑器内高亮并缩放定位指定器件位号。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": ".eprj3 工程目录路径"},
                "designators": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "需要高亮定位的器件位号列表，例如 ['U1', 'R2']",
                },
            },
            "required": ["project_path", "designators"],
        },
    },
    {
        "name": "lceda_fix_project",
        "description": "预览或一键修复审图检出的可自动修正缺陷（遵循 .eprj3 V3 日志追加规范），并可选调用官方 format validate 校验。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": ".eprj3 工程目录路径"},
                "apply": {"type": "boolean", "description": "是否真正写回磁盘（false 为 dry-run 预览）", "default": False},
                "validate": {"type": "boolean", "description": "写回后是否调用 LCEDA-Pro format validate", "default": True},
            },
            "required": ["project_path"],
        },
    },
]


def _handle_tool_call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "lceda_doctor":
        bridge = LcedaCliBridge()
        if not bridge.available:
            return {"ok": False, "error": "LCEDA-Pro CLI not found on this machine."}
        doc = bridge.doctor()
        sessions = bridge.session_list() if doc.get("ok") else []
        return {"ok": bool(doc.get("ok")), "cli_path": bridge.cli_path, "doctor": doc, "sessions": sessions}

    if name == "lceda_review_project":
        proj = Path(str(arguments["project_path"]))
        use_ai = bool(arguments.get("use_ai", True))
        fmt = str(arguments.get("format", "markdown"))
        graph = parse_project(proj)
        findings = run_all_rules(graph)
        llm_summary = ""
        if use_ai:
            llm_summary, ai_findings = run_llm_review(graph, findings)
            findings.extend(ai_findings)
        report = ReviewReport(
            project_name=graph.project_name,
            project_path=graph.project_path,
            component_count=len(graph.components),
            net_count=len(graph.nets),
            findings=findings,
            llm_summary=llm_summary,
        )
        if fmt == "json":
            return json.loads(report.model_dump_json())
        return {"markdown": render_markdown(report), "errors": report.error_count, "warns": report.warn_count}

    if name == "lceda_highlight_components":
        proj = Path(str(arguments["project_path"]))
        designators = [str(d) for d in (arguments.get("designators") or [])]
        bridge = LcedaCliBridge()
        open_res = bridge.open_project(proj)
        if not open_res.get("ok"):
            return {"ok": False, "error": open_res.get("error")}
        sid = (open_res.get("value") or {}).get("sessionId")
        toast = f"LCEDA Review Agent 已定位: {', '.join(designators)}"
        return bridge.highlight_designators(designators, session_id=sid, toast=toast)

    if name == "lceda_fix_project":
        proj = Path(str(arguments["project_path"]))
        apply = bool(arguments.get("apply", False))
        validate = bool(arguments.get("validate", True))
        graph = parse_project(proj)
        findings = run_all_rules(graph)
        fixable = [f for f in findings if f.auto_fixable and f.fix_action]
        planned = [
            {
                "rule_id": f.rule_id,
                "designator": f.fix_action.target_designator,
                "attr_key": f.fix_action.attr_key,
                "old_value": f.fix_action.old_value,
                "new_value": f.fix_action.new_value,
                "description": f.fix_action.description,
            }
            for f in fixable
            if f.fix_action
        ]
        if not apply:
            return {"applied": False, "planned_fixes": planned}

        applied_results = []
        touched: set[Path] = set()
        for f in fixable:
            act = f.fix_action
            if not act:
                continue
            comp = graph.component_by_designator(act.target_designator)
            if not comp or not act.sheet_file:
                continue
            applied_results.append(append_attr_update(act.sheet_file, comp, act.attr_key, act.new_value))
            touched.add(Path(act.sheet_file))

        validations = []
        if validate:
            bridge = LcedaCliBridge()
            if bridge.available:
                for tf in sorted(touched):
                    validations.append({"file": tf.name, "result": bridge.format_validate(tf, lenient=True)})
        return {"applied": True, "changes": applied_results, "validations": validations}

    raise ValueError(f"Unknown MCP tool: {name}")


def dispatch_rpc_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Handle one JSON-RPC 2.0 MCP message and return a response dict (or None for notifications)."""
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "notifications/initialized":
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "lceda-review-agent", "version": __version__},
            },
        }

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_SCHEMA}}

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        try:
            result = _handle_tool_call(tool_name, arguments)
            text = result["markdown"] if isinstance(result, dict) and "markdown" in result else json.dumps(result, ensure_ascii=False, indent=2)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": text}], "isError": False},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True},
            }

    if req_id is not None:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    return None


def serve_stdio() -> None:
    """Run the MCP server loop over stdin/stdout (newline-delimited JSON-RPC 2.0)."""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = dispatch_rpc_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
