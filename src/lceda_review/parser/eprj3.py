"""Parser & safe log writer for JLCEDA Pro .eprj3 (and .epro2) V3 format."""

from __future__ import annotations

import json
import math
import re
import tempfile
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from lceda_review.models import (
    CircuitGraph,
    Component,
    EprjDocument,
    EprjRecord,
    Net,
    PcbSummary,
    PinRef,
)

POWER_NET_PATTERNS = re.compile(
    r"^(?:VCC|VDD|VBUS|VIN|VBAT|VOUT|AVCC|AVDD|DVDD|3V3|3\.3V|5V|12V|24V|1V8|1\.8V|\+\d+(?:\.\d+)?V.*|PWR.*)$",
    re.IGNORECASE,
)
GROUND_NET_PATTERNS = re.compile(
    r"^(?:GND|AGND|DGND|PGND|VSS|AVSS|DVSS|EARTH|COM|0V)$",
    re.IGNORECASE,
)


def _parse_v3_line(line: str, line_no: int, file_path: str) -> EprjRecord | None:
    """Parse one `outer||inner|` record line from a V3 log document."""
    stripped = line.strip()
    if not stripped or "||" not in stripped:
        return None
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    parts = stripped.split("||", 1)
    if len(parts) != 2:
        return None

    outer_raw, inner_raw = parts[0].strip(), parts[1].strip()
    try:
        outer = json.loads(outer_raw)
    except json.JSONDecodeError:
        return None

    if inner_raw == '""' or inner_raw == "":
        payload: dict[str, Any] | str = ""
    else:
        try:
            payload = json.loads(inner_raw)
        except json.JSONDecodeError:
            payload = inner_raw

    return EprjRecord(
        rec_type=str(outer.get("type", "")),
        rec_id=str(outer["id"]) if "id" in outer and outer["id"] is not None else None,
        ticket=int(outer.get("ticket", 0) or 0),
        payload=payload,
        line_no=line_no,
        file_path=file_path,
    )


def parse_log_file(path: Path) -> list[EprjDocument]:
    """Parse a single V3 log file (.esch2/.epcb2/.esym/...) into merged documents."""
    text = path.read_text(encoding="utf-8", errors="replace")
    docs: list[EprjDocument] = []
    current_doc: EprjDocument | None = None
    # Per-document map: (rec_type, rec_id_or_line) -> EprjRecord with highest ticket
    merged_maps: list[dict[tuple[str, str], EprjRecord]] = []

    for idx, line in enumerate(text.splitlines(), start=1):
        rec = _parse_v3_line(line, idx, str(path))
        if rec is None:
            continue

        if rec.rec_type in ("DOCHEAD", "DOCTYPE"):
            payload = rec.payload if isinstance(rec.payload, dict) else {}
            doc_type = str(payload.get("docType") or payload.get("type") or "UNKNOWN")
            doc_id = str(payload.get("uuid") or payload.get("id") or "")
            current_doc = EprjDocument(
                doc_type=doc_type,
                doc_id=doc_id,
                file_path=str(path),
                max_ticket=rec.ticket,
            )
            docs.append(current_doc)
            merged_maps.append({})
            continue

        if current_doc is None:
            current_doc = EprjDocument(
                doc_type="UNKNOWN",
                file_path=str(path),
                max_ticket=rec.ticket,
            )
            docs.append(current_doc)
            merged_maps.append({})

        if rec.ticket > current_doc.max_ticket:
            current_doc.max_ticket = rec.ticket

        key = (rec.rec_type, rec.rec_id if rec.rec_id is not None else f"__line_{idx}")
        doc_map = merged_maps[-1]
        existing = doc_map.get(key)
        if existing is None or rec.ticket >= existing.ticket:
            doc_map[key] = rec

    for doc, doc_map in zip(docs, merged_maps):
        alive: list[EprjRecord] = []
        for rec in doc_map.values():
            if rec.is_deleted:
                continue
            if rec.rec_type == "META" and isinstance(rec.payload, dict):
                doc.title = str(rec.payload.get("title") or rec.payload.get("name") or doc.title)
            alive.append(rec)
        doc.records = alive

    return docs


