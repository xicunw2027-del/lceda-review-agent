"""Core data models for .eprj3 parsing, circuit graph representation, and review findings."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class Severity(str, Enum):
    ERROR = "ERROR"
    WARN = "WARN"
    INFO = "INFO"


class EprjRecord(BaseModel):
    """Single parsed line from a V3 log document (`outer||inner|`)."""

    rec_type: str
    rec_id: str | None = None
    ticket: int = 0
    payload: dict[str, Any] | str = Field(default_factory=dict)
    line_no: int = 0
    file_path: str = ""

    @property
    def is_deleted(self) -> bool:
        return self.payload == "" or self.rec_type == "DELETE_DOC"


class EprjDocument(BaseModel):
    """Logical document inside an .eprj3 file (starts with DOCHEAD/DOCTYPE)."""

    doc_type: str
    doc_id: str = ""
    title: str = ""
    file_path: str = ""
    max_ticket: int = 0
    records: list[EprjRecord] = Field(default_factory=list)


class PinRef(BaseModel):
    """A component pin connected to a net."""

    designator: str
    pin_number: str = ""
    pin_name: str = ""
    x: float | None = None
    y: float | None = None


class Component(BaseModel):
    """Normalized electronic component extracted from SCH_PAGE."""

    primitive_id: str
    designator: str
    value: str = ""
    device_name: str = ""
    footprint: str = ""
    lcsc_part: str = ""
    manufacturer: str = ""
    bom_included: bool = True
    x: float = 0.0
    y: float = 0.0
    rotation: float = 0.0
    sheet_file: str = ""
    attrs: dict[str, str] = Field(default_factory=dict)
    attr_ids: dict[str, str] = Field(default_factory=dict)
    pins: dict[str, PinRef] = Field(default_factory=dict)


class Net(BaseModel):
    """Electrical net connecting one or more component pins."""

    name: str
    pins: list[PinRef] = Field(default_factory=list)
    is_power: bool = False
    is_ground: bool = False
    sheet_file: str = ""


class PcbSummary(BaseModel):
    """High-level PCB geometry and DFM metrics extracted from .epcb2."""

    has_pcb: bool = False
    board_width_mm: float | None = None
    board_height_mm: float | None = None
    layer_count: int = 2
    component_count: int = 0
    silkscreen_pad_overlaps: list[dict[str, Any]] = Field(default_factory=list)
    min_track_width_mil: float | None = None


class CircuitGraph(BaseModel):
    """Complete structured circuit model used by rules and AI agents."""

    project_name: str
    project_path: str
    components: list[Component] = Field(default_factory=list)
    nets: dict[str, Net] = Field(default_factory=dict)
    power_rails: list[str] = Field(default_factory=list)
    pcb: PcbSummary = Field(default_factory=PcbSummary)
    sheet_files: list[str] = Field(default_factory=list)
    parse_warnings: list[str] = Field(default_factory=list)

    def component_by_designator(self, designator: str) -> Component | None:
        target = designator.strip().upper()
        for comp in self.components:
            if comp.designator.strip().upper() == target:
                return comp
        return None

    def nets_for_component(self, designator: str) -> dict[str, list[PinRef]]:
        """Return {net_name: [PinRef, ...]} for all nets connected to a component."""
        target = designator.strip().upper()
        result: dict[str, list[PinRef]] = {}
        for net_name, net in self.nets.items():
            matched = [p for p in net.pins if p.designator.strip().upper() == target]
            if matched:
                result[net_name] = matched
        return result


class FixAction(BaseModel):
    """Machine-executable fix description for safe auto-patching."""

    action_type: str  # "update_attr" | "add_note"
    sheet_file: str
    target_designator: str
    attr_key: str = ""
    old_value: str = ""
    new_value: str = ""
    description: str = ""


class ReviewFinding(BaseModel):
    """Single issue reported by a deterministic rule, LLM agent, or EDA DRC."""

    id: str
    rule_id: str
    severity: Severity
    category: str
    title: str
    description: str
    designators: list[str] = Field(default_factory=list)
    nets: list[str] = Field(default_factory=list)
    suggestion: str = ""
    auto_fixable: bool = False
    fix_action: FixAction | None = None
    source: str = "rule"  # "rule" | "llm" | "drc"


class ReviewReport(BaseModel):
    """Full review output for a project."""

    project_name: str
    project_path: str
    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )
    cli_version: str = ""
    component_count: int = 0
    net_count: int = 0
    findings: list[ReviewFinding] = Field(default_factory=list)
    llm_summary: str = ""
    drc_checked: bool = False
    drc_ok: bool | None = None

    @property
    def error_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == Severity.ERROR)

    @property
    def warn_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == Severity.WARN)

    @property
    def info_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == Severity.INFO)
