#!/usr/bin/env python3
"""
Antigravity Sessions Browser
============================
A zero-dependency local web application to search, browse, view, and export 
all your Antigravity conversation sessions.

Usage:
  python antigravity_sessions.py
"""

import json
import os
import re
import glob
import webbrowser
import urllib.parse
from datetime import datetime
from http.server import HTTPServer, BaseHTTPRequestHandler

PORT = 9528

def find_brain_dir():
    """Locate the Antigravity brain directory on Windows/macOS/Linux."""
    home = os.path.expanduser("~")
    # Windows default path
    windows_path = os.path.join(home, ".gemini", "antigravity", "brain")
    if os.path.isdir(windows_path):
        return windows_path
    
    # Generic fallback
    fallback = os.path.join(home, ".gemini", "antigravity", "brain")
    return fallback

BRAIN_DIR = find_brain_dir()

def get_sessions(include_subagents=False):
    """Scans the brain directory and reads metadata from transcript.jsonl files."""
    sessions = []
    if not os.path.isdir(BRAIN_DIR):
        return sessions

    for folder in os.listdir(BRAIN_DIR):
        folder_path = os.path.join(BRAIN_DIR, folder)
        if not os.path.isdir(folder_path) or folder == "tempmediaStorage":
            continue
        
        # We check for either transcript.jsonl or transcript_full.jsonl
        log_path = os.path.join(folder_path, ".system_generated", "logs", "transcript.jsonl")
        if not os.path.isfile(log_path):
            continue
        
        try:
            stat = os.stat(log_path)
            time_updated = stat.st_mtime * 1000 # ms
            time_created = stat.st_ctime * 1000 # ms
            
            title = "Untitled Conversation"
            preview = ""
            msg_count = 0
            first_user_input = None
            is_subagent = False
            
            with open(log_path, 'r', encoding='utf-8') as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        step = json.loads(line)
                        step_type = step.get("type")
                        
                        # Check timestamp from records
                        created_at_str = step.get("created_at")
                        if created_at_str:
                            # Parse ISO 8601 string
                            dt = datetime.strptime(created_at_str.replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S%z")
                            ts_ms = dt.timestamp() * 1000
                            if ts_ms < time_created:
                                time_created = ts_ms
                            if ts_ms > time_updated:
                                time_updated = ts_ms
                                
                        if step_type == "USER_INPUT":
                            msg_count += 1
                            if first_user_input is None:
                                first_user_input = step.get("content", "")
                        
                        # Infer if it's a subagent from prompts/system rules
                        if "subagent" in step.get("content", "").lower() or "subagent" in step.get("thinking", "").lower():
                            is_subagent = True
                    except Exception:
                        pass
            
            if not include_subagents and is_subagent and folder.startswith("subagent-"):
                continue

            if first_user_input:
                # Clean up <USER_REQUEST> tags
                req_match = re.search(r"<USER_REQUEST>(.*?)</USER_REQUEST>", first_user_input, re.DOTALL)
                if req_match:
                    clean_text = req_match.group(1).strip()
                else:
                    clean_text = first_user_input.strip()
                
                title = clean_text[:60] + "..." if len(clean_text) > 60 else clean_text
                preview = clean_text[:120]
            else:
                title = f"Convo: {folder[:8]}"
                preview = "No user inputs recorded."

            sessions.append({
                "id": folder,
                "title": title,
                "time_created": time_created,
                "time_updated": time_updated,
                "msg_count": msg_count,
                "preview": preview,
                "is_subagent": is_subagent
            })
        except Exception as e:
            print(f"Error parsing conversation folder {folder}: {e}")

    # Sort descending by updated time
    sessions.sort(key=lambda x: x["time_updated"], reverse=True)
    return sessions

def get_session_messages(session_id):
    """Returns all transcript steps for a given session ID."""
    folder_path = os.path.join(BRAIN_DIR, session_id)
    # Prefer full transcript if available, fallback to default
    log_path_full = os.path.join(folder_path, ".system_generated", "logs", "transcript_full.jsonl")
    log_path_norm = os.path.join(folder_path, ".system_generated", "logs", "transcript.jsonl")
    
    log_path = log_path_full if os.path.isfile(log_path_full) else log_path_norm
    if not os.path.isfile(log_path):
        return []
        
    steps = []
    with open(log_path, 'r', encoding='utf-8') as f:
        for line in f:
            if not line.strip():
                continue
            try:
                steps.append(json.loads(line))
            except Exception:
                pass
    return steps

def generate_markdown(session_id):
    """Compiles the session history into a single Markdown file."""
    sessions = get_sessions(include_subagents=True)
    session = next((s for s in sessions if s["id"] == session_id), None)
    if not session:
        return "# Session Not Found"
        
    steps = get_session_messages(session_id)
    title = session.get("title", "Untitled Conversation")
    created_str = datetime.fromtimestamp(session["time_created"] / 1000).strftime("%Y-%m-%d %H:%M:%S")
    
    md_lines = [
        f"# {title}",
        f"> Session ID: `{session_id}` · Created: {created_str} · {session['msg_count']} User Turn(s)",
        "",
        "---",
        ""
    ]
    
    for step in steps:
        stype = step.get("type")
        content = step.get("content", "")
        
        if stype == "USER_INPUT":
            # Strip XML tag wrappers
            content_clean = re.sub(r"<USER_REQUEST>(.*?)</USER_REQUEST>", r"\1", content, flags=re.DOTALL).strip()
            content_clean = re.sub(r"<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>", "", content_clean, flags=re.DOTALL).strip()
            content_clean = re.sub(r"<USER_SETTINGS_CHANGE>.*?</USER_SETTINGS_CHANGE>", "", content_clean, flags=re.DOTALL).strip()
            
            md_lines.append("## 🧑 User")
            md_lines.append("")
            md_lines.append(content_clean)
            md_lines.append("")
            
        elif stype == "PLANNER_RESPONSE":
            md_lines.append("## 🤖 Antigravity Assistant")
            md_lines.append("")
            
            thinking = step.get("thinking", "")
            if thinking:
                md_lines.append("<details>")
                md_lines.append("<summary>💭 Thought Process</summary>")
                md_lines.append("")
                md_lines.append(thinking)
                md_lines.append("")
                md_lines.append("</details>")
                md_lines.append("")
                
            md_lines.append(content)
            md_lines.append("")
            
            tool_calls = step.get("tool_calls", [])
            if tool_calls:
                md_lines.append("### 🔧 Tool Calls")
                for tc in tool_calls:
                    name = tc.get("name")
                    args = tc.get("args", {})
                    args_str = json.dumps(args, indent=2, ensure_ascii=False)
                    md_lines.append(f"- **Tool**: `{name}`")
                    md_lines.append("  ```json")
                    md_lines.append(args_str)
                    md_lines.append("  ```")
                md_lines.append("")
                
        elif stype in ("LIST_DIRECTORY", "VIEW_FILE", "RUN_COMMAND", "GREP_SEARCH", "SEARCH_WEB", "CODE_ACTION"):
            md_lines.append(f"<details>")
            md_lines.append(f"<summary>🔧 Tool Output: {stype}</summary>")
            md_lines.append("")
            md_lines.append("```")
            md_lines.append(content)
            md_lines.append("```")
            md_lines.append("</details>")
            md_lines.append("")
            
    return "\n".join(md_lines)

class AntigravityBrowserHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass # Suppress command line logging clutter
        
    def _send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        
    def _send_html(self, html_str, status=200):
        body = html_str.encode('utf-8')
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path
        
        if path == "/" or path == "/index.html":
            self._send_html(HTML_TEMPLATE)
        elif path == "/api/sessions":
            try:
                query = urllib.parse.parse_qs(url.query)
                include_sub = query.get("include_sub", ["0"])[0] == "1"
                sessions = get_sessions(include_subagents=include_sub)
                self._send_json({"brain_dir": BRAIN_DIR, "sessions": sessions})
            except Exception as e:
                self._send_json({"error": str(e)}, 500)
        elif path.startswith("/api/session/"):
            session_id = path[len("/api/session/"):]
            if session_id.endswith("/markdown"):
                session_id = session_id[:-len("/markdown")]
                try:
                    md_content = generate_markdown(session_id)
                    self.send_response(200)
                    self.send_header("Content-Type", "text/markdown; charset=utf-8")
                    self.send_header("Content-Disposition", f'attachment; filename="session_{session_id}.md"')
                    self.end_headers()
                    self.wfile.write(md_content.encode('utf-8'))
                except Exception as e:
                    self._send_json({"error": str(e)}, 500)
            else:
                try:
                    steps = get_session_messages(session_id)
                    self._send_json({"steps": steps})
                except Exception as e:
                    self._send_json({"error": str(e)}, 500)
        else:
            self._send_html("<h1>404 Not Found</h1>", 404)

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Antigravity Session Browser</title>
    <!-- Outfit Font & Gitsource styled theme -->
    <link href="https://fonts.googleapis.com/css2?family=Outfit:wght@300;400;500;600;700&family=Fira+Code:wght@400;500&display=swap" rel="stylesheet">
    <!-- Marked.js Markdown Parser -->
    <script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
    <!-- Prism.js Syntax Highlighter -->
    <link href="https://cdn.jsdelivr.net/npm/prismjs@1.29.0/themes/prism-tomorrow.min.css" rel="stylesheet">
    <script src="https://cdn.jsdelivr.net/npm/prismjs@1.29.0/components/prism-core.min.js"></script>
    <script src="https://cdn.jsdelivr.net/npm/prismjs@1.29.0/plugins/autoloader/prism-autoloader.min.js"></script>
    <style>
        :root {
            --bg-main: #070a13;
            --bg-sidebar: #0e1322;
            --bg-card: #141b2f;
            --bg-card-hover: #1c253f;
            --bg-active: #232e4d;
            --accent: #00d2ff;
            --accent-grad: linear-gradient(135deg, #00d2ff 0%, #7928ca 100%);
            --border: #1f2a45;
            --text-main: #e2e8f0;
            --text-secondary: #94a3b8;
            --text-dim: #64748b;
            --user-bubble: #1e293b;
            --assistant-bubble: #111827;
            --terminal-bg: #0b0f19;
        }

        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
        }

        body {
            font-family: 'Outfit', sans-serif;
            background-color: var(--bg-main);
            color: var(--text-main);
            height: 100vh;
            display: flex;
            overflow: hidden;
        }

        /* Sidebar Styling */
        .sidebar {
            width: 360px;
            background-color: var(--bg-sidebar);
            border-right: 1px solid var(--border);
            display: flex;
            flex-direction: column;
            flex-shrink: 0;
        }

        .sidebar-header {
            padding: 24px;
            border-bottom: 1px solid var(--border);
        }

        .logo {
            font-size: 20px;
            font-weight: 700;
            background: var(--accent-grad);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            margin-bottom: 4px;
            display: flex;
            align-items: center;
            gap: 8px;
        }

        .logo span {
            font-size: 24px;
        }

        .db-path {
            font-size: 11px;
            color: var(--text-dim);
            word-break: break-all;
            margin-top: 6px;
        }

        .search-area {
            padding: 16px 24px;
            display: flex;
            flex-direction: column;
            gap: 12px;
            border-bottom: 1px solid var(--border);
        }

        .search-input {
            width: 100%;
            background-color: var(--bg-main);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 10px 14px;
            color: var(--text-main);
            font-family: inherit;
            font-size: 14px;
            outline: none;
            transition: border-color 0.2s;
        }

        .search-input:focus {
            border-color: var(--accent);
        }

        .filters {
            display: flex;
            align-items: center;
            justify-content: space-between;
        }

        .filter-label {
            font-size: 12px;
            color: var(--text-secondary);
            display: flex;
            align-items: center;
            gap: 6px;
            cursor: pointer;
        }

        .refresh-btn {
            background: var(--bg-card);
            border: 1px solid var(--border);
            color: var(--text-main);
            padding: 6px 12px;
            border-radius: 6px;
            font-size: 12px;
            cursor: pointer;
            display: flex;
            align-items: center;
            gap: 4px;
            transition: all 0.2s;
        }

        .refresh-btn:hover {
            background: var(--bg-card-hover);
            border-color: var(--accent);
        }

        .session-list {
            flex: 1;
            overflow-y: auto;
            padding: 12px;
            display: flex;
            flex-direction: column;
            gap: 8px;
        }

        .session-list::-webkit-scrollbar {
            width: 6px;
        }
        .session-list::-webkit-scrollbar-thumb {
            background-color: var(--border);
            border-radius: 3px;
        }

        .session-card {
            background-color: var(--bg-card);
            border: 1px solid var(--border);
            border-radius: 10px;
            padding: 14px;
            cursor: pointer;
            transition: all 0.2s ease-in-out;
            position: relative;
            overflow: hidden;
            flex-shrink: 0; /* Prevents cards from squishing under flex container */
        }

        .session-card::before {
            content: '';
            position: absolute;
            left: 0;
            top: 0;
            bottom: 0;
            width: 4px;
            background: var(--accent-grad);
            opacity: 0;
            transition: opacity 0.2s;
        }

        .session-card:hover {
            background-color: var(--bg-card-hover);
            transform: translateY(-1px);
        }

        .session-card.active {
            background-color: var(--bg-active);
            border-color: var(--accent);
        }

        .session-card.active::before {
            opacity: 1;
        }

        .card-header {
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            margin-bottom: 6px;
            gap: 8px;
        }

        .card-title {
            font-size: 14px;
            font-weight: 600;
            line-height: 1.3;
            color: var(--text-main);
            display: -webkit-box;
            -webkit-line-clamp: 2;
            -webkit-box-orient: vertical;
            overflow: hidden;
        }

        .card-meta {
            display: flex;
            justify-content: space-between;
            align-items: center;
            font-size: 11px;
            color: var(--text-dim);
            margin-top: 8px;
        }

        .msg-badge {
            background: #00d2ff22;
            color: var(--accent);
            border: 1px solid #00d2ff44;
            padding: 1px 6px;
            border-radius: 10px;
            font-weight: 500;
        }

        .subagent-badge {
            background: #7928ca22;
            color: #b388ff;
            border: 1px solid #7928ca44;
            padding: 1px 6px;
            border-radius: 10px;
            font-weight: 500;
            margin-left: 4px;
        }

        /* Detail View Panel */
        .detail-panel {
            flex: 1;
            display: flex;
            flex-direction: column;
            background-color: var(--bg-main);
            overflow: hidden;
            position: relative;
        }

        .welcome-view {
            flex: 1;
            display: flex;
            flex-direction: column;
            align-items: center;
            justify-content: center;
            color: var(--text-secondary);
            gap: 16px;
        }

        .welcome-view span {
            font-size: 64px;
            animation: bounce 2s infinite;
        }

        @keyframes bounce {
            0%, 100% { transform: translateY(0); }
            50% { transform: translateY(-10px); }
        }

        .detail-header {
            padding: 20px 32px;
            background-color: var(--bg-sidebar);
            border-bottom: 1px solid var(--border);
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-shrink: 0;
        }

        .detail-title-area {
            max-width: 70%;
        }

        .detail-title {
            font-size: 18px;
            font-weight: 600;
            color: var(--text-main);
            margin-bottom: 4px;
        }

        .detail-subtitle {
            font-size: 12px;
            color: var(--text-dim);
            word-break: break-all;
        }

        .actions {
            display: flex;
            gap: 8px;
        }

        .btn {
            padding: 8px 16px;
            border-radius: 8px;
            font-size: 13px;
            font-weight: 500;
            cursor: pointer;
            display: flex;
            align-items: center;
            gap: 6px;
            transition: all 0.2s;
            outline: none;
            border: 1px solid var(--border);
        }

        .btn-secondary {
            background-color: var(--bg-card);
            color: var(--text-main);
        }

        .btn-secondary:hover {
            background-color: var(--bg-card-hover);
            border-color: var(--accent);
        }

        .btn-primary {
            background: var(--accent-grad);
            border: none;
            color: white;
        }

        .btn-primary:hover {
            opacity: 0.9;
            transform: translateY(-1px);
        }

        .thread-container {
            flex: 1;
            overflow-y: auto;
            padding: 32px;
            display: flex;
            flex-direction: column;
            gap: 24px;
        }

        .thread-container::-webkit-scrollbar {
            width: 8px;
        }
        .thread-container::-webkit-scrollbar-thumb {
            background-color: var(--border);
            border-radius: 4px;
        }

        /* Message Bubbles & Rendering */
        .message-block {
            display: flex;
            flex-direction: column;
            max-width: 900px;
            margin: 0 auto;
            width: 100%;
        }

        .msg-role-header {
            font-size: 12px;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 1px;
            color: var(--text-dim);
            margin-bottom: 8px;
            display: flex;
            align-items: center;
            gap: 6px;
        }

        .msg-role-header .icon {
            font-size: 16px;
        }

        .msg-bubble {
            border-radius: 12px;
            padding: 20px 24px;
            line-height: 1.6;
            font-size: 15px;
            border: 1px solid var(--border);
        }

        .message-block.user .msg-bubble {
            background-color: var(--user-bubble);
            border-color: var(--border);
        }

        .message-block.assistant .msg-bubble {
            background-color: var(--assistant-bubble);
            border-color: var(--border);
        }

        /* Collapsible Elements: Thoughts & Tool Outputs */
        .accordion {
            border: 1px solid var(--border);
            border-radius: 8px;
            margin-bottom: 12px;
            overflow: hidden;
            background-color: var(--terminal-bg);
        }

        .accordion-header {
            padding: 10px 16px;
            background-color: var(--bg-card);
            cursor: pointer;
            display: flex;
            justify-content: space-between;
            align-items: center;
            font-size: 13px;
            font-weight: 600;
            user-select: none;
            transition: background-color 0.2s;
        }

        .accordion-header:hover {
            background-color: var(--bg-card-hover);
        }

        .accordion-title {
            display: flex;
            align-items: center;
            gap: 8px;
        }

        .accordion-arrow {
            font-size: 10px;
            transition: transform 0.2s;
            color: var(--text-dim);
        }

        .accordion.open .accordion-arrow {
            transform: rotate(90deg);
        }

        .accordion-body {
            display: none;
            padding: 16px;
            border-top: 1px solid var(--border);
            font-family: 'Fira Code', monospace;
            font-size: 13px;
            overflow-x: auto;
            max-height: 400px;
            white-space: pre-wrap;
        }

        .accordion.open .accordion-body {
            display: block;
        }

        .thought-process {
            background-color: #1e1b29;
            border-color: #3b2b52;
            color: #e0def4;
        }

        .thought-process .accordion-header {
            background-color: #262135;
            color: #c4a7e7;
        }

        .thought-process .accordion-header:hover {
            background-color: #312a44;
        }

        .system-alert {
            background-color: #1c1515;
            border: 1px solid #4a1d1d;
            border-radius: 8px;
            padding: 16px;
            color: #ff8080;
            font-size: 13px;
            max-width: 900px;
            margin: 0 auto;
            width: 100%;
        }

        /* Tool invocation block inside response */
        .tool-call-block {
            background-color: var(--terminal-bg);
            border: 1px solid var(--border);
            border-radius: 6px;
            margin: 12px 0;
            padding: 12px;
            font-family: 'Fira Code', monospace;
            font-size: 13px;
        }

        .tool-call-header {
            color: var(--accent);
            font-weight: 600;
            margin-bottom: 6px;
            display: flex;
            align-items: center;
            gap: 6px;
        }

        /* Markdown Rendering Overrides */
        .msg-bubble h1, .msg-bubble h2, .msg-bubble h3 {
            margin-top: 16px;
            margin-bottom: 12px;
            color: white;
        }
        .msg-bubble p {
            margin-bottom: 12px;
        }
        .msg-bubble ul, .msg-bubble ol {
            margin-left: 20px;
            margin-bottom: 12px;
        }
        .msg-bubble li {
            margin-bottom: 4px;
        }
        .msg-bubble pre {
            margin: 12px 0;
            border-radius: 6px;
            background-color: #0b0f19 !important;
            border: 1px solid var(--border);
        }
        .msg-bubble code {
            font-family: 'Fira Code', monospace;
            background: #1e293b;
            padding: 2px 6px;
            border-radius: 4px;
            font-size: 0.9em;
        }
        .msg-bubble pre code {
            padding: 0;
            background: none;
        }
        .msg-bubble a {
            color: var(--accent);
            text-decoration: none;
        }
        .msg-bubble a:hover {
            text-decoration: underline;
        }
    </style>
</head>
<body>

    <!-- Sidebar -->
    <div class="sidebar">
        <div class="sidebar-header">
            <div class="logo"><span>🪐</span> Antigravity Sessions</div>
            <div class="db-path" id="brain-path-label">Loading path...</div>
        </div>
        <div class="search-area">
            <input type="text" class="search-input" id="search-input" placeholder="Search conversations...">
            <div class="filters">
                <label class="filter-label">
                    <input type="checkbox" id="include-subagents-check"> Include subagents
                </label>
                <button class="refresh-btn" id="refresh-btn">🔄 Refresh</button>
            </div>
        </div>
        <div class="session-list" id="session-list">
            <!-- Session cards insert here -->
        </div>
    </div>

    <!-- Detail panel -->
    <div class="detail-panel" id="detail-panel">
        <div class="welcome-view" id="welcome-view">
            <span>🪐</span>
            <h2>Select a conversation to view log details</h2>
            <p>Directly parsed from Antigravity's JSONL transcripts.</p>
        </div>
        
        <div class="detail-header" id="detail-header" style="display: none;">
            <div class="detail-title-area">
                <div class="detail-title" id="active-title">Conversation Title</div>
                <div class="detail-subtitle" id="active-id">Session ID: ...</div>
            </div>
            <div class="actions">
                <button class="btn btn-secondary" id="btn-copy-md">📋 Copy MD</button>
                <button class="btn btn-primary" id="btn-download-md">⬇️ Download MD</button>
            </div>
        </div>
        
        <div class="thread-container" id="thread-container" style="display: none;">
            <!-- Message bubbles insert here -->
        </div>
    </div>

    <script>
        let allSessions = [];
        let activeSessionId = null;

        function formatRelativeTime(timestamp) {
            if (!timestamp) return 'Unknown';
            const now = Date.now();
            const diff = now - timestamp;
            
            const seconds = Math.floor(diff / 1000);
            const minutes = Math.floor(seconds / 60);
            const hours = Math.floor(minutes / 60);
            const days = Math.floor(hours / 24);
            
            if (seconds < 60) {
                return 'Just now';
            } else if (minutes < 60) {
                return `${minutes}m ago`;
            } else if (hours < 24) {
                return `${hours}h ago`;
            } else if (days < 7) {
                return `${days}d ago`;
            } else {
                return new Date(timestamp).toLocaleDateString();
            }
        }

        // Dom Elements
        const brainPathLabel = document.getElementById('brain-path-label');
        const sessionList = document.getElementById('session-list');
        const searchInput = document.getElementById('search-input');
        const includeSubagentsCheck = document.getElementById('include-subagents-check');
        const refreshBtn = document.getElementById('refresh-btn');
        
        const welcomeView = document.getElementById('welcome-view');
        const detailHeader = document.getElementById('detail-header');
        const threadContainer = document.getElementById('thread-container');
        
        const activeTitle = document.getElementById('active-title');
        const activeId = document.getElementById('active-id');
        
        const btnCopyMd = document.getElementById('btn-copy-md');
        const btnDownloadMd = document.getElementById('btn-download-md');

        // Initial Load
        loadSessions();

        refreshBtn.addEventListener('click', loadSessions);
        includeSubagentsCheck.addEventListener('change', loadSessions);
        searchInput.addEventListener('input', renderSessionList);

        async function loadSessions() {
            sessionList.innerHTML = '<div style="text-align:center; padding:20px; color:var(--text-dim);">Scanning logs...</div>';
            const includeSub = includeSubagentsCheck.checked ? 1 : 0;
            try {
                const res = await fetch(`/api/sessions?include_sub=${includeSub}`);
                const data = await res.json();
                brainPathLabel.innerText = data.brain_dir;
                allSessions = data.sessions;
                renderSessionList();
            } catch (err) {
                sessionList.innerHTML = `<div style="color:#ff8080; padding:20px;">Error scanning brain path: ${err.message}</div>`;
            }
        }

        function renderSessionList() {
            const query = searchInput.value.toLowerCase().trim();
            const filtered = allSessions.filter(s => {
                return s.title.toLowerCase().includes(query) || s.id.toLowerCase().includes(query) || s.preview.toLowerCase().includes(query);
            });

            if (filtered.length === 0) {
                sessionList.innerHTML = '<div style="text-align:center; padding:20px; color:var(--text-dim);">No sessions found</div>';
                return;
            }

            sessionList.innerHTML = '';
            filtered.forEach(s => {
                const card = document.createElement('div');
                card.className = `session-card ${activeSessionId === s.id ? 'active' : ''}`;
                
                const formattedTime = formatRelativeTime(s.time_updated);
                const absoluteTime = new Date(s.time_updated).toLocaleString();
                
                card.innerHTML = `
                    <div class="card-header">
                        <div class="card-title">${escapeHtml(s.title)}</div>
                    </div>
                    <div style="font-size:12px; color:var(--text-secondary); margin-bottom:6px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">
                        ${escapeHtml(s.preview)}
                    </div>
                    <div class="card-meta">
                        <span title="${absoluteTime}">${formattedTime}</span>
                        <div>
                            <span class="msg-badge">${s.msg_count} turns</span>
                            ${s.is_subagent ? '<span class="subagent-badge">subagent</span>' : ''}
                        </div>
                    </div>
                `;
                
                card.addEventListener('click', () => selectSession(s.id, s.title));
                sessionList.appendChild(card);
            });
        }

        async function selectSession(id, title) {
            activeSessionId = id;
            
            // Highlight card
            document.querySelectorAll('.session-card').forEach(c => c.classList.remove('active'));
            renderSessionList(); // refresh active class

            // Show UI elements
            welcomeView.style.display = 'none';
            detailHeader.style.display = 'flex';
            threadContainer.style.display = 'flex';
            
            activeTitle.innerText = title;
            activeId.innerText = `Session ID: ${id}`;
            
            threadContainer.innerHTML = '<div style="text-align:center; padding:40px; color:var(--text-dim);">Loading transcript logs...</div>';
            
            try {
                const res = await fetch(`/api/session/${id}`);
                const data = await res.json();
                renderSteps(data.steps);
            } catch (err) {
                threadContainer.innerHTML = `<div style="color:#ff8080; padding:40px;">Error parsing log files: ${err.message}</div>`;
            }
        }

        function renderSteps(steps) {
            threadContainer.innerHTML = '';
            if (!steps || steps.length === 0) {
                threadContainer.innerHTML = '<div style="text-align:center; padding:40px; color:var(--text-dim);">Empty conversation log</div>';
                return;
            }

            steps.forEach(step => {
                const stype = step.type;
                const source = step.source;
                const content = step.content || '';
                const time = step.created_at ? new Date(step.created_at).toLocaleTimeString() : '';

                if (stype === 'USER_INPUT') {
                    // Extract prompt from XML wrappers
                    let clean = content;
                    const reqMatch = clean.match(/<USER_REQUEST>([\s\S]*?)<\/USER_REQUEST>/);
                    if (reqMatch) clean = reqMatch[1];
                    clean = clean.replace(/<ADDITIONAL_METADATA>[\s\S]*?<\/ADDITIONAL_METADATA>/g, '');
                    clean = clean.replace(/<USER_SETTINGS_CHANGE>[\s\S]*?<\/USER_SETTINGS_CHANGE>/g, '');
                    
                    const block = document.createElement('div');
                    block.className = 'message-block user';
                    block.innerHTML = `
                        <div class="msg-role-header"><span class="icon">🧑</span> User (${time})</div>
                        <div class="msg-bubble">${marked.parse(clean.trim())}</div>
                    `;
                    threadContainer.appendChild(block);
                } 
                else if (stype === 'PLANNER_RESPONSE') {
                    const block = document.createElement('div');
                    block.className = 'message-block assistant';
                    
                    let thinkingHtml = '';
                    const thinking = step.thinking || '';
                    if (thinking) {
                        thinkingHtml = `
                            <div class="accordion thought-process">
                                <div class="accordion-header" onclick="toggleAccordion(this)">
                                    <div class="accordion-title"><span>💭</span> Thought Process</div>
                                    <div class="accordion-arrow">▶</div>
                                </div>
                                <div class="accordion-body">${escapeHtml(thinking)}</div>
                            </div>
                        `;
                    }

                    let toolCallsHtml = '';
                    const toolCalls = step.tool_calls || [];
                    if (toolCalls.length > 0) {
                        toolCalls.forEach(tc => {
                            toolCallsHtml += `
                                <div class="tool-call-block">
                                    <div class="tool-call-header">🔧 Tool Call: ${tc.name}</div>
                                    <pre><code class="language-json">${escapeHtml(JSON.stringify(tc.args, null, 2))}</code></pre>
                                </div>
                            `;
                        });
                    }

                    block.innerHTML = `
                        <div class="msg-role-header"><span class="icon">🤖</span> Antigravity (${time})</div>
                        <div class="msg-bubble">
                            ${thinkingHtml}
                            <div class="markdown-body">${marked.parse(content)}</div>
                            ${toolCallsHtml}
                        </div>
                    `;
                    threadContainer.appendChild(block);
                }
                else if (['LIST_DIRECTORY', 'VIEW_FILE', 'RUN_COMMAND', 'GREP_SEARCH', 'SEARCH_WEB', 'CODE_ACTION'].includes(stype)) {
                    // Tool outputs
                    const block = document.createElement('div');
                    block.className = 'message-block tool-output';
                    block.style.maxWidth = '900px';
                    block.style.margin = '0 auto';
                    block.style.width = '100%';
                    
                    block.innerHTML = `
                        <div class="accordion">
                            <div class="accordion-header" onclick="toggleAccordion(this)">
                                <div class="accordion-title">⚙️ Tool Output: ${stype}</div>
                                <div class="accordion-arrow">▶</div>
                            </div>
                            <div class="accordion-body" style="background:#070913;"><pre><code class="language-none">${escapeHtml(content)}</code></pre></div>
                        </div>
                    `;
                    threadContainer.appendChild(block);
                }
                else if (stype === 'SYSTEM_MESSAGE') {
                    const block = document.createElement('div');
                    block.className = 'system-alert';
                    block.innerHTML = `<strong>⚠️ System Notice (${time}):</strong> ${escapeHtml(content)}`;
                    threadContainer.appendChild(block);
                }
            });

            // Trigger Prism syntax highlighting
            Prism.highlightAllUnder(threadContainer);
        }

        function toggleAccordion(header) {
            const accordion = header.parentElement;
            accordion.classList.toggle('open');
            const arrow = header.querySelector('.accordion-arrow');
            if (accordion.classList.contains('open')) {
                arrow.innerText = '▼';
            } else {
                arrow.innerText = '▶';
            }
        }

        // Export Markdown
        btnCopyMd.addEventListener('click', async () => {
            if (!activeSessionId) return;
            btnCopyMd.innerText = 'Generating...';
            try {
                const res = await fetch(`/api/session/${activeSessionId}`);
                const data = await res.json();
                const md = buildMarkdownText(data.steps);
                await navigator.clipboard.writeText(md);
                btnCopyMd.innerText = '📋 Copied!';
                setTimeout(() => btnCopyMd.innerText = '📋 Copy MD', 2000);
            } catch(e) {
                alert('Failed to copy: ' + e.message);
                btnCopyMd.innerText = '📋 Copy MD';
            }
        });

        btnDownloadMd.addEventListener('click', () => {
            if (!activeSessionId) return;
            window.open(`/api/session/${activeSessionId}/markdown`, '_blank');
        });

        function buildMarkdownText(steps) {
            let md = `# ${activeTitle.innerText}\n`;
            md += `> Session: ${activeSessionId}\n\n---\n\n`;
            
            steps.forEach(step => {
                const stype = step.type;
                const content = step.content || '';
                
                if (stype === 'USER_INPUT') {
                    let clean = content;
                    const reqMatch = clean.match(/<USER_REQUEST>([\s\S]*?)<\/USER_REQUEST>/);
                    if (reqMatch) clean = reqMatch[1];
                    clean = clean.replace(/<ADDITIONAL_METADATA>[\s\S]*?<\/ADDITIONAL_METADATA>/g, '');
                    clean = clean.replace(/<USER_SETTINGS_CHANGE>[\s\S]*?<\/USER_SETTINGS_CHANGE>/g, '');
                    
                    md += `## 🧑 User\n\n${clean.trim()}\n\n`;
                } 
                else if (stype === 'PLANNER_RESPONSE') {
                    md += `## 🤖 Antigravity Assistant\n\n`;
                    if (step.thinking) {
                        md += `<details>\n<summary>💭 Thought Process</summary>\n\n${step.thinking}\n\n</details>\n\n`;
                    }
                    md += `${content}\n\n`;
                    if (step.tool_calls && step.tool_calls.length > 0) {
                        md += `### 🔧 Tool Calls\n`;
                        step.tool_calls.forEach(tc => {
                            md += `- **Tool**: \`${tc.name}\`\n  \`\`\`json\n  ${JSON.stringify(tc.args, null, 2)}\n  \`\`\`\n`;
                        });
                        md += '\n';
                    }
                }
                else if (['LIST_DIRECTORY', 'VIEW_FILE', 'RUN_COMMAND', 'GREP_SEARCH', 'SEARCH_WEB', 'CODE_ACTION'].includes(stype)) {
                    md += `<details>\n<summary>⚙️ Tool Output: ${stype}</summary>\n\n\`\`\`\n${content}\n\`\`\`\n\n</details>\n\n`;
                }
            });
            return md;
        }

        // Helpers
        function escapeHtml(text) {
            return text
                .replace(/&/g, "&amp;")
                .replace(/</g, "&lt;")
                .replace(/>/g, "&gt;")
                .replace(/"/g, "&quot;")
                .replace(/'/g, "&#039;");
        }
    </script>
</body>
</html>
"""

def main():
    global PORT
    import argparse
    parser = argparse.ArgumentParser(description="Antigravity Sessions Browser")
    parser.add_argument("--port", type=int, default=9528, help="Server port (default: 9528)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the web browser automatically")
    args = parser.parse_args()

    PORT = args.port
    server = HTTPServer(('localhost', PORT), AntigravityBrowserHandler)
    url = f"http://localhost:{PORT}"
    print(f"Antigravity Sessions Browser is running at {url}")
    print(f"Reading logs from: {BRAIN_DIR}")
    print("Press Ctrl+C to stop.")
    
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
        server.server_close()

if __name__ == '__main__':
    main()
