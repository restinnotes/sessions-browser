# AI Sessions Browser

本地 Web 应用集合，用于浏览、搜索和导出各种 AI 编程助手的对话会话历史。

> **零依赖** —— 仅使用 Python 3 标准库。支持 macOS、Linux 和 Windows。

## 支持的工具

| 工具 | 脚本 | 端口 | 数据源 |
|------|------|------|--------|
| [ZCode](https://zcode.z.ai) | `zcode_sessions.py` | 7788 | `~/.zcode/cli/db/db.sqlite` |
| [OpenCode](https://opencode.ai) | `opencode_sessions.py` | 9529 | `~/.local/share/opencode/opencode.db` |
| [Antigravity](https://github.com/nicobailon/antigravity) | `antigravity_sessions.py` | 9528 | `~/.gemini/antigravity/brain/` |

## 功能

- 📋 **自动发现** 所有对话会话
- 🔍 **搜索** 会话（按标题或内容过滤）
- 👁️ **预览** 完整对话内容
- 📝 **导出为 Markdown** —— 复制到剪贴板或下载 `.md` 文件
- 🧠 **思考过程** —— 默认折叠，点击展开
- 🔧 **工具调用与结果** —— 折叠显示，超长内容自动截断
- 📎 **文件附件** —— 显示文件名和路径信息
- 🔄 **刷新** —— 实时检测新会话
- 🌙 **暗色主题** —— GitHub 风格暗色 UI

## 快速开始

```bash
git clone https://github.com/restinnotes/sessions-browser.git
cd sessions-browser
```

### 运行 ZCode Sessions Browser

```bash
python zcode_sessions.py
```

浏览器自动打开 **http://localhost:7788**

### 运行 OpenCode Sessions Browser

```bash
python opencode_sessions.py
```

浏览器自动打开 **http://localhost:9529**

### 运行 Antigravity Sessions Browser

```bash
python antigravity_sessions.py
```

浏览器自动打开 **http://localhost:9528**

## 使用方法

| 操作 | 方式 |
|---|---|
| 浏览会话 | 点击左侧面板中的任意会话 |
| 搜索 | 在搜索框输入关键词，按标题/内容过滤 |
| 预览对话 | 选中会话后右侧面板展示完整对话 |
| 复制为 Markdown | 点击 **📋 复制为 MD** |
| 下载 .md 文件 | 点击 **⬇️ 下载 .md** |
| 刷新 / 发现新会话 | 点击 **🔄 刷新** |

## 工作原理

每个脚本以**只读模式**打开对应的数据库（WAL 安全），不会干扰正在运行的 AI 编程助手。

### 数据库结构

**ZCode / OpenCode:**
```
session   — 每个会话一行（id、标题、时间戳、目录）
message   — 每个消息轮次一行（角色、模型、时间元数据）
part      — 内容片段（文本、工具调用、思考过程、文件、上下文压缩）
```

**Antigravity:**
```
~/.gemini/antigravity/brain/
└── {session-id}/
    └── .system_generated/
        └── transcript.jsonl
```

## 环境要求

- Python 3.6+（无需安装任何外部包）
- 对应工具已安装且至少有过一次对话记录

## 技术栈

- **后端**：`http.server` + `sqlite3`（Python 标准库）
- **前端**：单页 HTML，内联 CSS + 原生 JavaScript，无构建步骤
- **数据源**：只读查询各工具的本地数据库/文件

## 许可证

MIT
