"""Deterministic circuit logic and JLCEDA DFM/SMT review rules."""

from __future__ import annotations

import re
from typing import Callable

from lceda_review.models import (
    CircuitGraph,
    Component,
    FixAction,
    ReviewFinding,
    Severity,
)

# Known DCDC converters and their feedback reference voltage Vref (Volts)
DCDC_VREF_TABLE: dict[str, float] = {
    "SY8089": 0.6,
    "SY8088": 0.6,
    "ETA3410": 0.6,
    "MT3608": 0.6,
    "TPS54331": 0.8,
    "TPS54302": 0.596,
    "TPS54560": 0.8,
    "MP1584": 0.8,
    "MP2359": 0.81,
    "MP2315": 0.8,
    "TPS5430": 1.221,
    "LM2596": 1.23,
    "XL4015": 1.25,
    "LM2576": 1.23,
}

# Common JLC SMT Basic Library (立创基础库) equivalents for standard 0603/0402 passives
JLC_BASIC_LIB: dict[tuple[str, str], tuple[str, str]] = {
    ("R", "10k"): ("C25804", "0603 10kΩ ±1% 立创基础库"),
    ("R", "4.7k"): ("C23162", "0603 4.7kΩ ±1% 立创基础库"),
    ("R", "5.1k"): ("C23186", "0603 5.1kΩ ±1% 立创基础库"),
    ("R", "1k"): ("C21190", "0603 1kΩ ±1% 立创基础库"),
    ("R", "100k"): ("C25803", "0603 100kΩ ±1% 立创基础库"),
    ("C", "100nF"): ("C14663", "0603 100nF 50V X7R 立创基础库"),
    ("C", "10uF"): ("C19702", "0805 10uF 25V X5R 立创基础库"),
    ("C", "1uF"): ("C15849", "0603 1uF 25V X7R 立创基础库"),
    ("C", "22uF"): ("C45783", "0805 22uF 10V X5R 立创基础库"),
}

JLC_BASIC_PART_SET: set[str] = {part for part, _ in JLC_BASIC_LIB.values()}

MCU_KEYWORDS = (
    "STM32",
    "ESP32",
    "RP2040",
    "CH32",
    "GD32",
    "ATMEGA",
    "NRF52",
    "MSP430",
    "AT32",
    "STC8",
    "STC32",
)


def parse_resistance_ohms(value: str) -> float | None:
    """Parse resistance strings like '10k', '5.1kΩ', '4K7', '100R', '1M' into ohms."""
    if not value:
        return None
    s = value.strip().upper().replace("Ω", "").replace("OHM", "").replace(" ", "")
    # Shorthand notation like 4K7, 5K1, 10R5, 1M2
    m_short = re.match(r"^(\d+)([RKM])(\d+)$", s)
    if m_short:
        base = float(f"{m_short.group(1)}.{m_short.group(3)}")
        mult = {"R": 1.0, "K": 1e3, "M": 1e6}[m_short.group(2)]
        return base * mult
    m = re.match(r"^(\d+(?:\.\d+)?)([RKM]?)$", s)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2)
    mult = {"": 1.0, "R": 1.0, "K": 1e3, "M": 1e6}[unit]
    return val * mult


def format_resistance(ohms: float) -> str:
    """Format ohms into a clean engineering string like '45.3k' or '5.1k'."""
    if ohms >= 1e6:
        return f"{ohms / 1e6:.2f}".rstrip("0").rstrip(".") + "M"
    if ohms >= 1e3:
        return f"{ohms / 1e3:.2f}".rstrip("0").rstrip(".") + "k"
    return f"{ohms:.1f}".rstrip("0").rstrip(".") + "R"


def parse_capacitance_nf(value: str) -> float | None:
    """Parse capacitance strings like '100nF', '0.1uF', '10u', '22pF' into nF."""
    if not value:
        return None
    s = value.strip().upper().replace("F", "").replace("Μ", "U").replace(" ", "")
    m = re.match(r"^(\d+(?:\.\d+)?)([PNU])$", s)
    if not m:
        return None
    val = float(m.group(1))
    mult = {"P": 1e-3, "N": 1.0, "U": 1e3}[m.group(2)]
    return val * mult


