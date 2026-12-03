"""End-to-end tests for .eprj3 parsing, hardware rules, auto-fixing, and reporting."""

from __future__ import annotations

import shutil
from pathlib import Path

from lceda_review.models import ReviewReport, Severity
from lceda_review.parser import append_attr_update, parse_log_file, parse_project
from lceda_review.report import render_html, render_markdown
from lceda_review.rules import run_all_rules

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


def test_v3_log_ticket_consistency_and_deletion(tmp_path: Path) -> None:
    """Verify higher ticket overrides lower ticket and empty inner payload deletes records."""
    log_file = tmp_path / "test.esch2"
    log_file.write_text(
        '{"type":"DOCHEAD","ticket":1}||{"docType":"SCH_PAGE","uuid":"doc1"}|\n'
        '{"type":"ATTR","id":"a1","ticket":2}||{"parentId":"c1","key":"Value","value":"10k"}|\n'
        '{"type":"ATTR","id":"a1","ticket":5}||{"parentId":"c1","key":"Value","value":"5.1k"}|\n'
        '{"type":"ATTR","id":"a2","ticket":3}||{"parentId":"c1","key":"Note","value":"old"}|\n'
        '{"type":"ATTR","id":"a2","ticket":6}||""|\n',
        encoding="utf-8",
    )
    docs = parse_log_file(log_file)
    assert len(docs) == 1
    assert docs[0].max_ticket == 6
    attrs = {r.rec_id: r.payload for r in docs[0].records if r.rec_type == "ATTR"}
    assert attrs["a1"]["value"] == "5.1k"
    assert "a2" not in attrs


def test_case1_mcu_minsys_findings() -> None:
    """Case 1 should catch missing MCU decoupling, missing I2C pull-ups, floating pins, and isolated part."""
    graph = parse_project(EXAMPLES_DIR / "case1_mcu_minsys")
    assert len(graph.components) == 3
    findings = run_all_rules(graph)
    rule_ids = {f.rule_id for f in findings}

    assert "PWR-001" in rule_ids  # STM32 +3V3 missing decoupling cap
    assert "IF-002" in rule_ids   # I2C1_SCL / I2C1_SDA missing pull-ups
    assert "MCU-001" in rule_ids  # NRST / BOOT0 floating
    assert "SCH-001" in rule_ids  # R99 isolated component


def test_case2_usbc_buck_and_autofix_roundtrip(tmp_path: Path) -> None:
    """Case 2 should catch wrong CC1 resistor & DCDC FB divider, then fix them cleanly."""
    proj_copy = tmp_path / "case2_usbc_buck"
    shutil.copytree(EXAMPLES_DIR / "case2_usbc_buck", proj_copy)

    graph = parse_project(proj_copy)
    findings = run_all_rules(graph)
    by_rule = {f.rule_id: f for f in findings}

    assert "PWR-002" in by_rule
    assert by_rule["PWR-002"].auto_fixable is True
    assert by_rule["PWR-002"].fix_action is not None
    assert by_rule["PWR-002"].fix_action.target_designator == "R2"

    # Apply all auto-fixes
    for f in findings:
        if f.auto_fixable and f.fix_action:
            comp = graph.component_by_designator(f.fix_action.target_designator)
            assert comp is not None
            append_attr_update(f.fix_action.sheet_file, comp, f.fix_action.attr_key, f.fix_action.new_value)

    # Re-parse and re-run rules: PWR-002 and CC1 wrong-value error must now be resolved!
    graph_after = parse_project(proj_copy)
    findings_after = run_all_rules(graph_after)
    ids_after = {f.id for f in findings_after}
    assert "PWR-002-U1" not in ids_after
    assert "IF-001-J1-CC1-VAL" not in ids_after


def test_case3_smt_dfm_and_reports() -> None:
    """Case 3 should catch >100mm board size, <4mil track, silkscreen overlap, and non-basic LCSC parts."""
    graph = parse_project(EXAMPLES_DIR / "case3_smt_dfm")
    findings = run_all_rules(graph)
    rule_ids = {f.rule_id for f in findings}

    assert "DFM-001" in rule_ids  # 120mm x 85mm > 100mm
    assert "DFM-002" in rule_ids  # R1/R2/C1 non-basic LCSC parts
    assert "DFM-003" in rule_ids  # 3mil track + silkscreen on pad

    report = ReviewReport(
        project_name=graph.project_name,
        project_path=graph.project_path,
        component_count=len(graph.components),
        net_count=len(graph.nets),
        findings=findings,
    )
    md = render_markdown(report)
    html_doc = render_html(report)
    assert "DFM-001" in md
    assert "DFM-002" in html_doc
    assert report.error_count >= 1
    assert any(f.severity == Severity.WARN for f in findings)