def _safe_json_loads(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw
    return raw


def _extract_attr_map(records: list[EprjRecord]) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    """Group ATTR records by parentId -> {key: value} and {key: attr_record_id}."""
    attrs_by_parent: dict[str, dict[str, str]] = defaultdict(dict)
    attr_ids_by_parent: dict[str, dict[str, str]] = defaultdict(dict)
    for rec in records:
        if rec.rec_type != "ATTR" or not isinstance(rec.payload, dict):
            continue
        parent_id = str(rec.payload.get("parentId") or "")
        key = str(rec.payload.get("key") or "")
        val = rec.payload.get("value")
        if parent_id and key:
            attrs_by_parent[parent_id][key] = "" if val is None else str(val)
            if rec.rec_id:
                attr_ids_by_parent[parent_id][key] = rec.rec_id
    return attrs_by_parent, attr_ids_by_parent


def _extract_symbol_metadata(
    docs: list[EprjDocument],
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, int]]:
    """Extract local pin definitions and SYMBOL META.docType per SYMBOL doc_id."""
    symbol_pins: dict[str, list[dict[str, Any]]] = {}
    symbol_doc_types: dict[str, int] = {}
    for doc in docs:
        if doc.doc_type != "SYMBOL":
            continue
        attrs_by_parent, _ = _extract_attr_map(doc.records)
        pins: list[dict[str, Any]] = []
        meta_doc_type = 2  # ELIB_SymbolType.COMPONENT default
        for rec in doc.records:
            if rec.rec_type == "META" and isinstance(rec.payload, dict):
                dt = rec.payload.get("docType")
                if isinstance(dt, int):
                    meta_doc_type = dt
            elif rec.rec_type == "PIN" and isinstance(rec.payload, dict):
                pin_id = rec.rec_id or ""
                p_attrs = attrs_by_parent.get(pin_id, {})
                pins.append(
                    {
                        "id": pin_id,
                        "x": float(rec.payload.get("x", 0.0)),
                        "y": float(rec.payload.get("y", 0.0)),
                        "number": p_attrs.get("Pin Number") or p_attrs.get("number") or str(rec.payload.get("number", "")),
                        "name": p_attrs.get("Pin Name") or p_attrs.get("name") or str(rec.payload.get("name", "")),
                    }
                )
        if doc.doc_id:
            symbol_pins[doc.doc_id] = pins
            symbol_doc_types[doc.doc_id] = meta_doc_type
        if doc.title:
            symbol_pins[doc.title] = pins
            symbol_doc_types[doc.title] = meta_doc_type
    return symbol_pins, symbol_doc_types