def parse_target_voltage(net_name: str) -> float | None:
    """Infer nominal voltage from a power net name like '+3V3', '5V', '12V', '1V8'."""
    s = net_name.strip().upper().lstrip("+")
    m_v = re.match(r"^(\d+)V(\d+)$", s)
    if m_v:
        return float(f"{m_v.group(1)}.{m_v.group(2)}")
    m_dec = re.match(r"^(\d+(?:\.\d+)?)V(?:_.*)?$", s)
    if m_dec:
        return float(m_dec.group(1))
    return None


def _is_resistor(comp: Component) -> bool:
    return comp.designator.strip().upper().startswith("R")


def _is_capacitor(comp: Component) -> bool:
    return comp.designator.strip().upper().startswith("C")


def _is_mcu(comp: Component) -> bool:
    text = f"{comp.device_name} {comp.value} {comp.manufacturer}".upper()
    return any(kw in text for kw in MCU_KEYWORDS)


def _is_usbc(comp: Component) -> bool:
    text = f"{comp.device_name} {comp.value} {comp.footprint}".upper()
    return any(kw in text for kw in ("TYPE-C", "USB-C", "USBC", "TYPEC", "USB_C"))


def _match_dcdc(comp: Component) -> tuple[str, float] | None:
    text = f"{comp.device_name} {comp.value} {comp.manufacturer}".upper()
    for chip, vref in DCDC_VREF_TABLE.items():
        if chip in text:
            return chip, vref
    return None


def _normalize_passive_key(comp: Component) -> tuple[str, str] | None:
    if _is_resistor(comp):
        ohms = parse_resistance_ohms(comp.value)
        if ohms is not None:
            for label, target in (("10k", 10e3), ("4.7k", 4.7e3), ("5.1k", 5.1e3), ("1k", 1e3), ("100k", 100e3)):
                if abs(ohms - target) / target < 0.01:
                    return ("R", label)
    elif _is_capacitor(comp):
        nf = parse_capacitance_nf(comp.value)
        if nf is not None:
            for label, target in (("100nF", 100.0), ("1uF", 1000.0), ("10uF", 10000.0), ("22uF", 22000.0)):
                if abs(nf - target) / target < 0.01:
                    return ("C", label)
    return None


def rule_mcu_decoupling(graph: CircuitGraph) -> list[ReviewFinding]:
    """PWR-001: Verify MCU power rails have decoupling capacitors to GND."""
    findings: list[ReviewFinding] = []
    # Pre-index decoupling capacitors (between a power net and a ground net)
    decoupled_rails: set[str] = set()
    for comp in graph.components:
        if not _is_capacitor(comp):
            continue
        nf = parse_capacitance_nf(comp.value)
        if nf is not None and nf < 10.0:  # <10nF is typically crystal load cap, not decoupling
            continue
        comp_nets = graph.nets_for_component(comp.designator)
        has_gnd = any(graph.nets[n].is_ground for n in comp_nets if n in graph.nets)
        if not has_gnd:
            continue
        for n in comp_nets:
            if n in graph.nets and graph.nets[n].is_power:
                decoupled_rails.add(n)

    for comp in graph.components:
        if not _is_mcu(comp):
            continue
        comp_nets = graph.nets_for_component(comp.designator)
        pwr_nets = [n for n in comp_nets if n in graph.nets and graph.nets[n].is_power]
        for pnet in pwr_nets:
            if pnet not in decoupled_rails:
                findings.append(
                    ReviewFinding(
                        id=f"PWR-001-{comp.designator}-{pnet}",
                        rule_id="PWR-001",
                        severity=Severity.ERROR,
                        category="电源完整性",
                        title=f"MCU {comp.designator} 电源轨 {pnet} 缺少去耦电容",
                        description=(
                            f"检测到主控芯片 {comp.designator} ({comp.value or comp.device_name}) "
                            f"连接到电源网络 {pnet}，但未发现接在 {pnet} 与 GND 之间的 100nF/1uF 去耦电容。"
                            "缺少去耦电容极易导致芯片复位异常、ADC 噪声增大或高速翻转掉电。"
                        ),
                        designators=[comp.designator],
                        nets=[pnet, "GND"],
                        suggestion=f"在 {comp.designator} 的每个 VDD/VCC 引脚就近放置 1 颗 100nF (0402/0603) 陶瓷电容到 GND，并在芯片旁补 1 颗 4.7uF–10uF 储能电容。",
                    )
                )
    return findings


