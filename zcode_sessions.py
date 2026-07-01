#!/usr/bin/env python3
"""ZCode Sessions Browser — 本地 Web 应用，浏览/导出所有 zcode 会话。

跨平台: macOS / Linux / Windows
零依赖: 仅使用 Python 标准库

用法: python3 zcode_sessions.py
打开: http://localhost:7788
"""

import json
import os
import platform
import re
import sqlite3
import sys
import urllib.parse
import webbrowser
from datetime import datetime
from http.server import HTTPServer, BaseHTTPRequestHandler

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
PORT = 9527
NO_BROWSER = False


def find_db_path():
    """自动检测 zcode 数据库路径（跨平台）。"""
    home = os.path.expanduser("~")
    candidates = [
        # macOS / Linux
        os.path.join(home, ".zcode", "cli", "db", "db.sqlite"),
        # Windows (C:\Users\xxx\.zcode\cli\db\db.sqlite)
        os.path.join(home, ".zcode", "cli", "db", "db.sqlite"),
    ]
    for p in candidates:
        if os.path.isfile(p):
            return p
    # 兜底：返回默认路径（启动时会报错提示）
    return candidates[0]


DB_PATH = find_db_path()
DB_URI = f"file:{DB_PATH}?mode=ro"

# ---------------------------------------------------------------------------
# 数据层
# ---------------------------------------------------------------------------


def get_db():
    """返回一个只读 SQLite 连接（WAL-safe）。"""
    conn = sqlite3.connect(DB_URI, uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def get_sessions(conn, include_subagents=False):
    """返回会话列表，按时间倒序。include_subagents=True 时包含子会话。"""
    if include_subagents:
        where_clause = ""
    else:
        where_clause = "WHERE s.task_type != 'subagent_child'"

    rows = conn.execute(f"""
        SELECT s.id, s.title, s.time_created, s.time_updated, s.directory,
               s.task_type, s.project_id, s.parent_id,
               (SELECT count(*) FROM message m WHERE m.session_id = s.id) AS msg_count
        FROM session s
        {where_clause}
        ORDER BY s.time_updated DESC
    """).fetchall()

    # 获取每个会话的第一条用户文本作为 preview
    result = []
    for r in rows:
        preview = ""
        first_part = conn.execute("""
            SELECT p.data FROM part p
            JOIN message m ON p.message_id = m.id
            WHERE p.session_id = ? AND json_extract(p.data, '$.type') = 'text'
                  AND json_extract(m.data, '$.role') = 'user'
            ORDER BY p.time_created LIMIT 1
        """, (r["id"],)).fetchone()
        if first_part:
            try:
                preview = json.loads(first_part["data"]).get("text", "")[:120]
            except Exception:
                pass
        result.append({
            "id": r["id"],
            "title": r["title"],
            "time_created": r["time_created"],
            "time_updated": r["time_updated"],
            "directory": r["directory"],
            "task_type": r["task_type"],
            "parent_id": r["parent_id"],
            "msg_count": r["msg_count"],
            "preview": preview,
        })
    return result


def get_session_messages(conn, session_id):
    """返回某个会话的所有消息（含 parts），按时间排序。

    结构:
    [{
        "role": "user"|"assistant",
        "time_created": 1781...,
        "model": "...",
        "parts": [
            {"type": "text", "text": "...", "time": {...}},
            {"type": "tool", "callID": "...", "tool": "Bash", "state": {...}},
            {"type": "reasoning", "text": "..."},
            {"type": "file", "filename": "...", "source": {...}},
            {"type": "step-start"},
            {"type": "step-finish", "reason": "stop", "tokens": {...}},
            {"type": "compaction", ...},
        ]
    }]
    """
    # 拿所有 message
    msgs = conn.execute("""
        SELECT m.id, json_extract(m.data, '$.role') AS role,
               m.time_created,
               json_extract(m.data, '$.modelID') AS model_id,
               json_extract(m.data, '$.providerID') AS provider_id,
               json_extract(m.data, '$.agent') AS agent
        FROM message m
        WHERE m.session_id = ?
        ORDER BY m.time_created, m.id
    """, (session_id,)).fetchall()

    result = []
    for m in msgs:
        parts_rows = conn.execute("""
            SELECT data FROM part
            WHERE message_id = ?
            ORDER BY time_created, id
        """, (m["id"],)).fetchall()
        parts = []
        for pr in parts_rows:
            try:
                parts.append(json.loads(pr["data"]))
            except Exception:
                pass
        result.append({
            "role": m["role"] or "unknown",
            "time_created": m["time_created"],
            "model": m["model_id"] or "",
            "provider": m["provider_id"] or "",
            "agent": m["agent"] or "",
            "parts": parts,
        })
    return result

# ---------------------------------------------------------------------------
# Markdown 生成
# ---------------------------------------------------------------------------

MAX_TOOL_OUTPUT = 20000


def truncate(s, max_len=MAX_TOOL_OUTPUT):
    """截断超长文本。"""
    if len(s) <= max_len:
        return s
    return s[:max_len] + f"\n\n… (已截断，共 {len(s)} 字)"


def strip_system_reminders(text):
    """移除 <system-reminder> 注入块（harness 注入，非用户真实输入）。"""
    return re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.DOTALL).strip()


