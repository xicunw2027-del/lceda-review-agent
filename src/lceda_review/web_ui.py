"""Zero-dependency local Web Workbench for LCEDA Review Agent (`lceda-review ui`)."""

from __future__ import annotations

import json
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from lceda_review.agent import LlmConfig, run_llm_review
from lceda_review.cli_bridge import LcedaCliBridge
from lceda_review.models import ReviewReport
from lceda_review.parser import append_attr_update, parse_project
from lceda_review.rules import run_all_rules


def discover_projects(repo_root: Path | None = None) -> list[dict[str, str]]:
    """Auto-discover .eprj3 projects from repo examples/ and user LCEDA-Pro projects folder."""
    root = repo_root or Path(__file__).resolve().parents[2]
    found: list[dict[str, str]] = []
    seen: set[str] = set()

    def _scan(base: Path, group: str) -> None:
        if not base.is_dir():
            return
        for child in sorted(base.iterdir()):
            if not child.is_dir():
                continue
            has_eprj = any(child.glob("*.eprj3")) or any(child.rglob("*.esch2"))
            if not has_eprj:
                continue
            resolved = str(child.resolve())
            if resolved in seen:
                continue
            seen.add(resolved)
            found.append({"name": child.name, "path": resolved, "group": group})

    _scan(root / "examples", "内置演示案例")
    _scan(Path.home() / "Documents" / "LCEDA-Pro" / "projects", "我的嘉立创 EDA 工程")
    return found


def get_system_status(repo_root: Path | None = None) -> dict[str, Any]:
    """Return live JLCEDA Pro connection status, LLM config status, and discovered projects."""
    bridge = LcedaCliBridge()
    cli_ok = False
    cli_version = ""
    if bridge.available:
        try:
            doc = bridge.doctor()
            cli_ok = bool(doc.get("ok"))
            cli_version = str((doc.get("value") or {}).get("bridgeVersion") or "")
        except Exception:
            cli_ok = False

    llm_cfg = LlmConfig.from_env()
    return {
        "cli_available": bridge.available,
        "cli_connected": cli_ok,
        "cli_version": cli_version,
        "llm_configured": llm_cfg is not None,
        "llm_model": llm_cfg.model if llm_cfg else "",
        "projects": discover_projects(repo_root),
    }


def api_review_project(project_path: str, use_ai: bool = True) -> dict[str, Any]:
    """Run deterministic rules + optional LLM review and return JSON-serializable report."""
    graph = parse_project(project_path)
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
    data = json.loads(report.model_dump_json())
    data["error_count"] = report.error_count
    data["warn_count"] = report.warn_count
    data["info_count"] = report.info_count
    data["fixable_count"] = sum(1 for f in report.findings if f.auto_fixable and f.fix_action)
    return data


def api_highlight_components(project_path: str, designators: list[str]) -> dict[str, Any]:
    """Highlight and zoom to designators in live JLCEDA Pro editor."""
    bridge = LcedaCliBridge()
    if not bridge.available:
        return {"ok": False, "error": "未检测到嘉立创 EDA 专业版 CLI（要求 ≥ V4.1.70）"}
    open_res = bridge.open_project(project_path)
    if not open_res.get("ok"):
        return {"ok": False, "error": str(open_res.get("error"))}
    sid = (open_res.get("value") or {}).get("sessionId")
    toast = f"LCEDA Review Agent 已定位: {', '.join(designators)}"
    return bridge.highlight_designators(designators, session_id=sid, toast=toast)