def _transform_point(px: float, py: float, cx: float, cy: float, rot_deg: float, mirror: bool = False) -> tuple[float, float]:
    """Transform a symbol-local pin coordinate into sheet coordinates."""
    if mirror:
        px = -px
    rad = math.radians(rot_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    rx = px * cos_a - py * sin_a
    ry = px * sin_a + py * cos_a
    return round(cx + rx, 2), round(cy + ry, 2)


def _point_key(x: float, y: float) -> tuple[int, int]:
    """Snap coordinates to 1-unit grid for robust geometric net connectivity."""
    return (int(round(x)), int(round(y)))


class _UnionFind:
    def __init__(self) -> None:
        self.parent: dict[Any, Any] = {}

    def find(self, x: Any) -> Any:
        if x not in self.parent:
            self.parent[x] = x
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: Any, b: Any) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _extract_schematic_data(
    sch_doc: EprjDocument,
    symbol_pins: dict[str, list[dict[str, Any]]],
    symbol_doc_types: dict[str, int] | None = None,
) -> tuple[list[Component], dict[str, Net]]:
    """Extract components and connectivity nets from one SCH_PAGE document."""
    sym_types = symbol_doc_types or {}
    attrs_by_parent, attr_ids_by_parent = _extract_attr_map(sch_doc.records)
    components: list[Component] = []
    uf = _UnionFind()

    # Track point -> pin refs and point -> explicit net names
    point_pins: dict[tuple[int, int], list[PinRef]] = defaultdict(list)
    point_net_names: dict[tuple[int, int], set[str]] = defaultdict(set)
    # Direct net bindings declared in PIN_NET / NET_BINDING records (if present)
    explicit_pin_nets: list[tuple[str, PinRef]] = []
    # Map WIRE group id -> explicit net name (from WIRE's ATTR, e.g. key='NET' or 'Net')
    wire_group_nets: dict[str, str] = {}
    for rec in sch_doc.records:
        if rec.rec_type == "WIRE" and rec.rec_id:
            w_attrs = attrs_by_parent.get(rec.rec_id, {})
            wnet = w_attrs.get("NET") or w_attrs.get("Net") or w_attrs.get("net")
            if wnet:
                wire_group_nets[rec.rec_id] = str(wnet).strip()

    for rec in sch_doc.records:
        if rec.rec_type == "COMPONENT" and isinstance(rec.payload, dict):
            comp_id = rec.rec_id or f"comp_{rec.line_no}"
            c_attrs = dict(attrs_by_parent.get(comp_id, {}))
            c_attr_ids = dict(attr_ids_by_parent.get(comp_id, {}))

            # Merge inline attrs from TMSchComponent.attrs (keys may be JSON-encoded strings)
            inline_attrs = rec.payload.get("attrs")
            if isinstance(inline_attrs, dict):
                for k, v in inline_attrs.items():
                    decoded = _safe_json_loads(v)
                    if isinstance(decoded, dict):
                        val_str = str(decoded.get("name") or decoded.get("value") or decoded.get("uuid") or "")
                    else:
                        val_str = str(decoded)
                    if k not in c_attrs and val_str:
                        c_attrs[k] = val_str

            designator = (
                c_attrs.get("Designator")
                or c_attrs.get("designator")
                or str(rec.payload.get("designator") or comp_id)
            )
            value = (
                c_attrs.get("Value")
                or c_attrs.get("value")
                or c_attrs.get("Name")
                or c_attrs.get("DeviceName")
                or ""
            )
            device_name = c_attrs.get("DeviceName") or c_attrs.get("Device") or c_attrs.get("Name") or value
            footprint = c_attrs.get("FootprintName") or c_attrs.get("Footprint") or ""
            lcsc_part = (
                c_attrs.get("Supplier Part")
                or c_attrs.get("LCSC Part")
                or c_attrs.get("LCSC")
                or c_attrs.get("SupplierPart")
                or ""
            )
            manufacturer = c_attrs.get("Manufacturer") or c_attrs.get("Manufacturer Part") or ""
            bom_raw = c_attrs.get("Add into BOM", "yes").strip().lower()
            bom_included = bom_raw not in ("no", "false", "0")

            cx = float(rec.payload.get("x", 0.0))
            cy = float(rec.payload.get("y", 0.0))
            rot = float(rec.payload.get("rotation", 0.0))
            mirror = bool(rec.payload.get("isMirror", False))

            comp = Component(
                primitive_id=comp_id,
                designator=designator,
                value=value,
                device_name=device_name,
                footprint=footprint,
                lcsc_part=lcsc_part,
                manufacturer=manufacturer,
                bom_included=bom_included,
                x=cx,
                y=cy,
                rotation=rot,
                sheet_file=sch_doc.file_path,
                attrs=c_attrs,
                attr_ids=c_attr_ids,
            )

            # Resolve pins either from inline payload.pins or linked SYMBOL document
            sym_ref = c_attrs.get("Symbol") or c_attrs.get("SymbolName") or str(rec.payload.get("symbolUuid") or "")
            raw_pins = rec.payload.get("pins")
            if isinstance(raw_pins, list):
                for p in raw_pins:
                    if not isinstance(p, dict):
                        continue
                    px = float(p.get("x", cx))
                    py = float(p.get("y", cy))
                    pnum = str(p.get("number", ""))
                    pname = str(p.get("name", ""))
                    pref = PinRef(designator=designator, pin_number=pnum, pin_name=pname, x=px, y=py)
                    comp.pins[pnum or pname] = pref
                    if p.get("net"):
                        explicit_pin_nets.append((str(p["net"]), pref))
                    else:
                        pt = _point_key(px, py)
                        uf.find(pt)
                        point_pins[pt].append(pref)
            elif sym_ref in symbol_pins:
                for p in symbol_pins[sym_ref]:
                    gx, gy = _transform_point(p["x"], p["y"], cx, cy, rot, mirror)
                    pref = PinRef(
                        designator=designator,
                        pin_number=str(p["number"]),
                        pin_name=str(p["name"]),
                        x=gx,
                        y=gy,
                    )
                    comp.pins[str(p["number"]) or str(p["name"])] = pref
                    pt = _point_key(gx, gy)
                    uf.find(pt)
                    point_pins[pt].append(pref)

            # Handle NetFlag / PowerPort / Drawing components (docType 18=NET_FLAG, 19=NET_PORT, 20=DRAWING, 21=NON_ELECTRICAL)
            sym_dt = sym_types.get(sym_ref, 2)
            net_attr = c_attrs.get("NET") or c_attrs.get("Net") or c_attrs.get("net")
            if sym_dt in (18, 19) and not net_attr:
                net_attr = c_attrs.get("Name") or value or device_name
            if net_attr:
                pt = _point_key(cx, cy)
                uf.find(pt)
                point_net_names[pt].add(net_attr)
                for pref in comp.pins.values():
                    if pref.x is not None and pref.y is not None:
                        ppt = _point_key(pref.x, pref.y)
                        uf.union(pt, ppt)
                        point_net_names[ppt].add(net_attr)

            # Skip Drawing frames (20), Non-electrical (21), and NetFlags (18/19) from BOM components
            is_non_component = (
                sym_dt in (18, 19, 20, 21)
                or device_name.startswith("Drawing-Symbol")
                or (net_attr and designator.startswith(("GND", "VCC", "NETFLAG", comp_id)))
            )
            if not is_non_component:
                components.append(comp)

        elif rec.rec_type in ("WIRE", "LINE") and isinstance(rec.payload, dict):
            # Support JLCEDA V3 LINE (`startX, startY, endX, endY, lineGroup`), `points`, `line`, and `x1,y1,x2,y2`
            wire_pts: list[tuple[int, int]] = []
            if all(k in rec.payload for k in ("startX", "startY", "endX", "endY")):
                wire_pts.append(_point_key(float(rec.payload["startX"]), float(rec.payload["startY"])))
                wire_pts.append(_point_key(float(rec.payload["endX"]), float(rec.payload["endY"])))
            elif isinstance(rec.payload.get("points"), list):
                for pt_raw in rec.payload["points"]:
                    if isinstance(pt_raw, (list, tuple)) and len(pt_raw) >= 2:
                        wire_pts.append(_point_key(float(pt_raw[0]), float(pt_raw[1])))
            elif isinstance(rec.payload.get("line"), list):
                line_data = rec.payload["line"]
                if line_data and isinstance(line_data[0], (int, float)):
                    for i in range(0, len(line_data) - 1, 2):
                        wire_pts.append(_point_key(float(line_data[i]), float(line_data[i + 1])))
                else:
                    for seg in line_data:
                        if isinstance(seg, list) and len(seg) >= 2:
                            for i in range(0, len(seg) - 1, 2):
                                wire_pts.append(_point_key(float(seg[i]), float(seg[i + 1])))
            elif all(k in rec.payload for k in ("x1", "y1", "x2", "y2")):
                wire_pts.append(_point_key(float(rec.payload["x1"]), float(rec.payload["y1"])))
                wire_pts.append(_point_key(float(rec.payload["x2"]), float(rec.payload["y2"])))

            if wire_pts:
                for p in wire_pts:
                    uf.find(p)
                for a, b in zip(wire_pts, wire_pts[1:]):
                    uf.union(a, b)
                wire_id = rec.rec_id or ""
                line_group = str(rec.payload.get("lineGroup") or "")
                w_attrs = attrs_by_parent.get(wire_id, {})
                wnet = (
                    w_attrs.get("NET")
                    or w_attrs.get("Net")
                    or w_attrs.get("net")
                    or rec.payload.get("net")
                    or wire_group_nets.get(line_group)
                )
                if wnet:
                    point_net_names[wire_pts[0]].add(str(wnet))

        elif rec.rec_type in ("NETLABEL", "NETFLAG", "PORT") and isinstance(rec.payload, dict):
            nx = float(rec.payload.get("x", 0.0))
            ny = float(rec.payload.get("y", 0.0))
            rid = rec.rec_id or ""
            n_attrs = attrs_by_parent.get(rid, {})
            net_name = str(
                rec.payload.get("net")
                or rec.payload.get("name")
                or n_attrs.get("Net")
                or n_attrs.get("Name")
                or ""
            ).strip()
            if net_name:
                pt = _point_key(nx, ny)
                uf.find(pt)
                point_net_names[pt].add(net_name)

    # Group connected components by UnionFind root, then merge groups sharing the same explicit net name
    root_pins: dict[Any, list[PinRef]] = defaultdict(list)
    root_names: dict[Any, set[str]] = defaultdict(set)

    for pt, prefs in point_pins.items():
        r = uf.find(pt)
        root_pins[r].extend(prefs)
    for pt, names in point_net_names.items():
        r = uf.find(pt)
        root_names[r].update(names)

    nets: dict[str, Net] = {}
    auto_idx = 1

    def _add_to_net(name: str, pins: list[PinRef]) -> None:
        if name not in nets:
            nets[name] = Net(
                name=name,
                is_power=bool(POWER_NET_PATTERNS.match(name)),
                is_ground=bool(GROUND_NET_PATTERNS.match(name)),
                sheet_file=sch_doc.file_path,
            )
        existing_keys = {(p.designator, p.pin_number, p.pin_name) for p in nets[name].pins}
        for p in pins:
            k = (p.designator, p.pin_number, p.pin_name)
            if k not in existing_keys:
                nets[name].pins.append(p)
                existing_keys.add(k)

    for root, pins in root_pins.items():
        names = sorted(root_names.get(root, set()))
        if names:
            net_name = names[0]
        elif len(pins) >= 2:
            net_name = f"NET_AUTO_{auto_idx}"
            auto_idx += 1
        else:
            # Isolated single pin with no wire/net label is unconnected
            continue
        _add_to_net(net_name, pins)

    for net_name, pref in explicit_pin_nets:
        _add_to_net(net_name, [pref])

    return components, nets