def part_to_md(part):
    """将单个 part 渲染为 Markdown 字符串。"""
    t = part.get("type", "")

    if t == "text":
        text = part.get("text", "")
        return text

    if t == "reasoning":
        text = part.get("text", "")
        if not text:
            return ""
        return f"<details><summary>Thinking</summary>\n\n{truncate(text, 3000)}\n</details>"

    if t == "tool":
        tool_name = part.get("tool", "unknown")
        state = part.get("state", {})
        status = state.get("status", "")
        inp = state.get("input", {})
        output = state.get("output", "")

        lines = []
        lines.append(f"<details><summary>Tool: {tool_name}{' (' + status + ')' if status else ''}</summary>\n")
        if inp:
            inp_str = json.dumps(inp, ensure_ascii=False, indent=2)
            lines.append(f"**参数:**\n```json\n{truncate(inp_str, 1000)}\n```\n")
        if output:
            out_str = str(output) if not isinstance(output, str) else output
            lines.append(f"**输出:**\n```\n{truncate(out_str)}\n```\n")
        lines.append("</details>")
        return "\n".join(lines)

    if t == "file":
        filename = part.get("filename", "attachment")
        mime = part.get("mime", "")
        source = part.get("source", {})
        path = ""
        if isinstance(source, dict):
            path = source.get("path", "") or source.get("text", {}).get("value", "")
        if path:
            return f"Attachment: `{filename}` ({mime})\n  Path: `{path}`"
        return f"Attachment: `{filename}` ({mime})"

    if t == "compaction":
        reason = part.get("compactReason", "")
        phase = part.get("phase", "")
        pre = part.get("preCompactTokenCount", "")
        post = part.get("postCompactTokenCount", "")
        return f"---\n*Context compaction ({reason}, {phase}) -- {pre} -> {post} tokens*\n---"

    # step-start, step-finish — 不渲染
    return ""


def messages_to_markdown(session, messages):
    """将完整会话渲染为 Markdown。"""
    title = session.get("title", "Untitled")
    sid = session.get("id", "")
    directory = session.get("directory", "")
    created = session.get("time_created", 0)
    msg_count = session.get("msg_count", 0)
    created_str = datetime.fromtimestamp(created / 1000).strftime("%Y-%m-%d %H:%M:%S") if created else "?"

    lines = [
        f"# {title}",
        f"> 会话 `{sid}` · 目录 `{directory}` · {created_str} · {msg_count} 条消息",
        "",
        "---",
        "",
    ]

    # 按 message 分组渲染
    for msg in messages:
        role = msg.get("role", "")
        model = msg.get("model", "")

        if role == "user":
            # 只收集 text/file 类型的 parts（用户消息里不应有 tool，但以防万一）
            user_parts = []
            for p in msg.get("parts", []):
                pt = p.get("type", "")
                if pt == "text":
                    text = strip_system_reminders(p.get("text", ""))
                    if text:
                        user_parts.append(text)
                elif pt == "file":
                    md = part_to_md(p)
                    if md:
                        user_parts.append(md)
            if not user_parts:
                continue
            lines.append(f"## User")
            lines.append("")
            lines.append("\n".join(user_parts))
            lines.append("")

        elif role == "assistant":
            # 收集 reasoning, text, tool, file 等
            assistant_parts = []
            for p in msg.get("parts", []):
                pt = p.get("type", "")
                if pt in ("step-start", "step-finish"):
                    continue
                md = part_to_md(p)
                if md:
                    assistant_parts.append(md)
            if not assistant_parts:
                continue
            model_label = f" [{model}]" if model else ""
            lines.append(f"## Assistant{model_label}")
            lines.append("")
            lines.append("\n\n".join(assistant_parts))
            lines.append("")

    return "\n".join(lines)

