"""Wrapper around the JLCEDA Pro built-in CLI (LCEDA-Pro / easyeda-pro)."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any


class LcedaCliError(RuntimeError):
    """Raised when an LCEDA-Pro CLI invocation fails."""


def discover_lceda_cli(explicit_path: str | None = None) -> str | None:
    """Locate the LCEDA-Pro / easyeda-pro desktop CLI executable."""
    candidates: list[str] = []
    if explicit_path:
        candidates.append(explicit_path)
    env_path = os.environ.get("LCEDA_PRO_CLI")
    if env_path:
        candidates.append(env_path)

    for cmd in ("lceda-pro", "easyeda-pro", "LCEDA-Pro"):
        found = shutil.which(cmd)
        if found:
            candidates.append(found)

    system = platform.system()
    if system == "Darwin":
        candidates.extend(
            [
                "/Applications/嘉立创EDA(专业版).app/Contents/MacOS/LCEDA-Pro",
                "/Applications/LCEDA-Pro.app/Contents/MacOS/LCEDA-Pro",
                "/Applications/EasyEDA-Pro.app/Contents/MacOS/EasyEDA-Pro",
            ]
        )
    elif system == "Windows":
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        candidates.extend(
            [
                str(Path(prog_files) / "LCEDA-Pro" / "lceda-pro.exe"),
                str(Path(local_app) / "Programs" / "LCEDA-Pro" / "lceda-pro.exe"),
                str(Path(prog_files) / "EasyEDA-Pro" / "easyeda-pro.exe"),
            ]
        )

    for cand in candidates:
        if cand and Path(cand).is_file():
            return cand
    return None


class LcedaCliBridge:
    """Typed Python interface to the JLCEDA Pro local bridge CLI."""

    def __init__(self, cli_path: str | None = None, timeout: int = 30) -> None:
        self.cli_path = discover_lceda_cli(cli_path)
        self.timeout = timeout

    @property
    def available(self) -> bool:
        return self.cli_path is not None

    def _run_json(self, args: list[str]) -> dict[str, Any]:
        if not self.cli_path:
            raise LcedaCliError(
                "未找到嘉立创 EDA 专业版 CLI（要求 ≥ V4.1.70）。请安装客户端或设置环境变量 LCEDA_PRO_CLI。"
            )
        proc = subprocess.run(
            [self.cli_path, *args],
            capture_output=True,
            text=True,
            timeout=self.timeout,
            check=False,
        )
        raw = (proc.stdout or "").strip()
        if not raw:
            err = (proc.stderr or "").strip()
            raise LcedaCliError(f"LCEDA-Pro 无输出 (exit={proc.returncode}): {err}")

        # Parse the last JSON line (CLI prints a single JSON envelope)
        for line in reversed(raw.splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    return json.loads(line)
                except json.JSONDecodeError:
                    pass
        raise LcedaCliError(f"无法解析 LCEDA-Pro JSON 输出: {raw[:400]}")

    def doctor(self) -> dict[str, Any]:
        """Probe the running JLCEDA Pro desktop bridge."""
        return self._run_json(["doctor"])

    def session_list(self) -> list[dict[str, Any]]:
        """Return active editor sessions."""
        res = self._run_json(["session", "list"])
        if not res.get("ok"):
            raise LcedaCliError(f"session list 失败: {res.get('error')}")
        return list(res.get("value") or [])

    def open_project(self, project_path: str | Path, headless: bool = False) -> dict[str, Any]:
        """Open an .eprj3 folder project in the editor (two-way disk sync)."""
        args = ["open", "--path", str(Path(project_path).resolve())]
        if headless:
            args.append("--headless")
        return self._run_json(args)

    def close_session(self, session_id: str, destroy: bool = False) -> dict[str, Any]:
        """Close a session created via CLI."""
        args = ["session", "close", "--session", session_id]
        if destroy:
            args.append("--destroy")
        return self._run_json(args)

    def invoke(
        self,
        js_code: str,
        session_id: str | None = None,
        ext_uuid: str = "eda",
    ) -> dict[str, Any]:
        """Execute JavaScript inside an active editor session."""
        args = ["invoke", "--ext-uuid", ext_uuid]
        if session_id:
            args.extend(["--session", session_id])
        args.append(js_code)
        return self._run_json(args)

    def format_validate(self, file_path: str | Path, lenient: bool = False) -> dict[str, Any]:
        """Validate a complete .eprj3 source file using the official CLI validator."""
        args = ["format", "validate", "--file", str(Path(file_path).resolve())]
        if lenient:
            args.extend(["--lenient", "true"])
        return self._run_json(args)

    def highlight_designators(
        self,
        designators: list[str],
        session_id: str | None = None,
        toast: str | None = None,
    ) -> dict[str, Any]:
        """Select and zoom to target component designators in the live schematic editor."""
        targets_json = json.dumps([d.strip().upper() for d in designators])
        toast_js = (
            f"eda.sys_Message.showToastMessage({json.dumps(toast)}, 'info', 5);"
            if toast
            else ""
        )
        js = f"""
        (async () => {{
            const targets = new Set({targets_json});
            const all = await eda.sch_PrimitiveComponent.getAll();
            const matchedIds = [];
            for (const c of (all || [])) {{
                const des = String(c.getState_Designator ? c.getState_Designator() : (c.designator || '')).toUpperCase();
                if (targets.has(des)) {{
                    matchedIds.push(c.getState_PrimitiveId ? c.getState_PrimitiveId() : c.primitiveId);
                }}
            }}
            await eda.sch_SelectControl.clearSelected();
            if (matchedIds.length > 0) {{
                await eda.sch_SelectControl.doSelectPrimitives(matchedIds);
                await eda.dmt_EditorControl.zoomToSelectedPrimitives();
            }}
            {toast_js}
            return {{ matchedCount: matchedIds.length, matchedIds }};
        }})()
        """.strip()
        return self.invoke(js, session_id=session_id)

    def run_sch_drc(self, session_id: str | None = None) -> dict[str, Any]:
        """Invoke built-in schematic DRC check inside the live editor."""
        js = "await eda.sch_Drc.check(false, false, true)"
        return self.invoke(js, session_id=session_id)