def test_real_v4_symbol_wire_line_and_no_trailing_newline(tmp_path: Path) -> None:
    """Verify V4.1.123 SYMBOL+DRAWING filtering, WIRE+LINE lineGroup nets, and append without trailing newline."""
    proj = tmp_path / "real_v4_proj"
    sch_dir = proj / "sch" / "Schematic1"
    sch_dir.mkdir(parents=True)
    esch = sch_dir / "P1.esch2"
    # Deliberately omit trailing newline on the last line
    esch.write_text(
        '{"type":"DOCHEAD","ticket":1}||{"docType":"SYMBOL","uuid":"sym_frame"}|\n'
        '{"type":"META","ticket":2,"id":"META"}||{"title":"Drawing-Symbol_A4","docType":20}|\n'
        '{"type":"DOCHEAD","ticket":3}||{"docType":"SYMBOL","uuid":"sym_res"}|\n'
        '{"type":"META","ticket":4,"id":"META"}||{"title":"R_0603","docType":2}|\n'
        '{"type":"PIN","ticket":5,"id":"p1"}||{"x":-20,"y":0,"length":10,"rotation":0}|\n'
        '{"type":"ATTR","ticket":6,"id":"p1n"}||{"parentId":"p1","key":"Pin Number","value":"1"}|\n'
        '{"type":"PIN","ticket":7,"id":"p2"}||{"x":20,"y":0,"length":10,"rotation":180}|\n'
        '{"type":"ATTR","ticket":8,"id":"p2n"}||{"parentId":"p2","key":"Pin Number","value":"2"}|\n'
        '{"type":"DOCHEAD","ticket":9}||{"docType":"SCH_PAGE","uuid":"page1"}|\n'
        '{"type":"COMPONENT","ticket":10,"id":"c_frame"}||{"x":0,"y":0,"rotation":0,"attrs":{"DeviceName":"{\\"name\\":\\"Drawing-Symbol_A4\\"}"}}|\n'
        '{"type":"ATTR","ticket":11,"id":"a_frame_sym"}||{"parentId":"c_frame","key":"Symbol","value":"sym_frame"}|\n'
        '{"type":"COMPONENT","ticket":12,"id":"c_r1"}||{"x":700,"y":400,"rotation":0}|\n'
        '{"type":"ATTR","ticket":13,"id":"a_r1_sym"}||{"parentId":"c_r1","key":"Symbol","value":"sym_res"}|\n'
        '{"type":"ATTR","ticket":14,"id":"a_r1_des"}||{"parentId":"c_r1","key":"Designator","value":"R1"}|\n'
        '{"type":"ATTR","ticket":15,"id":"a_r1_val"}||{"parentId":"c_r1","key":"Value","value":"1kΩ"}|\n'
        '{"type":"ATTR","ticket":16,"id":"a_r1_lcsc"}||{"parentId":"c_r1","key":"Supplier Part","value":"C309081"}|\n'
        '{"type":"WIRE","ticket":17,"id":"w1"}||{"zIndex":7}|\n'
        '{"type":"LINE","ticket":18,"id":"l1"}||{"startX":680,"startY":400,"endX":600,"endY":400,"lineGroup":"w1"}|\n'
        '{"type":"ATTR","ticket":19,"id":"w1_net"}||{"parentId":"w1","key":"NET","value":"GND"}|',
        encoding="utf-8",
    )

    graph = parse_project(proj)
    # Drawing frame must be excluded; only R1 remains
    assert [c.designator for c in graph.components] == ["R1"]
    assert "GND" in graph.nets
    assert graph.nets["GND"].is_ground is True

    # Appending an update when file lacks trailing newline must preserve clean parsing
    append_attr_update(esch, graph.components[0], "Supplier Part", "C21190")
    graph2 = parse_project(proj)
    assert graph2.components[0].lcsc_part == "C21190"
    assert run_all_rules(graph2) == []


def test_mcp_server_jsonrpc_dispatch() -> None:
    """Verify stdio MCP server initialize, tools/list, and tools/call dispatch."""
    from lceda_review.mcp_server import dispatch_rpc_message

    init_resp = dispatch_rpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp is not None
    assert init_resp["result"]["serverInfo"]["name"] == "lceda-review-agent"

    list_resp = dispatch_rpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert list_resp is not None
    tool_names = {t["name"] for t in list_resp["result"]["tools"]}
    assert {"lceda_doctor", "lceda_review_project", "lceda_highlight_components", "lceda_fix_project"} <= tool_names

    call_resp = dispatch_rpc_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "lceda_review_project",
                "arguments": {"project_path": str(EXAMPLES_DIR / "case2_usbc_buck"), "use_ai": False},
            },
        }
    )
    assert call_resp is not None
    assert call_resp["result"]["isError"] is False
    assert "PWR-002" in call_resp["result"]["content"][0]["text"]


def test_web_ui_api_endpoints() -> None:
    """Verify local Web Workbench status and review API helpers."""
    from lceda_review.web_ui import api_review_project, discover_projects

    projects = discover_projects()
    names = {p["name"] for p in projects}
    assert {"case1_mcu_minsys", "case2_usbc_buck", "case3_smt_dfm"} <= names

    res = api_review_project(str(EXAMPLES_DIR / "case2_usbc_buck"), use_ai=False)
    assert res["error_count"] >= 2
    assert res["fixable_count"] >= 2