# ---------------------------------------------------------------------------
# HTTP 服务
# ---------------------------------------------------------------------------

def safe_filename(title):
    """将标题转为安全的文件名（跨平台）。"""
    # Windows 禁止的字符: \ / : * ? " < > |
    name = re.sub(r'[\\/:*?"<>|\n\r]', '_', title)
    return name[:80].strip("_ ") or "session"


class Handler(BaseHTTPRequestHandler):
    """请求处理器。"""

    def log_message(self, fmt, *args):
        # 静默日志（不需要刷屏）
        pass

    def _json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, html, status=200):
        body = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            self._html(PAGE_HTML)
        elif path == "/api/sessions":
            try:
                qs = parsed.query or ""
                include_sub = "include_subagents=1" in qs
                conn = get_db()
                sessions = get_sessions(conn, include_subagents=include_sub)
                conn.close()
                self._json(sessions)
            except Exception as e:
                self._json({"error": str(e)}, 500)
        elif path.startswith("/api/session/"):
            sid = urllib.parse.unquote(path[len("/api/session/"):])
            # /api/session/<id>/markdown
            if sid.endswith("/markdown"):
                sid = sid[:-len("/markdown")]
                try:
                    conn = get_db()
                    sessions = get_sessions(conn)
                    session = next((s for s in sessions if s["id"] == sid), None)
                    if not session:
                        conn.close()
                        self._json({"error": "not found"}, 404)
                        return
                    messages = get_session_messages(conn, sid)
                    conn.close()
                    md = messages_to_markdown(session, messages)
                    self._html(md)
                except Exception as e:
                    self._json({"error": str(e)}, 500)
            else:
                try:
                    conn = get_db()
                    messages = get_session_messages(conn, sid)
                    conn.close()
                    self._json(messages)
                except Exception as e:
                    self._json({"error": str(e)}, 500)
        else:
            self._html("Not Found", 404)


# ---------------------------------------------------------------------------
# 前端 HTML（内联 CSS + 原生 JS，跨平台）
# ---------------------------------------------------------------------------

