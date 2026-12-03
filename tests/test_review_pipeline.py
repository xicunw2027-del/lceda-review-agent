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