def _extract_pcb_summary(pcb_docs: list[EprjDocument]) -> PcbSummary:
    """Extract board dimensions, track width, and silkscreen-pad overlaps from PCB docs."""
    if not pcb_docs:
        return PcbSummary(has_pcb=False)

    min_x = min_y = float("inf")
    max_x = max_y = float("-inf")
    comp_count = 0
    min_track_mil: float | None = None
    pads: list[tuple[float, float, float, float, str]] = []
    silks: list[tuple[float, float, float, float, str]] = []
    layers_seen: set[int] = set()

    for doc in pcb_docs:
        for rec in doc.records:
            if not isinstance(rec.payload, dict):
                continue
            p = rec.payload
            if rec.rec_type == "COMPONENT":
                comp_count += 1
            elif rec.rec_type in ("BOARD_OUTLINE", "OUTLINE", "POLY"):
                layer = p.get("layer")
                if rec.rec_type == "POLY" and layer not in (11, "BOARD_OUTLINE", "BoardOutLine"):
                    continue
                pts = p.get("points") or []
                for pt in pts:
                    if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                        x, y = float(pt[0]), float(pt[1])
                        min_x, max_x = min(min_x, x), max(max_x, x)
                        min_y, max_y = min(min_y, y), max(max_y, y)
            elif rec.rec_type == "TRACK":
                w = p.get("width")
                if isinstance(w, (int, float)) and w > 0:
                    min_track_mil = w if min_track_mil is None else min(min_track_mil, float(w))
                if isinstance(p.get("layer"), int):
                    layers_seen.add(int(p["layer"]))
            elif rec.rec_type == "PAD":
                x = float(p.get("x", 0.0))
                y = float(p.get("y", 0.0))
                w = float(p.get("width", 40.0))
                h = float(p.get("height", 40.0))
                pads.append((x - w / 2, y - h / 2, x + w / 2, y + h / 2, rec.rec_id or ""))
            elif rec.rec_type in ("TEXT", "ATTR"):
                layer = p.get("layer")
                if layer in (3, 4, "TOP_SILKSCREEN", "BOTTOM_SILKSCREEN", "TopSilkLayer", "BottomSilkLayer"):
                    x = float(p.get("x", 0.0))
                    y = float(p.get("y", 0.0))
                    text_val = str(p.get("value") or p.get("text") or "")
                    if text_val:
                        font_h = float(p.get("fontSize", 40.0))
                        font_w = max(font_h * 0.6 * len(text_val), 30.0)
                        silks.append((x, y, x + font_w, y + font_h, text_val))

    overlaps: list[dict[str, Any]] = []
    for sx1, sy1, sx2, sy2, label in silks:
        for px1, py1, px2, py2, pad_id in pads:
            if sx1 < px2 and sx2 > px1 and sy1 < py2 and sy2 > py1:
                overlaps.append({"silkscreen": label, "pad_id": pad_id})
                break

    width_mm = round((max_x - min_x) * 0.0254, 2) if min_x < max_x else None
    height_mm = round((max_y - min_y) * 0.0254, 2) if min_y < max_y else None
    layer_count = 4 if any(l in layers_seen for l in (15, 16, 17, 18)) else 2

    return PcbSummary(
        has_pcb=True,
        board_width_mm=width_mm,
        board_height_mm=height_mm,
        layer_count=layer_count,
        component_count=comp_count,
        silkscreen_pad_overlaps=overlaps,
        min_track_width_mil=min_track_mil,
    )