def rule_dcdc_feedback_divider(graph: CircuitGraph) -> list[ReviewFinding]:
    """PWR-002: Verify DCDC converter FB resistor divider matches target output voltage."""
    findings: list[ReviewFinding] = []
    for comp in graph.components:
        matched = _match_dcdc(comp)
        if not matched:
            continue
        chip_name, vref = matched
        comp_nets = graph.nets_for_component(comp.designator)

        # Find FB net
        fb_net = None
        for nname, pins in comp_nets.items():
            if "FB" in nname.upper() or any("FB" in p.pin_name.upper() for p in pins):
                fb_net = nname
                break
        if not fb_net or fb_net not in graph.nets:
            continue

        # Locate resistors connected to FB net
        r_top: Component | None = None
        r_bot: Component | None = None
        vout_net: str | None = None

        fb_designators = {p.designator for p in graph.nets[fb_net].pins}
        for des in fb_designators:
            rc = graph.component_by_designator(des)
            if not rc or not _is_resistor(rc):
                continue
            r_nets = graph.nets_for_component(rc.designator)
            other_nets = [n for n in r_nets if n != fb_net]
            for on in other_nets:
                if on in graph.nets and graph.nets[on].is_ground:
                    r_bot = rc
                elif on in graph.nets and (graph.nets[on].is_power or "VOUT" in on.upper() or "OUT" in on.upper()):
                    r_top = rc
                    vout_net = on

        if not (r_top and r_bot and vout_net):
            continue

        r_top_val = parse_resistance_ohms(r_top.value)
        r_bot_val = parse_resistance_ohms(r_bot.value)
        target_v = parse_target_voltage(vout_net)
        if not (r_top_val and r_bot_val and target_v):
            continue

        actual_v = vref * (1.0 + r_top_val / r_bot_val)
        err_pct = abs(actual_v - target_v) / target_v * 100.0
        if err_pct > 8.0:
            ideal_r_top = r_bot_val * (target_v / vref - 1.0)
            ideal_str = format_resistance(ideal_r_top)
            findings.append(
                ReviewFinding(
                    id=f"PWR-002-{comp.designator}",
                    rule_id="PWR-002",
                    severity=Severity.ERROR,
                    category="电源计算",
                    title=f"DCDC {comp.designator} ({chip_name}) 反馈分压电阻算错：预计输出 {actual_v:.2f}V ≠ 目标 {target_v:.1f}V",
                    description=(
                        f"{chip_name} 参考电压 Vref={vref}V。当前上反馈电阻 {r_top.designator}={r_top.value}、"
                        f"下反馈电阻 {r_bot.designator}={r_bot.value}，按公式 Vout = Vref × (1 + Rtop/Rbot) "
                        f"计算得到实际输出约 {actual_v:.2f}V，与目标网络 {vout_net} ({target_v:.1f}V) 偏差 {err_pct:.1f}%，"
                        "存在烧毁后级芯片或无法启动的高风险！"
                    ),
                    designators=[comp.designator, r_top.designator, r_bot.designator],
                    nets=[vout_net, fb_net],
                    suggestion=f"保持 {r_bot.designator}={r_bot.value} 不变时，将上反馈电阻 {r_top.designator} 修改为约 {ideal_str}Ω。",
                    auto_fixable=True,
                    fix_action=FixAction(
                        action_type="update_attr",
                        sheet_file=r_top.sheet_file,
                        target_designator=r_top.designator,
                        attr_key="Value",
                        old_value=r_top.value,
                        new_value=ideal_str,
                        description=f"将 {r_top.designator} 阻值从 {r_top.value} 修正为 {ideal_str}，使 {vout_net} 输出对齐 {target_v:.1f}V",
                    ),
                )
            )
    return findings