PAGE_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>ZCode Sessions</title>
<style>
* { margin:0; padding:0; box-sizing:border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background:#0d1117; color:#c9d1d9; height:100vh; display:flex; flex-direction:column; }
.header { padding:12px 20px; background:#161b22; border-bottom:1px solid #30363d; display:flex; align-items:center; gap:12px; flex-shrink:0; }
.header h1 { font-size:16px; font-weight:600; color:#58a6ff; }
.header .badge { font-size:11px; background:#1f6feb33; color:#58a6ff; padding:2px 8px; border-radius:12px; }
.search-box { flex:1; max-width:400px; position:relative; }
.search-box input { width:100%; padding:6px 12px 6px 32px; background:#0d1117; border:1px solid #30363d; border-radius:6px; color:#c9d1d9; font-size:13px; outline:none; }
.search-box input:focus { border-color:#58a6ff; }
.search-box::before { content:'\2315'; position:absolute; left:10px; top:50%; transform:translateY(-50%); font-size:12px; color:#6e7681; }
.btn { padding:5px 12px; border-radius:6px; border:1px solid #30363d; background:#21262d; color:#c9d1d9; font-size:12px; cursor:pointer; }
.btn:hover { background:#30363d; border-color:#8b949e; }
.btn-primary { background:#238636; border-color:#2ea043; color:#fff; }
.btn-primary:hover { background:#2ea043; }
.toggle-label { font-size:12px; color:#8b949e; cursor:pointer; white-space:nowrap; display:flex; align-items:center; gap:4px; }
.toggle-label input { cursor:pointer; }

.main { display:flex; flex:1; overflow:hidden; }

/* 左栏 */
.sidebar { width:360px; min-width:280px; border-right:1px solid #30363d; display:flex; flex-direction:column; background:#0d1117; overflow:hidden; }
.session-list { flex:1; overflow-y:auto; }
.session-item { padding:10px 16px; border-bottom:1px solid #21262d; cursor:pointer; transition:background .15s; }
.session-item:hover { background:#161b22; }
.session-item.active { background:#161b22; border-left:3px solid #58a6ff; }
.session-item .title { font-size:14px; font-weight:500; color:#e6edf3; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.session-item .meta { font-size:11px; color:#8b949e; margin-top:4px; display:flex; gap:8px; }
.session-item .preview { font-size:12px; color:#6e7681; margin-top:4px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.session-item.sub-item { opacity:0.7; padding-left:28px; border-left:3px solid #30363d; }
.session-item.sub-item:hover { opacity:1; }
.sub-tag { font-size:10px; background:#3d1f6e33; color:#a371f7; padding:1px 6px; border-radius:8px; }

/* 右栏 */
.content { flex:1; display:flex; flex-direction:column; overflow:hidden; }
.content-header { padding:12px 20px; border-bottom:1px solid #30363d; flex-shrink:0; display:flex; justify-content:space-between; align-items:center; }
.content-header .title { font-size:15px; font-weight:600; color:#e6edf3; }
.content-header .actions { display:flex; gap:8px; }

.preview-area { flex:1; overflow-y:auto; padding:20px; }
.preview-area .placeholder { color:#6e7681; text-align:center; margin-top:40%; font-size:14px; }

/* Markdown 渲染样式 */
.md h1 { font-size:22px; color:#e6edf3; margin-bottom:12px; padding-bottom:8px; border-bottom:1px solid #30363d; }
.md h2 { font-size:16px; color:#58a6ff; margin:20px 0 8px; }
.md .meta-line { font-size:12px; color:#8b949e; font-style:italic; margin-bottom:8px; }
.md blockquote { border-left:3px solid #30363d; padding:4px 12px; color:#8b949e; font-size:13px; margin-bottom:16px; }
.md p { line-height:1.7; margin:4px 0; font-size:14px; }
.md code { background:#161b22; padding:2px 6px; border-radius:4px; font-size:13px; color:#e6edf3; }
.md pre { background:#161b22; padding:12px; border-radius:6px; overflow-x:auto; margin:8px 0; border:1px solid #30363d; }
.md pre code { background:none; padding:0; }
.md details { background:#161b22; border:1px solid #30363d; border-radius:6px; margin:8px 0; padding:0; }
.md summary { padding:8px 12px; cursor:pointer; font-size:13px; color:#8b949e; font-weight:500; }
.md summary:hover { color:#c9d1d9; }
.md details[open] summary { border-bottom:1px solid #30363d; }
.md details .detail-body { padding:8px 12px; font-size:13px; }
.md hr { border:none; border-top:1px solid #30363d; margin:16px 0; }
.md em { color:#8b949e; }

/* 吐司通知 */
.toast { position:fixed; bottom:24px; right:24px; background:#238636; color:#fff; padding:8px 16px; border-radius:8px; font-size:13px; opacity:0; transition:opacity .3s; pointer-events:none; }
.toast.show { opacity:1; }

/* 滚动条 */
::-webkit-scrollbar { width:6px; }
::-webkit-scrollbar-track { background:transparent; }
::-webkit-scrollbar-thumb { background:#30363d; border-radius:3px; }
::-webkit-scrollbar-thumb:hover { background:#484f58; }
</style>
</head>
<body>

<div class="header">
  <h1>ZCode Sessions</h1>
  <span class="badge" id="countBadge">0 sessions</span>
  <div class="search-box">
    <input type="text" id="searchInput" placeholder="Search sessions..." />
  </div>
  <label class="toggle-label"><input type="checkbox" id="toggleSubagents" onchange="loadSessions()"> Show sub-agents</label>
  <button class="btn" onclick="loadSessions()">Refresh</button>
</div>

<div class="main">
  <div class="sidebar">
    <div class="session-list" id="sessionList"></div>
  </div>
  <div class="content">
    <div class="content-header" id="contentHeader" style="display:none;">
      <div class="title" id="contentTitle"></div>
      <div class="actions">
        <button class="btn" onclick="copyMarkdown()">Copy MD</button>
        <button class="btn btn-primary" onclick="downloadMarkdown()">Download .md</button>
      </div>
    </div>
    <div class="preview-area" id="previewArea">
      <div class="placeholder">Select a session to browse</div>
    </div>
  </div>
</div>

<div class="toast" id="toast"></div>

<script>
const API = '';
let allSessions = [];
let currentSession = null;
let currentMessages = null;

/* --- 路径显示：跨平台，保留最后 2-3 段 --- */
function shortDir(d) {
  if (!d) return '';
  const sep = d.includes('\\') ? '\\' : '/';
  const parts = d.replace(/[\\\/]$/, '').split(sep);
  return parts.slice(-3).join(sep);
}

/* --- 相对时间 --- */
function relTime(ms) {
  if (!ms) return '';
  const diff = Date.now() - ms;
  const m = Math.floor(diff / 60000);
  if (m < 1) return 'just now';
  if (m < 60) return m + 'm ago';
  const h = Math.floor(m / 60);
  if (h < 24) return h + 'h ago';
  const d = Math.floor(h / 24);
  if (d < 30) return d + 'd ago';
  return new Date(ms).toLocaleDateString();
}

/* --- 加载会话列表 --- */
async function loadSessions() {
  try {
    const showSub = document.getElementById('toggleSubagents').checked;
    const url = API + '/api/sessions' + (showSub ? '?include_subagents=1' : '');
    const res = await fetch(url);
    allSessions = await res.json();
    document.getElementById('countBadge').textContent = allSessions.length + ' sessions';
    renderSessionList();
  } catch(e) {
    showToast('Failed to load: ' + e.message);
  }
}

function renderSessionList() {
  const q = document.getElementById('searchInput').value.toLowerCase();
  const list = document.getElementById('sessionList');
  const filtered = allSessions.filter(s =>
    s.title.toLowerCase().includes(q) || s.directory.toLowerCase().includes(q)
  );

  if (!filtered.length) {
    list.innerHTML = '<div style="padding:20px;color:#6e7681;text-align:center;">No matching sessions</div>';
    return;
  }

  list.innerHTML = filtered.map(s => {
    const time = relTime(s.time_updated || s.time_created);
    const active = currentSession && currentSession.id === s.id ? ' active' : '';
    const preview = escHtml(s.preview);
    const isSub = s.task_type === 'subagent_child';
    const subCls = isSub ? ' sub-item' : '';
    const subTag = isSub ? '<span class="sub-tag">sub-agent</span>' : '';
    return '<div class="session-item' + active + subCls + '" onclick="selectSession(\'' + s.id + '\')" title="' + escHtml(s.directory) + '">'
      + '<div class="title">' + escHtml(s.title) + '</div>'
      + '<div class="meta">' + subTag + '<span>' + s.msg_count + ' msgs</span><span>' + shortDir(s.directory) + '</span><span>' + time + '</span></div>'
      + (preview ? '<div class="preview">' + preview + '</div>' : '')
      + '</div>';
  }).join('');
}

/* --- 选中会话 --- */
async function selectSession(id) {
  try {
    const res = await fetch(API + '/api/session/' + encodeURIComponent(id));
    currentMessages = await res.json();
    currentSession = allSessions.find(s => s.id === id);
    renderSessionList();
    document.getElementById('contentHeader').style.display = 'flex';
    document.getElementById('contentTitle').textContent = currentSession.title;
    renderPreview();
  } catch(e) {
    showToast('Failed to load session: ' + e.message);
  }
}

/* --- Markdown 生成（前端，与后端逻辑一致） --- */
function generateMarkdown(session, messages) {
  var MAX_TOOL_OUTPUT = 20000;

  function truncate(s, max) {
    max = max || MAX_TOOL_OUTPUT;
    if (s.length <= max) return s;
    return s.slice(0, max) + '\n\n... (truncated, ' + s.length + ' chars)';
  }

  function stripSystemReminders(text) {
    return text.replace(/<system-reminder>[\s\S]*?<\/system-reminder>/g, '').trim();
  }

  function partToMd(p) {
    var t = p.type || '';
    if (t === 'text') return p.text || '';
    if (t === 'reasoning') {
      var text = p.text || '';
      if (!text) return '';
      return '<details><summary>Thinking</summary>\n\n' + truncate(text, 3000) + '\n</details>';
    }
    if (t === 'tool') {
      var name = p.tool || 'unknown';
      var state = p.state || {};
      var status = state.status || '';
      var inp = state.input;
      var output = state.output;
      var s = '<details><summary>Tool: ' + name;
      if (status) s += ' (' + status + ')';
      s += '</summary>\n';
      if (inp) {
        s += '**Args:**\n```json\n' + truncate(JSON.stringify(inp, null, 2), 1000) + '\n```\n';
      }
      if (output !== undefined && output !== null && output !== '') {
        var outStr = typeof output === 'string' ? output : JSON.stringify(output, null, 2);
        s += '**Output:**\n```\n' + truncate(outStr) + '\n```\n';
      }
      s += '</details>';
      return s;
    }
    if (t === 'file') {
      var fn = p.filename || 'attachment';
      var mime = p.mime || '';
      var src = p.source || {};
      var path = src.path || (src.text && src.text.value) || '';
      if (path) return 'File: `' + fn + '` (' + mime + ')\n  Path: `' + path + '`';
      return 'File: `' + fn + '` (' + mime + ')';
    }
    if (t === 'compaction') {
      var reason = p.compactReason || '';
      var phase = p.phase || '';
      var pre = p.preCompactTokenCount || '';
      var post = p.postCompactTokenCount || '';
      return '---\n*Context compaction (' + reason + ', ' + phase + ') -- ' + pre + ' -> ' + post + ' tokens*\n---';
    }
    return '';
  }

  function fmtTime(ms) {
    if (!ms) return '?';
    var d = new Date(ms);
    return d.getFullYear() + '-' +
      String(d.getMonth()+1).padStart(2,'0') + '-' +
      String(d.getDate()).padStart(2,'0') + ' ' +
      String(d.getHours()).padStart(2,'0') + ':' +
      String(d.getMinutes()).padStart(2,'0') + ':' +
      String(d.getSeconds()).padStart(2,'0');
  }
  var title = session.title || 'Untitled';
  var sid = session.id || '';
  var dir = session.directory || '';
  var created = session.time_created || 0;
  var msgCount = session.msg_count || 0;

  var lines = [
    '# ' + title,
    '> Session `' + sid + '` · Dir `' + dir + '` · ' + fmtTime(created) + ' · ' + msgCount + ' messages',
    '',
    '---',
    '',
  ];

  for (var i = 0; i < messages.length; i++) {
    var msg = messages[i];
    var role = msg.role || '';
    var model = msg.model || '';

    if (role === 'user') {
      var userParts = [];
      var parts = msg.parts || [];
      for (var j = 0; j < parts.length; j++) {
        var p = parts[j];
        var pt = p.type || '';
        if (pt === 'text') {
          var text = stripSystemReminders(p.text || '');
          if (text) userParts.push(text);
        } else if (pt === 'file') {
          var md = partToMd(p);
          if (md) userParts.push(md);
        }
      }
      if (!userParts.length) continue;
      lines.push('## User');
      lines.push('');
      lines.push(userParts.join('\n'));
      lines.push('');
    } else if (role === 'assistant') {
      var aParts = [];
      var parts = msg.parts || [];
      for (var j = 0; j < parts.length; j++) {
        var p = parts[j];
        var pt = p.type || '';
        if (pt === 'step-start' || pt === 'step-finish') continue;
        var md = partToMd(p);
        if (md) aParts.push(md);
      }
      if (!aParts.length) continue;
      var modelLabel = model ? ' [' + model + ']' : '';
      lines.push('## Assistant' + modelLabel);
      lines.push('');
      lines.push(aParts.join('\n\n'));
      lines.push('');
    }
  }
  return lines.join('\n');
}

/* --- HTML 预览渲染 --- */
function renderPreview() {
  if (!currentSession || !currentMessages) return;
  var md = generateMarkdown(currentSession, currentMessages);
  document.getElementById('previewArea').innerHTML =
    '<div class="md">' + markdownToHtml(md) + '</div>';
}

function markdownToHtml(md) {
  var html = escHtml(md);

  /* 1. Protect code blocks: extract them first so inner content isn't mangled */
  var codeBlocks = [];
  html = html.replace(/```(\w*)\n([\s\S]*?)```/g, function(m, lang, code) {
    codeBlocks.push('<pre><code>' + code + '</code></pre>');
    return '\x00CB' + (codeBlocks.length - 1) + '\x00';
  });

  /* 2. Protect inline code */
  var inlines = [];
  html = html.replace(/`([^`]+)`/g, function(m, code) {
    inlines.push('<code>' + code + '</code>');
    return '\x00IC' + (inlines.length - 1) + '\x00';
  });

  /* 3. Headings (h4 before h3 before h2 before h1) */
  html = html.replace(/^#### (.+)$/gm, '<h4>$1</h4>');
  html = html.replace(/^### (.+)$/gm, '<h3>$1</h3>');
  html = html.replace(/^## (.+)$/gm, function(m, p1) { return '<h2>' + p1.replace(/\*([^*]+)\*/g, '<em>$1</em>') + '</h2>'; });
  html = html.replace(/^# (.+)$/gm, '<h1>$1</h1>');

  /* 4. Blockquote */
  html = html.replace(/^(&gt;.+)$/gm, '<blockquote>$1</blockquote>');

  /* 5. Horizontal rule */
  html = html.replace(/^---$/gm, '<hr>');

  /* 6. Bold */
  html = html.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');

  /* 7. Italic */
  html = html.replace(/\*([^*\n]+)\*/g, '<em>$1</em>');

  /* 8. Details/summary (raw HTML tags escaped by escHtml, restore them) */
  html = html.replace(/&lt;details&gt;&lt;summary&gt;(.*?)&lt;\/summary&gt;\n\n([\s\S]*?)\n&lt;\/details&gt;/g,
    '<details><summary>$1</summary><div class="detail-body">$2</div></details>');
  html = html.replace(/&lt;details&gt;&lt;summary&gt;(.*?)&lt;\/summary&gt;/g, '<details><summary>$1</summary>');
  html = html.replace(/&lt;\/details&gt;/g, '</details>');

  /* 9. Paragraphs */
  html = html.replace(/\n\n(?!<)/g, '</p><p>');
  html = '<p>' + html + '</p>';

  /* 10. Clean empty paragraphs */
  html = html.replace(/<p>\s*<\/p>/g, '');
  html = html.replace(/<p>(<(h[1-4]|blockquote|hr|details|pre))/g, '$1');
  html = html.replace(/(<\/(h[1-4]|blockquote|details|pre)>)<\/p>/g, '$1');

  /* 11. Restore code blocks and inline code */
  for (var i = 0; i < codeBlocks.length; i++) {
    html = html.replace('\x00CB' + i + '\x00', codeBlocks[i]);
  }
  for (var i = 0; i < inlines.length; i++) {
    html = html.replace('\x00IC' + i + '\x00', inlines[i]);
  }

  return html;
}

/* --- 复制/下载 --- */
async function copyMarkdown() {
  if (!currentSession || !currentMessages) return;
  var md = generateMarkdown(currentSession, currentMessages);
  try {
    await navigator.clipboard.writeText(md);
    showToast('Copied to clipboard');
  } catch(e) {
    showToast('Copy failed: ' + e.message);
  }
}

function downloadMarkdown() {
  if (!currentSession || !currentMessages) return;
  var md = generateMarkdown(currentSession, currentMessages);
  var filename = safeFilename(currentSession.title) + '.md';
  var blob = new Blob([md], { type: 'text/markdown;charset=utf-8' });
  var url = URL.createObjectURL(blob);
  var a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
  showToast('Downloaded ' + filename);
}

function safeFilename(title) {
  return title.replace(/[\\/:*?"<>|\n\r]/g, '_').slice(0, 80).replace(/^_+|_+$/g, '') || 'session';
}

function escHtml(s) {
  if (!s) return '';
  return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

function showToast(msg) {
  var el = document.getElementById('toast');
  el.textContent = msg;
  el.classList.add('show');
  setTimeout(function() { el.classList.remove('show'); }, 2000);
}

/* --- 初始化 --- */
document.getElementById('searchInput').addEventListener('input', renderSessionList);
loadSessions();
</script>
</body>
</html>"""

# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def open_browser(url):
    """跨平台打开浏览器。"""
    try:
        webbrowser.open(url)
    except Exception:
        # Windows 下 webbrowser 偶尔失败，兜底用 os.startfile
        if platform.system() == "Windows":
            try:
                os.startfile(url)  # noqa: Windows-only
            except Exception:
                print(f"  请手动打开: {url}")


def main():
    global PORT, NO_BROWSER
    import argparse
    parser = argparse.ArgumentParser(description="ZCode Sessions Browser")
    parser.add_argument("--port", type=int, default=9527, help="Server port (default: 9527)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the web browser automatically")
    args = parser.parse_args()

    PORT = args.port
    NO_BROWSER = args.no_browser

    print(f"Database: {DB_PATH}")
    if not os.path.exists(DB_PATH):
        print("ERROR: Database not found. Please run zcode CLI at least once.")
        sys.exit(1)

    server = HTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://localhost:{PORT}"
    print(f"ZCode Sessions Browser running: {url}")
    print("Press Ctrl+C to stop\n")

    if not NO_BROWSER:
        open_browser(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
        server.server_close()


if __name__ == "__main__":
    main()