def parse_project(project_path: str | Path) -> CircuitGraph:
    """Parse an .eprj3 folder (or .epro2 archive) into a unified CircuitGraph."""
    path = Path(project_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"Project path not found: {path}")

    if path.is_file() and path.suffix.lower() in (".epro2", ".zip"):
        with tempfile.TemporaryDirectory(prefix="lceda_epro2_") as tmpdir:
            with zipfile.ZipFile(path, "r") as zf:
                zf.extractall(tmpdir)
            graph = parse_project(Path(tmpdir))
            graph.project_name = path.stem
            graph.project_path = str(path)
            return graph

    root_dir = path if path.is_dir() else path.parent
    project_name = root_dir.name

    # Discover all V3 log files in the .eprj3 directory
    log_extensions = {".esch2", ".epcb2", ".esym", ".efoo", ".edev", ".eprj3", ".epan2"}
    log_files = sorted(
        p for p in root_dir.rglob("*") if p.is_file() and p.suffix.lower() in log_extensions
    )

    all_docs: list[EprjDocument] = []
    warnings: list[str] = []
    for lf in log_files:
        try:
            all_docs.extend(parse_log_file(lf))
        except Exception as exc:  # pragma: no cover
            warnings.append(f"Failed to parse {lf.name}: {exc}")

    symbol_pins, symbol_doc_types = _extract_symbol_metadata(all_docs)
    sch_docs = [d for d in all_docs if d.doc_type == "SCH_PAGE"]
    pcb_docs = [d for d in all_docs if d.doc_type == "PCB"]

    all_components: list[Component] = []
    merged_nets: dict[str, Net] = {}
    sheet_files: list[str] = []

    for sdoc in sch_docs:
        sheet_files.append(sdoc.file_path)
        comps, nets = _extract_schematic_data(sdoc, symbol_pins, symbol_doc_types)
        all_components.extend(comps)
        for nname, net in nets.items():
            if nname not in merged_nets:
                merged_nets[nname] = net
            else:
                existing = {(p.designator, p.pin_number, p.pin_name) for p in merged_nets[nname].pins}
                for p in net.pins:
                    if (p.designator, p.pin_number, p.pin_name) not in existing:
                        merged_nets[nname].pins.append(p)

    power_rails = sorted(
        n.name for n in merged_nets.values() if n.is_power or n.is_ground
    )
    pcb_summary = _extract_pcb_summary(pcb_docs)

    return CircuitGraph(
        project_name=project_name,
        project_path=str(root_dir),
        components=all_components,
        nets=merged_nets,
        power_rails=power_rails,
        pcb=pcb_summary,
        sheet_files=sorted(set(sheet_files)),
        parse_warnings=warnings,
    )