def rule_usbc_cc_pulldown(graph: CircuitGraph) -> list[ReviewFinding]:
    """IF-001: Verify USB Type-C CC1/CC2 pins each have a 5.1kΩ pull-down resistor to GND."""
    findings: list[ReviewFinding] = []
    for comp in graph.components:
        if not _is_usbc(comp):
            continue
        comp_nets = graph.nets_for_component(comp.designator)
        cc_nets: dict[str, str] = {}
        for nname, pins in comp_nets.items():
            for p in pins:
                pname = p.pin_name.upper()
                if "CC1" in pname or "CC1" in nname.upper():
                    cc_nets["CC1"] = nname
                elif "CC2" in pname or "CC2" in nname.upper():
                    cc_nets["CC2"] = nname

        if not cc_nets:
            findings.append(
                ReviewFinding(
                    id=f"IF-001-{comp.designator}-MISSING",
                    rule_id="IF-001",
                    severity=Severity.ERROR,
                    category="接口规范",
                    title=f"USB-C 接口 {comp.designator} 未检测到 CC1/CC2 下拉电阻连接",
                    description=(
                        f"USB Type-C 器件 {comp.designator} 未连接到 CC1/CC2 下拉网络。"
                        "作为 UFP/受电设备时，若 CC1/CC2 悬空，使用 C-to-C 线连接 PD 充电头将完全无 5V 供电输出。"
                    ),
                    designators=[comp.designator],
                    nets=[],
                    suggestion="分别为 CC1 和 CC2 各接一颗独立的 5.1kΩ (±1%) 下拉电阻到 GND（切勿将 CC1 与 CC2 短接共用一颗电阻）。",
                )
            )
            continue

        # Check if CC1 and CC2 are mistakenly tied to the same net
        if "CC1" in cc_nets and "CC2" in cc_nets and cc_nets["CC1"] == cc_nets["CC2"]:
            findings.append(
                ReviewFinding(
                    id=f"IF-001-{comp.designator}-TIED",
                    rule_id="IF-001",
                    severity=Severity.ERROR,
                    category="接口规范",
                    title=f"USB-C 接口 {comp.designator} 的 CC1 与 CC2 错误短接在同一网络 {cc_nets['CC1']}",
                    description="CC1 与 CC2 短接共用下拉电阻会导致带 e-Marker 的 C-to-C 线缆无法正确识别方向并拒绝供电。",
                    designators=[comp.designator],
                    nets=[cc_nets["CC1"]],
                    suggestion="拆开 CC1 与 CC2，分别通过两颗独立的 5.1kΩ 电阻下拉至 GND。",
                )
            )

        for cc_pin, net_name in cc_nets.items():
            net = graph.nets.get(net_name)
            if not net:
                continue
            pulldown_r: Component | None = None
            for p in net.pins:
                rc = graph.component_by_designator(p.designator)
                if rc and _is_resistor(rc):
                    r_nets = graph.nets_for_component(rc.designator)
                    if any(graph.nets[n].is_ground for n in r_nets if n in graph.nets):
                        pulldown_r = rc
                        break

            if pulldown_r is None:
                findings.append(
                    ReviewFinding(
                        id=f"IF-001-{comp.designator}-{cc_pin}-NONE",
                        rule_id="IF-001",
                        severity=Severity.ERROR,
                        category="接口规范",
                        title=f"USB-C {comp.designator} 的 {cc_pin} ({net_name}) 缺少 5.1kΩ 下拉电阻",
                        description=f"网络 {net_name} 未找到下拉到 GND 的 5.1kΩ 电阻，C-to-C 供电协商将失败。",
                        designators=[comp.designator],
                        nets=[net_name],
                        suggestion=f"在 {net_name} 与 GND 之间添加一颗 5.1kΩ 电阻。",
                    )
                )
            else:
                ohms = parse_resistance_ohms(pulldown_r.value)
                if ohms is None or abs(ohms - 5100.0) / 5100.0 > 0.05:
                    findings.append(
                        ReviewFinding(
                            id=f"IF-001-{comp.designator}-{cc_pin}-VAL",
                            rule_id="IF-001",
                            severity=Severity.ERROR,
                            category="接口规范",
                            title=f"USB-C {comp.designator} {cc_pin} 下拉电阻 {pulldown_r.designator} 阻值错误（当前 {pulldown_r.value}，应为 5.1k）",
                            description=(
                                f"USB-C 规范要求 Rd 下拉电阻为 5.1kΩ (±10%)，当前 {pulldown_r.designator} 为 {pulldown_r.value}，"
                                "可能导致主机无法识别受电设备。"
                            ),
                            designators=[comp.designator, pulldown_r.designator],
                            nets=[net_name, "GND"],
                            suggestion=f"将 {pulldown_r.designator} 修改为 5.1kΩ（立创基础库 C23186）。",
                            auto_fixable=True,
                            fix_action=FixAction(
                                action_type="update_attr",
                                sheet_file=pulldown_r.sheet_file,
                                target_designator=pulldown_r.designator,
                                attr_key="Value",
                                old_value=pulldown_r.value,
                                new_value="5.1k",
                                description=f"将 USB-C {cc_pin} 下拉电阻 {pulldown_r.designator} 从 {pulldown_r.value} 修正为 5.1k",
                            ),
                        )
                    )
    return findings