def api_fix_project(project_path: str, validate: bool = True) -> dict[str, Any]:
    """Apply all auto-fixable findings and optionally run official format validate."""
    graph = parse_project(project_path)
    findings = run_all_rules(graph)
    fixable = [f for f in findings if f.auto_fixable and f.fix_action]
    if not fixable:
        return {"ok": True, "fixed_count": 0, "changes": [], "validations": []}

    changes: list[dict[str, Any]] = []
    touched: set[Path] = set()
    for f in fixable:
        act = f.fix_action
        if not act:
            continue
        comp = graph.component_by_designator(act.target_designator)
        if not comp or not act.sheet_file:
            continue
        res = append_attr_update(act.sheet_file, comp, act.attr_key, act.new_value)
        res["designator"] = act.target_designator
        res["description"] = act.description
        changes.append(res)
        touched.add(Path(act.sheet_file))

    validations: list[dict[str, Any]] = []
    if validate:
        bridge = LcedaCliBridge()
        if bridge.available:
            for tf in sorted(touched):
                vres = bridge.format_validate(tf, lenient=True)
                validations.append({"file": tf.name, "ok": bool(vres.get("ok"))})

    return {
        "ok": True,
        "fixed_count": len(changes),
        "changes": changes,
        "validations": validations,
    }


INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>LCEDA Review Agent · 嘉立创 EDA 智能审图工作台</title>
<style>
  :root {
    --bg:#0b1120; --panel:#111827; --card:#1e293b; --border:#334155;
    --text:#f1f5f9; --muted:#94a3b8; --primary:#3b82f6; --primary-h:#2563eb;
    --ok:#22c55e; --err:#ef4444; --warn:#f59e0b; --info:#38bdf8;
  }
  * { box-sizing: border-box; }
  body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI",sans-serif; background:var(--bg); color:var(--text); }
  .topbar { background:var(--panel); border-bottom:1px solid var(--border); padding:14px 24px; display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:12px; }
  .brand { font-size:18px; font-weight:700; display:flex; align-items:center; gap:10px; }
  .badges { display:flex; gap:10px; flex-wrap:wrap; font-size:12px; }
  .pill { padding:4px 10px; border-radius:999px; background:#1e293b; border:1px solid var(--border); color:var(--muted); }
  .pill.ok { border-color:#166534; background:#052e16; color:#86efac; }
  .pill.bad { border-color:#7f1d1d; background:#450a0a; color:#fca5a5; }
  .wrap { max-width:1040px; margin:24px auto; padding:0 20px 48px; }
  .toolbar { background:var(--panel); border:1px solid var(--border); border-radius:12px; padding:18px; display:flex; flex-direction:column; gap:14px; }
  .row { display:flex; gap:10px; flex-wrap:wrap; align-items:center; }
  select, input[type=text] { background:var(--bg); color:var(--text); border:1px solid var(--border); border-radius:8px; padding:10px 12px; font-size:14px; flex:1; min-width:240px; }
  button { cursor:pointer; border:none; border-radius:8px; padding:10px 16px; font-size:14px; font-weight:600; transition:all .15s; display:inline-flex; align-items:center; gap:6px; }
  button:disabled { opacity:.5; cursor:not-allowed; }
  .btn-primary { background:var(--primary); color:#fff; }
  .btn-primary:hover:not(:disabled) { background:var(--primary-h); }
  .btn-fix { background:#16a34a; color:#fff; }
  .btn-fix:hover:not(:disabled) { background:#15803d; }
  .btn-ghost { background:#1e293b; color:var(--text); border:1px solid var(--border); padding:6px 12px; font-size:12px; }
  .btn-ghost:hover:not(:disabled) { background:#334155; }
  label.chk { display:inline-flex; align-items:center; gap:6px; font-size:14px; color:var(--muted); cursor:pointer; user-select:none; }
  .stats { display:grid; grid-template-columns:repeat(4,1fr); gap:12px; margin-top:20px; }
  .stat { background:var(--panel); border:1px solid var(--border); border-radius:10px; padding:14px 16px; }
  .stat .num { font-size:26px; font-weight:700; }
  .stat .lbl { font-size:12px; color:var(--muted); margin-top:2px; }
  .ai-box { margin-top:16px; background:#172554; border:1px solid #1d4ed8; border-left:4px solid var(--info); border-radius:10px; padding:14px 16px; font-size:14px; line-height:1.6; }
  .cards { margin-top:18px; display:flex; flex-direction:column; gap:12px; }
  .card { background:var(--card); border:1px solid var(--border); border-left:4px solid var(--info); border-radius:10px; padding:16px 18px; }
  .card.error { border-left-color:var(--err); }
  .card.warn { border-left-color:var(--warn); }
  .card-top { display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; margin-bottom:6px; }
  .tag { font-size:11px; font-weight:700; padding:2px 8px; border-radius:999px; }
  .tag.error { background:var(--err); color:#fff; }
  .tag.warn { background:var(--warn); color:#111; }
  .tag.info { background:var(--info); color:#111; }
  .rule { color:var(--muted); font-size:12px; margin-left:8px; }
  .card h3 { margin:6px 0; font-size:16px; }
  .card p { margin:6px 0; font-size:14px; color:#cbd5e1; line-height:1.55; }
  .meta { font-size:12px; color:var(--muted); }
  code { background:#0b1120; padding:2px 6px; border-radius:4px; font-size:12px; color:#e2e8f0; }
  .fix-hint { margin-top:8px; background:#052e16; border:1px solid #166534; color:#bbf7d0; padding:8px 10px; border-radius:6px; font-size:13px; }
  .empty { text-align:center; padding:48px 20px; color:var(--muted); background:var(--panel); border:1px dashed var(--border); border-radius:12px; margin-top:20px; }
  .toast { position:fixed; right:20px; bottom:20px; background:#0f172a; border:1px solid var(--primary); color:#fff; padding:12px 16px; border-radius:10px; box-shadow:0 10px 30px rgba(0,0,0,.45); font-size:14px; opacity:0; pointer-events:none; transition:opacity .2s; z-index:99; max-width:420px; }
  .toast.show { opacity:1; }
</style>
</head>
<body>
  <div class="topbar">
    <div class="brand">⚡ LCEDA Review Agent <span style="font-weight:400;color:var(--muted);font-size:13px;">嘉立创 EDA 智能审图与一键修复工作台</span></div>
    <div class="badges">
      <span id="cliBadge" class="pill">检测嘉立创 EDA 中...</span>
      <span id="llmBadge" class="pill">检测 AI 模型中...</span>
    </div>
  </div>

  <div class="wrap">
    <div class="toolbar">
      <div class="row">
        <select id="projSelect" onchange="onSelectProject()"></select>
        <button class="btn-ghost" onclick="loadStatus()">↻ 刷新状态</button>
      </div>
      <div class="row">
        <input id="projPath" type="text" placeholder="或直接粘贴任意 .eprj3 工程目录路径" />
        <label class="chk"><input id="useAi" type="checkbox" checked /> 启用 AI 深度审图</label>
        <button id="btnReview" class="btn-primary" onclick="runReview()">🔍 开始智能审图</button>
        <button id="btnFix" class="btn-fix" onclick="runFix()" disabled>⚡ 一键自动修复并校验</button>
      </div>
    </div>

    <div id="resultArea">
      <div class="empty">
        👆 选择一个 `.eprj3` 工程，点击 <strong>「🔍 开始智能审图」</strong> 即可开始体验。<br/>
        <span style="font-size:13px;">建议把 <strong>嘉立创 EDA 专业版</strong> 与本页面左右并排摆放，点击问题卡片即可实时高亮定位器件！</span>
      </div>
    </div>
  </div>

  <div id="toast" class="toast"></div>

<script>
let lastReport = null;

function showToast(msg, isErr = false) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.borderColor = isErr ? '#ef4444' : '#3b82f6';
  el.classList.add('show');
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => el.classList.remove('show'), 3600);
}

async function loadStatus() {
  try {
    const res = await fetch('/api/status');
    const data = await res.json();
    const cli = document.getElementById('cliBadge');
    if (data.cli_connected) {
      cli.className = 'pill ok';
      cli.textContent = `🟢 嘉立创 EDA ${data.cli_version} 已连接`;
    } else {
      cli.className = 'pill bad';
      cli.textContent = '🔴 未连上嘉立创 EDA（请先打开客户端）';
    }
    const llm = document.getElementById('llmBadge');
    if (data.llm_configured) {
      llm.className = 'pill ok';
      llm.textContent = `🤖 AI 模型：${data.llm_model}`;
    } else {
      llm.className = 'pill';
      llm.textContent = '⚪ 未配置 AI Key（仅规则引擎）';
    }

    const sel = document.getElementById('projSelect');
    const prev = document.getElementById('projPath').value;
    sel.innerHTML = '';
    const groups = {};
    for (const p of (data.projects || [])) {
      (groups[p.group] ||= []).push(p);
    }
    for (const [gname, items] of Object.entries(groups)) {
      const og = document.createElement('optgroup');
      og.label = gname;
      for (const item of items) {
        const opt = document.createElement('option');
        opt.value = item.path;
        opt.textContent = `${item.name}`;
        og.appendChild(opt);
      }
      sel.appendChild(og);
    }
    if (!prev && data.projects && data.projects.length > 0) {
      const preferred = data.projects.find(p => p.name === 'case2_usbc_buck') || data.projects[0];
      sel.value = preferred.path;
      document.getElementById('projPath').value = preferred.path;
    }
  } catch (e) {
    showToast('刷新状态失败：' + e, true);
  }
}

function onSelectProject() {
  document.getElementById('projPath').value = document.getElementById('projSelect').value;
}

async function runReview() {
  const path = document.getElementById('projPath').value.trim();
  const useAi = document.getElementById('useAi').checked;
  if (!path) { showToast('请先选择一个 .eprj3 工程', true); return; }

  const btn = document.getElementById('btnReview');
  btn.disabled = true;
  btn.textContent = useAi ? '⏳ 正在审图（含 AI 深度分析）...' : '⏳ 正在审图...';
  try {
    const res = await fetch('/api/review', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_path: path, use_ai: useAi }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || '审图失败');
    lastReport = data;
    renderReport(data);
    showToast(`审图完成：发现 ${data.error_count} 个错误、${data.warn_count} 个警告`);
  } catch (e) {
    showToast('审图失败：' + e.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = '🔍 开始智能审图';
  }
}

async function highlightDesignators(designators) {
  const path = document.getElementById('projPath').value.trim();
  showToast(`正在嘉立创 EDA 中定位 ${designators.join(', ')} ...`);
  try {
    const res = await fetch('/api/highlight', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_path: path, designators }),
    });
    const data = await res.json();
    if (data.ok) {
      const cnt = (data.value || {}).matchedCount ?? 0;
      showToast(`✅ 已在嘉立创 EDA 中高亮并缩放到 ${designators.join(', ')}（命中 ${cnt} 处）`);
    } else {
      showToast('定位失败：' + JSON.stringify(data.error || data), true);
    }
  } catch (e) {
    showToast('定位失败：' + e.message, true);
  }
}

async function runFix() {
  const path = document.getElementById('projPath').value.trim();
  const btn = document.getElementById('btnFix');
  btn.disabled = true;
  btn.textContent = '⏳ 正在写回并校验...';
  try {
    const res = await fetch('/api/fix', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_path: path, validate: true }),
    });
    const data = await res.json();
    if (!data.ok) throw new Error(data.error || '修复失败');
    const vTxt = (data.validations || []).map(v => `${v.file}:${v.ok ? '✅通过' : '⚠️提示'}`).join(' ');
    showToast(`⚡ 已自动修复 ${data.fixed_count} 项！官方校验：${vTxt || '完成'}`);
    // Re-run fast rule review immediately to show resolved errors
    document.getElementById('useAi').checked = false;
    await runReview();
  } catch (e) {
    showToast('自动修复失败：' + e.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = '⚡ 一键自动修复并校验';
  }
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
}

function renderReport(r) {
  const fixBtn = document.getElementById('btnFix');
  fixBtn.disabled = !r.fixable_count;
  fixBtn.textContent = r.fixable_count ? `⚡ 一键自动修复并校验 (${r.fixable_count})` : '⚡ 无可自动修复项';

  const aiHtml = r.llm_summary
    ? `<div class="ai-box"><strong>🤖 AI 深度审图摘要：</strong>${esc(r.llm_summary)}</div>`
    : '';

  const cardsHtml = (r.findings || []).length === 0
    ? `<div class="empty" style="color:#86efac;border-color:#166534;">✅ 太棒了！未发现明显电路逻辑或 DFM 问题。</div>`
    : r.findings.map(f => {
        const sev = String(f.severity || 'INFO').toLowerCase();
        const desList = f.designators || [];
        const locBtn = desList.length > 0
          ? `<button class="btn-ghost" onclick='highlightDesignators(${JSON.stringify(desList)})'>📍 在嘉立创 EDA 中定位 (${esc(desList.join(', '))})</button>`
          : '';
        const fixHint = (f.auto_fixable && f.fix_action)
          ? `<div class="fix-hint">⚡ 支持一键自动修复：${esc(f.fix_action.description)}</div>`
          : '';
        return `
          <div class="card ${sev}">
            <div class="card-top">
              <div><span class="tag ${sev}">${esc(f.severity)}</span><span class="rule">${esc(f.rule_id)} · ${esc(f.category)} · 来源: ${esc(f.source)}</span></div>
              ${locBtn}
            </div>
            <h3>${esc(f.title)}</h3>
            <p class="meta">涉及器件：<code>${esc(desList.join(', ') || '-')}</code> ｜ 涉及网络：<code>${esc((f.nets || []).join(', ') || '-')}</code></p>
            <p>${esc(f.description)}</p>
            <p style="color:#bae6fd;"><strong>建议：</strong>${esc(f.suggestion)}</p>
            ${fixHint}
          </div>`;
      }).join('');

  document.getElementById('resultArea').innerHTML = `
    <div class="stats">
      <div class="stat"><div class="num" style="color:var(--err)">${r.error_count}</div><div class="lbl">ERROR 严重缺陷</div></div>
      <div class="stat"><div class="num" style="color:var(--warn)">${r.warn_count}</div><div class="lbl">WARN 风险提醒</div></div>
      <div class="stat"><div class="num" style="color:var(--info)">${r.info_count}</div><div class="lbl">INFO 优化建议</div></div>
      <div class="stat"><div class="num" style="color:var(--ok)">${r.component_count} / ${r.net_count}</div><div class="lbl">器件数 / 网络数</div></div>
    </div>
    ${aiHtml}
    <div class="cards">${cardsHtml}</div>
  `;
}

loadStatus();
</script>
</body>
</html>
"""


def create_server(host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    """Create the local HTTP workbench server."""

    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:  # noqa: N802
            if self.path in ("/", "/index.html"):
                body = INDEX_HTML.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/api/status":
                self._send_json(get_system_status())
                return
            self._send_json({"error": "Not found"}, status=404)

        def do_POST(self) -> None:  # noqa: N802
            try:
                body = self._read_json()
                if self.path == "/api/review":
                    res = api_review_project(str(body["project_path"]), bool(body.get("use_ai", True)))
                    self._send_json(res)
                    return
                if self.path == "/api/highlight":
                    res = api_highlight_components(
                        str(body["project_path"]),
                        [str(d) for d in (body.get("designators") or [])],
                    )
                    self._send_json(res)
                    return
                if self.path == "/api/fix":
                    res = api_fix_project(str(body["project_path"]), bool(body.get("validate", True)))
                    self._send_json(res)
                    return
                self._send_json({"error": "Not found"}, status=404)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=500)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    return ThreadingHTTPServer((host, port), Handler)


def serve_ui(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    """Start the local Web Workbench and optionally open the browser automatically."""
    server = create_server(host=host, port=port)
    url = f"http://{host}:{port}"
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    print(f"LCEDA Review Agent Web Workbench running at {url} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