def append_attr_update(
    sheet_file: str | Path,
    component: Component,
    attr_key: str,
    new_value: str,
) -> dict[str, Any]:
    """Append a V3 eventual-consistency ATTR update record to a schematic .esch2 file."""
    path = Path(sheet_file)
    docs = parse_log_file(path)
    max_ticket = max((d.max_ticket for d in docs), default=1)
    next_ticket = max_ticket + 1

    attr_id = component.attr_ids.get(attr_key)
    existing_payload: dict[str, Any] = {}
    if attr_id:
        for d in docs:
            for rec in d.records:
                if rec.rec_type == "ATTR" and rec.rec_id == attr_id and isinstance(rec.payload, dict):
                    existing_payload = dict(rec.payload)
                    break

    if not attr_id:
        attr_id = f"{component.primitive_id}_{attr_key.lower().replace(' ', '_')}"

    payload = {
        "parentId": component.primitive_id,
        "key": attr_key,
        "value": new_value,
        "zIndex": existing_payload.get("zIndex", 10),
        "x": existing_payload.get("x", component.x),
        "y": existing_payload.get("y", component.y + 10),
        "rotation": existing_payload.get("rotation", 0),
        "showKey": existing_payload.get("showKey", 0),
        "showValue": existing_payload.get("showValue", 1),
    }
    if existing_payload:
        merged = dict(existing_payload)
        merged["value"] = new_value
        payload = merged

    outer = {"type": "ATTR", "id": attr_id, "ticket": next_ticket}
    line = f"{json.dumps(outer, ensure_ascii=False, separators=(',', ':'))}||{json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}|\n"
    raw_bytes = path.read_bytes() if path.exists() else b""
    prefix = "\n" if raw_bytes and not raw_bytes.endswith(b"\n") else ""
    with path.open("a", encoding="utf-8") as fh:
        fh.write(prefix + line)

    return {"file": str(path), "attr_id": attr_id, "ticket": next_ticket, "key": attr_key, "value": new_value}


def append_review_note(
    sheet_file: str | Path,
    note_id: str,
    text: str,
    x: float,
    y: float,
) -> dict[str, Any]:
    """Append a non-intrusive TEXT review annotation into a schematic .esch2 file."""
    path = Path(sheet_file)
    docs = parse_log_file(path)
    next_ticket = max((d.max_ticket for d in docs), default=1) + 1

    outer = {"type": "TEXT", "id": note_id, "ticket": next_ticket}
    payload = {
        "x": x,
        "y": y,
        "rotation": 0,
        "text": text,
        "color": "#FF3B30",
        "fontSize": 10,
        "zIndex": 999,
    }
    line = f"{json.dumps(outer, ensure_ascii=False, separators=(',', ':'))}||{json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}|\n"
    raw_bytes = path.read_bytes() if path.exists() else b""
    prefix = "\n" if raw_bytes and not raw_bytes.endswith(b"\n") else ""
    with path.open("a", encoding="utf-8") as fh:
        fh.write(prefix + line)

    return {"file": str(path), "note_id": note_id, "ticket": next_ticket}