def rule_i2c_pullups(graph: CircuitGraph) -> list[ReviewFinding]:
    """IF-002: Verify I2C SDA/SCL nets have pull-up resistors to a power rail."""
    findings: list[ReviewFinding] = []
    i2c_pat = re.compile(r"(?:^|[_-])(?:I2C\d*[_-]?)?(SDA|SCL)\d*$", re.IGNORECASE)

    for net_name, net in graph.nets.items():
        if not i2c_pat.search(net_name):
            continue
        has_pullup = False
        for p in net.pins:
            rc = graph.component_by_designator(p.designator)
            if not rc or not _is_resistor(rc):
                continue
            r_nets = graph.nets_for_component(rc.designator)
            if any(graph.nets[n].is_power for n in r_nets if n in graph.nets):
                ohms = parse_resistance_ohms(rc.value)
                if ohms is None or (1000.0 <= ohms <= 20000.0):
                    has_pullup = True
                    break
        if not has_pullup:
            connected_des = sorted({p.designator for p in net.pins})
            findings.append(
                ReviewFinding(
                    id=f"IF-002-{net_name}",
                    rule_id="IF-002",
                    severity=Severity.ERROR,
                    category="总线规范",
                    title=f"I2C 总线网络 {net_name} 缺少上拉电阻",
                    description=(
                        f"I2C 为开漏（Open-Drain）总线，网络 {net_name}（连接器件：{', '.join(connected_des)}）"
                        "未检测到上拉至电源轨的 2.2kΩ–10kΩ 电阻，通信将无法拉高电平或波形严重畸变。"
                    ),
                    designators=connected_des,
                    nets=[net_name],
                    suggestion=f"在 {net_name} 与逻辑电源（如 +3V3）之间增加一颗 4.7kΩ 上拉电阻（立创基础库 C23162）。",
                )
            )
    return findings


