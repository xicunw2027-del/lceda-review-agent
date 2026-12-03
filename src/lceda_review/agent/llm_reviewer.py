"""LLM-powered deep schematic & PCB review agent (OpenAI-compatible & Gemini REST)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from lceda_review.models import CircuitGraph, ReviewFinding, Severity


def _load_dotenv_if_present() -> None:
    """Load KEY=VALUE pairs from local .env without overriding existing env vars."""
    for candidate in (Path.cwd() / ".env", Path(__file__).resolve().parents[3] / ".env"):
        if not candidate.is_file():
            continue
        for raw_line in candidate.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
        break


@dataclass
class LlmConfig:
    api_key: str
    base_url: str
    model: str
    provider: str = "openai_compat"  # "openai_compat" | "gemini"

    @classmethod
    def from_env(cls) -> "LlmConfig | None":
        _load_dotenv_if_present()
        api_key = os.environ.get("LCEDA_REVIEW_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
        if api_key:
            return cls(
                api_key=api_key,
                base_url=os.environ.get("LCEDA_REVIEW_LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
                model=os.environ.get("LCEDA_REVIEW_LLM_MODEL", "gpt-4o-mini"),
                provider="openai_compat",
            )
        gemini_key = os.environ.get("GEMINI_API_KEY")
        if gemini_key:
            return cls(
                api_key=gemini_key,
                base_url="https://generativelanguage.googleapis.com/v1beta",
                model=os.environ.get("LCEDA_REVIEW_LLM_MODEL", "gemini-2.5-flash"),
                provider="gemini",
            )
        return None


SYSTEM_PROMPT = """你是一位拥有 15 年经验的资深硬件架构师与嘉立创 EDA 审图专家。
你会收到一份从嘉立创 EDA `.eprj3` 工程中提取的结构化电路网表、BOM 器件表，以及确定性规则引擎已经检出的问题列表。
你的任务是进行**更深层的电路工程审查**，重点关注规则引擎尚未覆盖的风险：
1. 器件引脚电平不匹配（例如 5V 器件直接连到不耐 5V 的 3.3V MCU 引脚）；
2. 电源架构隐患（LDO 压差不足/功耗发热过大、输入缺防反接或滤波、电感/续流二极管选型风险）；
3. 接口保护与信号完整性（USB/RS485/CAN 缺 ESD/TVS 防护、高速差分线、晶振负载电容）；
4. 芯片典型应用电路遗漏（参考常见 Datasheet 经验）。

要求：
- **不要重复**“已知规则检出列表”中已经报告的问题；
- 只输出你**有明确网表依据**的问题，不要凭空臆造不存在的器件；
- 严格返回合法 JSON 对象，格式如下：
{
  "summary": "2-3 句中文整体电路评估摘要",
  "findings": [
    {
      "severity": "ERROR | WARN | INFO",
      "category": "分类名",
      "title": "简短标题",
      "description": "结合具体位号和网络名的电路原理分析",
      "designators": ["U1", "R1"],
      "nets": ["+3V3"],
      "suggestion": "可执行的具体修改建议"
    }
  ]
}"""


def build_circuit_prompt(graph: CircuitGraph, existing_findings: list[ReviewFinding]) -> str:
    """Serialize CircuitGraph into a compact, token-efficient prompt payload."""
    bom_lines = [
        f"- {c.designator}: value={c.value or '-'}, device={c.device_name or '-'}, "
        f"footprint={c.footprint or '-'}, lcsc={c.lcsc_part or '-'}"
        for c in graph.components[:120]
    ]
    net_lines = []
    for nname, net in sorted(graph.nets.items())[:120]:
        pins_str = ", ".join(
            f"{p.designator}.{p.pin_name or p.pin_number}" for p in net.pins[:12]
        )
        net_lines.append(f"- {nname}: [{pins_str}]")

    existing_lines = [
        f"- [{f.rule_id}] {f.title} (designators={f.designators})"
        for f in existing_findings
    ]

    pcb_str = (
        f"尺寸={graph.pcb.board_width_mm}x{graph.pcb.board_height_mm}mm, "
        f"层数={graph.pcb.layer_count}, 最小线宽={graph.pcb.min_track_width_mil}mil"
        if graph.pcb.has_pcb
        else "无 PCB 文档"
    )

    return (
        f"工程名: {graph.project_name}\n"
        f"电源轨: {', '.join(graph.power_rails) or '无'}\n"
        f"PCB 概况: {pcb_str}\n\n"
        f"=== BOM 器件表 ({len(graph.components)}) ===\n"
        + "\n".join(bom_lines)
        + f"\n\n=== 网表连接 ({len(graph.nets)}) ===\n"
        + "\n".join(net_lines)
        + f"\n\n=== 规则引擎已检出问题 ({len(existing_findings)}) ===\n"
        + ("\n".join(existing_lines) if existing_lines else "无")
    )


def _extract_json_block(text: str) -> dict[str, Any]:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    return json.loads(text)


def run_llm_review(
    graph: CircuitGraph,
    existing_findings: list[ReviewFinding],
    config: LlmConfig | None = None,
    timeout: float = 120.0,
) -> tuple[str, list[ReviewFinding]]:
    """Run LLM deep circuit review and return (summary, new_findings)."""
    cfg = config or LlmConfig.from_env()
    if cfg is None:
        return (
            "未配置大模型 API Key（LCEDA_REVIEW_LLM_API_KEY / GEMINI_API_KEY），本次仅运行确定性硬件规则引擎。",
            [],
        )

    user_prompt = build_circuit_prompt(graph, existing_findings)

    try:
        if cfg.provider == "gemini":
            url = f"{cfg.base_url}/models/{cfg.model}:generateContent?key={cfg.api_key}"
            body = {
                "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
            }
            resp = httpx.post(url, json=body, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
        else:
            url = f"{cfg.base_url}/chat/completions"
            headers = {"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"}
            body = {
                "model": cfg.model,
                "temperature": 0.2,
                "max_tokens": 2048,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                "response_format": {"type": "json_object"},
            }
            resp = httpx.post(url, headers=headers, json=body, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            raw_text = data["choices"][0]["message"]["content"]

        parsed = _extract_json_block(raw_text)
    except Exception as exc:
        return (f"AI 深度审图调用失败（已保留全部规则引擎结果）：{exc}", [])

    summary = str(parsed.get("summary") or "")
    llm_findings: list[ReviewFinding] = []
    for idx, item in enumerate(parsed.get("findings") or [], start=1):
        if not isinstance(item, dict):
            continue
        sev_raw = str(item.get("severity", "WARN")).upper()
        sev = Severity[sev_raw] if sev_raw in Severity.__members__ else Severity.WARN
        llm_findings.append(
            ReviewFinding(
                id=f"AI-{idx:03d}",
                rule_id="AI-REVIEW",
                severity=sev,
                category=str(item.get("category") or "AI 深度审图"),
                title=str(item.get("title") or "AI 发现潜在电路隐患"),
                description=str(item.get("description") or ""),
                designators=[str(d) for d in (item.get("designators") or [])],
                nets=[str(n) for n in (item.get("nets") or [])],
                suggestion=str(item.get("suggestion") or ""),
                auto_fixable=False,
                source="llm",
            )
        )
    return summary, llm_findings