def rule_mcu_control_pins(graph: CircuitGraph) -> list[ReviewFinding]:
    """MCU-001: Check if critical MCU control pins (RESET/NRST/EN/BOOT0) are floating."""
    findings: list[ReviewFinding] = []
    ctrl_pat = re.compile(r"^(?:NRST|RST|RESET|EN|CHIP_PU|BOOT0)$", re.IGNORECASE)

    for comp in graph.components:
        if not _is_mcu(comp):
            continue
        comp_nets = graph.nets_for_component(comp.designator)
        pin_to_net: dict[str, str] = {}
        for nname, pins in comp_nets.items():
            for p in pins:
                pin_to_net[p.pin_name.upper()] = nname

        for pref in comp.pins.values():
            pname = pref.pin_name.upper()
            if not ctrl_pat.match(pname):
                continue
            net_name = pin_to_net.get(pname)
            is_floating = False
            if not net_name:
                is_floating = True
            else:
                net = graph.nets.get(net_name)
                if net and len({p.designator for p in net.pins}) <= 1:
                    is_floating = True
            if is_floating:
                findings.append(
                    ReviewFinding(
                        id=f"MCU-001-{comp.designator}-{pname}",
                        rule_id="MCU-001",
                        severity=Severity.WARN,
                        category="主控稳定性",
                        title=f"MCU {comp.designator} 关键控制引脚 {pname} 疑似悬空",
                        description=(
                            f"检测到 {comp.designator} 的 {pname} 引脚未连接任何外部上拉/下拉电阻或复位电路。"
                            "悬空的复位/使能/启动模式引脚极易受干扰导致无法启动或随机重启。"
                        ),
                        designators=[comp.designator],
                        nets=[net_name] if net_name else [],
                        suggestion=f"请为 {comp.designator}.{pname} 增加确定的外部偏置（如 10kΩ 上拉/下拉及 100nF 滤波电容）。",
                    )
                )
    return findings


def rule_isolated_components(graph: CircuitGraph) -> list[ReviewFinding]:
    """SCH-001: Detect components with zero electrical net connections."""
    findings: list[ReviewFinding] = []
    for comp in graph.components:
        if not comp.bom_included:
            continue
        # Skip mechanical holes / fiducials / test points
        if comp.designator.upper().startswith(("H", "MH", "FID", "TP", "M")):
            continue
        if not graph.nets_for_component(comp.designator):
            findings.append(
                ReviewFinding(
                    id=f"SCH-001-{comp.designator}",
                    rule_id="SCH-001",
                    severity=Severity.WARN,
                    category="原理图连通性",
                    title=f"器件 {comp.designator} ({comp.value or comp.device_name}) 未连接任何网络",
                    description=f"器件 {comp.designator} 的所有引脚均未与导线或网络标签建立连接，疑似漏接、放置错位或废弃器件。",
                    designators=[comp.designator],
                    nets=[],
                    suggestion=f"检查 {comp.designator} 引脚是否准确落在导线端点上，若为冗余器件请删除。",
                )
            )
    return findings


def rule_jlc_board_size(graph: CircuitGraph) -> list[ReviewFinding]:
    """DFM-001: Check if PCB outline exceeds JLC 100mm x 100mm free-prototyping tier."""
    findings: list[ReviewFinding] = []
    pcb = graph.pcb
    if not pcb.has_pcb or pcb.board_width_mm is None or pcb.board_height_mm is None:
        return findings

    if pcb.board_width_mm > 100.0 or pcb.board_height_mm > 100.0:
        findings.append(
            ReviewFinding(
                id="DFM-001-BOARD-SIZE",
                rule_id="DFM-001",
                severity=Severity.WARN,
                category="嘉立创打样成本",
                title=f"PCB 尺寸 {pcb.board_width_mm}mm × {pcb.board_height_mm}mm 超出嘉立创 10×10cm 免费打样红线",
                description=(
                    f"当前板框尺寸为 {pcb.board_width_mm}mm × {pcb.board_height_mm}mm，"
                    "超过嘉立创 100mm × 100mm 免费/特价打样尺寸门槛，打样费用将明显上涨。"
                ),
                designators=[],
                nets=[],
                suggestion="如无结构硬性限制，建议将板框收缩至 100mm × 100mm 以内以享受免费打样券。",
            )
        )
    return findings


def rule_jlc_smt_basic_library(graph: CircuitGraph) -> list[ReviewFinding]:
    """DFM-002: Suggest JLC SMT Basic Library replacements for common R/C parts to save feeder fees."""
    findings: list[ReviewFinding] = []
    for comp in graph.components:
        if not comp.bom_included:
            continue
        key = _normalize_passive_key(comp)
        if not key:
            continue
        basic_part, basic_desc = JLC_BASIC_LIB[key]
        current_lcsc = comp.lcsc_part.strip().upper()
        if current_lcsc in JLC_BASIC_PART_SET:
            continue

        reason = (
            f"当前未填写立创料号"
            if not current_lcsc
            else f"当前料号 {current_lcsc} 非立创常用基础库料号（扩展库将产生约 ¥20/种换料费）"
        )
        findings.append(
            ReviewFinding(
                id=f"DFM-002-{comp.designator}",
                rule_id="DFM-002",
                severity=Severity.INFO if not current_lcsc else Severity.WARN,
                category="嘉立创 SMT 成本优化",
                title=f"器件 {comp.designator} ({comp.value}) 可替换为立创基础库 {basic_part}",
                description=f"{comp.designator} ({comp.value}) {reason}，建议替换为 {basic_part}（{basic_desc}）以省去 SMT 扩展库换料费。",
                designators=[comp.designator],
                nets=[],
                suggestion=f"将 {comp.designator} 的 Supplier Part 设置为 {basic_part}。",
                auto_fixable=True,
                fix_action=FixAction(
                    action_type="update_attr",
                    sheet_file=comp.sheet_file,
                    target_designator=comp.designator,
                    attr_key="Supplier Part",
                    old_value=current_lcsc,
                    new_value=basic_part,
                    description=f"将 {comp.designator} 替换为立创基础库料号 {basic_part} ({basic_desc})",
                ),
            )
        )
    return findings


def rule_pcb_dfm_silkscreen_and_track(graph: CircuitGraph) -> list[ReviewFinding]:
    """DFM-003: Check silkscreen-pad overlaps and minimum trace width."""
    findings: list[ReviewFinding] = []
    pcb = graph.pcb
    if not pcb.has_pcb:
        return findings

    if pcb.silkscreen_pad_overlaps:
        labels = sorted({item["silkscreen"] for item in pcb.silkscreen_pad_overlaps})
        findings.append(
            ReviewFinding(
                id="DFM-003-SILK-PAD",
                rule_id="DFM-003",
                severity=Severity.WARN,
                category="PCB 可制造性",
                title=f"检测到 {len(pcb.silkscreen_pad_overlaps)} 处丝印压焊盘风险（{', '.join(labels[:5])}）",
                description="丝印文字与焊盘区域重叠，制板时会被阻焊层自动削切，导致位号残缺、影响焊接与调试。",
                designators=labels[:10],
                nets=[],
                suggestion="调整丝印位置避开焊盘与过孔，建议丝印字高 ≥ 32mil、线宽 ≥ 6mil。",
            )
        )

    if pcb.min_track_width_mil is not None and pcb.min_track_width_mil < 4.0:
        findings.append(
            ReviewFinding(
                id="DFM-003-TRACK-WIDTH",
                rule_id="DFM-003",
                severity=Severity.ERROR,
                category="PCB 可制造性",
                title=f"PCB 最小线宽 {pcb.min_track_width_mil}mil 低于嘉立创常规免费工艺极限（4mil/5mil）",
                description=f"检测到最细导线宽度为 {pcb.min_track_width_mil}mil，低于常规 2 层板 5mil / 4 层板 3.5mil 工艺标准，可能触发高额工艺加价或断线风险。",
                designators=[],
                nets=[],
                suggestion="将常规信号线宽调整至 ≥ 6mil，电源线宽 ≥ 15–20mil。",
            )
        )
    return findings


ALL_RULES: list[Callable[[CircuitGraph], list[ReviewFinding]]] = [
    rule_mcu_decoupling,
    rule_dcdc_feedback_divider,
    rule_usbc_cc_pulldown,
    rule_i2c_pullups,
    rule_mcu_control_pins,
    rule_isolated_components,
    rule_jlc_board_size,
    rule_jlc_smt_basic_library,
    rule_pcb_dfm_silkscreen_and_track,
]


def run_all_rules(graph: CircuitGraph) -> list[ReviewFinding]:
    """Execute all deterministic hardware & DFM rules and sort by severity."""
    findings: list[ReviewFinding] = []
    for rule_fn in ALL_RULES:
        findings.extend(rule_fn(graph))

    order = {Severity.ERROR: 0, Severity.WARN: 1, Severity.INFO: 2}
    findings.sort(key=lambda f: (order[f.severity], f.rule_id, f.id))
    return findings
