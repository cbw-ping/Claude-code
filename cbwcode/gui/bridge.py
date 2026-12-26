"""桌面 GUI 的本地桥接服务。

RemoteServer 负责 agent 装配、事件流与斜杠命令，这里只做三件事：

1. 用本地前端（Codex 风格）替换 remote 模式的 HTML 页面；
2. 补上桌面端需要的初始状态（模型、审批模式、会话列表）；
3. 把 GUI 的会话操作（新建 / 恢复 / 切换审批模式）落到底层 SessionManager。

终端 TUI 与 `--remote` 模式的代码路径完全不受影响。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit

import httpx
import websockets
from websockets.http11 import Request, Response

from cbwcode.config import MCPServerConfig, ProviderConfig
from cbwcode.conversation import ConversationManager, Message
from cbwcode.hooks import HookEngine
from cbwcode.memory.session import TITLE_MAX_LENGTH, SessionManager
from cbwcode.permissions import PermissionMode
from cbwcode.remote import RemoteServer

log = logging.getLogger(__name__)

FRONTEND_DIR = Path(__file__).parent / "frontend"

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
}

# 文件面板不展示的重目录 / 隐藏文件
_SKIP_ENTRIES = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".idea", ".DS_Store", "dist", "build",
}
_MAX_PREVIEW_BYTES = 300_000
_LANG_BY_SUFFIX = {
    ".py": "python", ".js": "javascript", ".mjs": "javascript", ".ts": "typescript",
    ".tsx": "tsx", ".jsx": "jsx", ".json": "json", ".yaml": "yaml", ".yml": "yaml",
    ".md": "markdown", ".html": "html", ".css": "css", ".sh": "bash", ".toml": "toml",
    ".sql": "sql", ".go": "go", ".rs": "rust", ".java": "java", ".c": "c", ".cpp": "cpp",
    ".txt": "text",
}

# 历史记录里这些消息是给模型看的上下文注入，不该出现在界面上
_HIDDEN_PREFIXES = (
    "<system-reminder>",
    "<task-notification>",
    "<teammate-message>",
    "<agent-notification>",
)


def _is_hidden_user_message(text: str) -> bool:
    if text.startswith(_HIDDEN_PREFIXES):
        return True
    # 环境上下文（cwd / OS / 时间）由 agent 自动注入，不是用户输入
    return text.startswith("Current working directory: ") and "Operating system:" in text


def _resolve_directory(raw: str) -> tuple[Path | None, str]:
    """校验并规范化目录路径，返回 (绝对路径, 错误信息)。"""
    text = (raw or "").strip()
    if not text:
        return None, "目录路径不能为空"
    try:
        path = Path(text).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        return None, f"目录不存在：{text}"
    if not path.is_dir():
        return None, f"不是目录：{path}"
    if not os.access(path, os.R_OK | os.X_OK):
        return None, f"目录不可访问：{path}"
    return path, ""


def serialize_history(messages: list[Message]) -> list[dict[str, Any]]:
    """把 conversation 历史压成前端可直接渲染的条目列表。

    工具调用与结果按 tool_use_id 配对后合并成一条 tool 条目；
    system-reminder 之类的注入内容直接跳过。
    """
    results = {}
    for message in messages:
        for result in message.tool_results:
            results[result.tool_use_id] = result

    entries: list[dict[str, Any]] = []
    for message in messages:
        text = (message.content or "").strip()
        if message.role == "user":
            if text and not _is_hidden_user_message(text):
                entries.append({"role": "user", "text": text})
            continue
        for block in message.thinking_blocks:
            if block.thinking.strip():
                entries.append({"role": "thinking", "text": block.thinking})
        if text:
            entries.append({"role": "assistant", "text": text})
        for tool_use in message.tool_uses:
            result = results.get(tool_use.tool_use_id)
            entries.append(
                {
                    "role": "tool",
                    "toolId": tool_use.tool_use_id,
                    "toolName": tool_use.tool_name,
                    "args": tool_use.arguments,
                    "output": result.content if result else "",
                    "isError": bool(result and result.is_error),
                }
            )
    return entries


class DesktopBridge(RemoteServer):
    """桌面窗口背后的 WebSocket + 静态资源服务。"""

    supports_rich_interactions = True

    def __init__(
        self,
        providers: list[ProviderConfig],
        permission_mode: PermissionMode = PermissionMode.DEFAULT,
        *,
        mcp_servers: list[MCPServerConfig] | None = None,
        hook_engine: HookEngine | None = None,
        config: object | None = None,
        host: str = "127.0.0.1",
        port: int = 0,
        frontend_dir: Path | None = None,
        work_dir: str | Path | None = None,
    ) -> None:
        super().__init__(
            providers=providers,
            mcp_servers=mcp_servers,
            hook_engine=hook_engine,
            addr=host,
            port=port,
            config=config,
            work_dir=work_dir,
        )
        self._permission_mode = permission_mode
        self.frontend_dir = Path(frontend_dir or FRONTEND_DIR)
        self.url = ""
        # 主线程等它，确认端口已就绪再开窗口
        self.ready = threading.Event()
        # 会话持久化游标：conversation 中这个下标之后的消息还没写盘
        self._persist_from = 0
        # 用户点了停止：父类没有专门的结束事件，等这轮真正退出后由这里补发
        self._cancel_requested = False

    # ------------------------------------------------------------------
    # 启动
    # ------------------------------------------------------------------

    def serve_forever(self) -> None:
        """在后台线程里跑事件循环，直到进程退出。"""
        try:
            asyncio.run(self.run())
        except Exception:  # 线程里的异常必须自己记，否则只剩 ready 超时
            log.exception("GUI bridge crashed")
            print("GUI bridge crashed; see .cbwcode/debug.log", file=sys.stderr)

    async def run(self) -> None:
        """初始化 agent 并监听本地端口（端口 0 时由系统分配）。"""
        self._init_agent()
        await self._init_mcp()
        if self.agent is not None:
            self.agent.set_permission_mode(self._permission_mode)
        self._remember_project(self.work_dir)
        self._store_active_runtime()
        for project in self._known_projects():
            try:
                SessionManager(str(project)).cleanup_empty()
            except OSError:
                pass

        async with websockets.serve(
            self._ws_handler,
            self.addr,
            self.port,
            process_request=self._process_http_request,
            max_size=4 * 1024 * 1024,
        ) as server:
            sock = next(iter(server.sockets))
            host, port = sock.getsockname()[:2]
            self.port = port
            display_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
            self.url = f"http://{display_host}:{port}/"
            self.ready.set()
            log.info("GUI bridge listening on %s", self.url)
            await asyncio.Future()

    # ------------------------------------------------------------------
    # 静态资源
    # ------------------------------------------------------------------

    async def _process_http_request(
        self, connection: Any, request: Request
    ) -> Response | None:
        path, _, raw_query = request.path.partition("?")
        if path == "/ws":
            return None  # 继续走 WebSocket 升级
        # 内嵌浏览器外部网站：<host>.localhost:<port> 走本地反向代理
        host = (request.headers.get("Host") or "").split(":")[0].lower()
        if host.endswith(".localhost") and host != "localhost":
            return await self._proxy_external(host[: -len(".localhost")], request)
        if path.startswith("/api/"):
            return await self._api_response(path, parse_qs(raw_query))
        return self._static_response(path)

    def _static_response(self, path: str) -> Response:
        name = "index.html" if path in ("", "/") else path.lstrip("/")
        root = self.frontend_dir.resolve()
        target = (root / name).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            return Response(404, "Not Found", websockets.Headers(), b"404 Not Found")
        headers = websockets.Headers(
            {
                "Content-Type": _CONTENT_TYPES.get(
                    target.suffix, "application/octet-stream"
                ),
                "Cache-Control": "no-store",
            }
        )
        return Response(200, "OK", headers, target.read_bytes())

    # ------------------------------------------------------------------
    # 本地 API：文件树 / 文件内容 / 内嵌浏览器代理
    # ------------------------------------------------------------------

    def _json_response(self, payload: Any, status: int = 200, reason: str = "OK") -> Response:
        headers = websockets.Headers(
            {
                "Content-Type": "application/json; charset=utf-8",
                "Cache-Control": "no-store",
            }
        )
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return Response(status, reason, headers, body)

    def _resolve_workspace_path(self, raw: str) -> Path | None:
        """把前端传来的相对路径解析到工作区内，越界或不存在返回 None。"""
        if not raw:
            return self.work_dir
        candidate = (self.work_dir / raw).resolve()
        if candidate != self.work_dir and not candidate.is_relative_to(self.work_dir):
            return None
        return candidate

    async def _api_response(self, path: str, query: dict[str, list[str]]) -> Response:
        if path == "/api/tree":
            return self._api_tree(query)
        if path == "/api/file":
            return self._api_file(query)
        if path == "/api/preview":
            return await self._api_preview(query)
        if path == "/api/browse":
            return self._api_browse(query)
        if path == "/api/validate-dir":
            return self._api_validate_dir(query)
        return self._json_response({"error": "unknown endpoint"}, 404, "Not Found")

    def _api_browse(self, query: dict[str, list[str]]) -> Response:
        """浏览本机目录，供前端目录选择器使用。"""
        raw = (query.get("path") or [""])[0].strip()
        target, error = _resolve_directory(raw or str(self.work_dir))
        if target is None:
            return self._json_response({"error": error}, 404, "Not Found")

        entries: list[dict[str, Any]] = []
        try:
            children = list(target.iterdir())
        except OSError as exc:
            return self._json_response({"error": str(exc)}, 500, "Internal Server Error")
        for child in children:
            name = child.name
            if name.startswith(".") or name in _SKIP_ENTRIES:
                continue
            try:
                if not child.is_dir():
                    continue
            except OSError:
                continue
            entries.append({"name": name, "path": str(child), "type": "dir"})
        entries.sort(key=lambda e: e["name"].lower())
        parent = str(target.parent) if target.parent != target else ""
        return self._json_response(
            {"path": str(target), "parent": parent, "entries": entries}
        )

    def _api_validate_dir(self, query: dict[str, list[str]]) -> Response:
        raw = (query.get("path") or [""])[0]
        if not raw.strip():
            return self._json_response(
                {"valid": False, "error": "目录路径不能为空"}, 400, "Bad Request"
            )
        target, error = _resolve_directory(raw)
        if target is None:
            return self._json_response({"valid": False, "error": error})
        return self._json_response(
            {"valid": True, "path": str(target), "name": target.name or str(target)}
        )

    def _api_tree(self, query: dict[str, list[str]]) -> Response:
        rel = (query.get("path") or [""])[0]
        target = self._resolve_workspace_path(rel)
        if target is None or not target.is_dir():
            return self._json_response({"error": "directory not found", "path": rel}, 404, "Not Found")

        entries: list[dict[str, Any]] = []
        try:
            children = list(target.iterdir())
        except OSError as exc:
            return self._json_response({"error": str(exc)}, 500, "Internal Server Error")

        for child in children:
            name = child.name
            if name in _SKIP_ENTRIES or (name.startswith(".") and name != ".cbwcode"):
                continue
            try:
                is_dir = child.is_dir()
                size = 0 if is_dir else child.stat().st_size
            except OSError:
                continue
            entries.append(
                {
                    "name": name,
                    "path": child.relative_to(self.work_dir).as_posix(),
                    "type": "dir" if is_dir else "file",
                    "size": size,
                }
            )
        entries.sort(key=lambda e: (e["type"] != "dir", e["name"].lower()))
        return self._json_response({"path": rel, "entries": entries})

    def _api_file(self, query: dict[str, list[str]]) -> Response:
        rel = (query.get("path") or [""])[0]
        if not rel:
            return self._json_response({"error": "path is required"}, 400, "Bad Request")
        target = self._resolve_workspace_path(rel)
        if target is None or not target.is_file():
            return self._json_response({"error": "file not found", "path": rel}, 404, "Not Found")

        try:
            raw = target.read_bytes()
        except OSError as exc:
            return self._json_response({"error": str(exc)}, 500, "Internal Server Error")

        if b"\x00" in raw[:8192]:
            return self._json_response(
                {"path": rel, "binary": True, "size": len(raw), "content": ""}
            )
        text = raw[:_MAX_PREVIEW_BYTES].decode("utf-8", errors="replace")
        return self._json_response(
            {
                "path": rel,
                "binary": False,
                "size": len(raw),
                "truncated": len(raw) > _MAX_PREVIEW_BYTES,
                "language": _LANG_BY_SUFFIX.get(target.suffix.lower(), "text"),
                "content": text,
            }
        )

    async def _api_preview(self, query: dict[str, list[str]]) -> Response:
        """内嵌浏览器代理：抓取目标页面、注入 <base> 并去掉禁止嵌入的响应头。

        只代理 HTML 文档本身，页面里的静态资源通过 <base> 直接回源加载，
        避免逐资源转发；主要用于预览本地 dev server。
        """
        raw_url = (query.get("url") or [""])[0].strip()
        parsed = urlsplit(raw_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return self._preview_error(400, "请输入以 http:// 或 https:// 开头的地址")

        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
                resp = await client.get(raw_url)
        except Exception as exc:
            return self._preview_error(502, f"无法访问 {raw_url}：{exc}")

        content_type = resp.headers.get("content-type", "text/html; charset=utf-8")
        body = resp.content
        if "html" in content_type.lower():
            charset = resp.encoding or "utf-8"
            html = body.decode(charset, errors="replace")
            base_href = str(resp.url)
            html = self._inject_base(html, base_href)
            body = html.encode("utf-8", errors="replace")
            content_type = "text/html; charset=utf-8"

        headers = websockets.Headers(
            {"Content-Type": content_type, "Cache-Control": "no-store"}
        )
        return Response(resp.status_code, "OK", headers, body)

    @staticmethod
    def _inject_base(html: str, base_href: str) -> str:
        base_tag = f'<base href="{base_href}">'
        lower = html.lower()
        idx = lower.find("<head")
        if idx != -1:
            end = html.find(">", idx)
            if end != -1:
                return html[: end + 1] + base_tag + html[end + 1 :]
        return base_tag + html

    # ------------------------------------------------------------------
    # 内嵌浏览器：外部网站本地反向代理（<host>.localhost:<port>）
    # ------------------------------------------------------------------

    _DROP_RESPONSE_HEADERS = {
        "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
        "te", "trailers", "transfer-encoding", "upgrade", "content-encoding",
        "content-length", "content-security-policy", "content-security-policy-report-only",
        "x-frame-options", "strict-transport-security", "cross-origin-opener-policy",
        "cross-origin-embedder-policy", "cross-origin-resource-policy", "permissions-policy",
        "report-to", "nel",
    }

    _BROWSER_SHIM_JS = r"""
(function () {
  if (window.__mewcodeShim) return;
  window.__mewcodeShim = true;
  function proxify(u) {
    try {
      var url = new URL(u, location.href);
      if (url.protocol !== "http:" && url.protocol !== "https:") return null;
      if (url.hostname === "localhost" || url.hostname === "127.0.0.1" || url.hostname.endsWith(".localhost")) return url.href;
      if (/^\d+(\.\d+){3}$/.test(url.hostname)) return null;
      return "http://" + url.hostname + ".localhost:" + location.port + url.pathname + url.search + url.hash;
    } catch (e) { return null; }
  }
  document.addEventListener("click", function (e) {
    var el = e.target;
    var a = el && el.closest ? el.closest("a[href]") : null;
    if (!a) return;
    var href = a.getAttribute("href") || "";
    if (/^(javascript:|mailto:|tel:|blob:|data:|#)/i.test(href)) return;
    var target = (a.getAttribute("target") || "").toLowerCase();
    var abs;
    try { abs = new URL(a.href, location.href); } catch (err) { return; }
    var p = proxify(a.href);
    if (!p) return;
    if (target && target !== "_self") {
      e.preventDefault();
      location.href = p;
      return;
    }
    if (abs.origin !== location.origin) {
      e.preventDefault();
      location.href = p;
    }
  }, true);
  window.open = function (u) {
    var p = u ? proxify(String(u)) : null;
    if (p) location.href = p;
    return null;
  };
  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form || !form.tagName || form.tagName !== "FORM") return;
    var action = form.getAttribute("action");
    if (!action) return;
    var p = proxify(action);
    if (p && action.indexOf(".localhost") === -1) form.setAttribute("action", p);
  }, true);
})();
"""

    def _proxy_origin(self, host: str) -> str:
        return f"http://{host}.localhost:{self.port}"

    def _proxy_location(self, location: str, base_url: str) -> str:
        absolute = urljoin(base_url, location)
        parts = urlsplit(absolute)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return location
        query = f"?{parts.query}" if parts.query else ""
        fragment = f"#{parts.fragment}" if parts.fragment else ""
        return f"{self._proxy_origin(parts.hostname)}{parts.path or '/'}{query}{fragment}"

    @staticmethod
    def _upstream_url(url: str) -> str:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if not host.endswith(".localhost"):
            return url
        upstream_host = host[: -len(".localhost")]
        return urlunsplit(("https", upstream_host, parts.path or "/", parts.query, parts.fragment))

    @staticmethod
    def _rewrite_cookie(cookie: str) -> str:
        kept = [
            part.strip()
            for part in cookie.split(";")
            if part.strip() and not part.strip().lower().startswith("domain=")
        ]
        return "; ".join(kept)

    def _rewrite_html_for_proxy(self, html: str, upstream_host: str) -> str:
        proxy = self._proxy_origin(upstream_host)
        for prefix in (f"https://{upstream_host}", f"http://{upstream_host}"):
            if prefix in html:
                html = html.replace(prefix, proxy)
        shim = f"<script>{self._BROWSER_SHIM_JS}</script>"
        lower = html.lower()
        idx = lower.find("<head")
        if idx != -1:
            end = html.find(">", idx)
            if end != -1:
                return html[: end + 1] + shim + html[end + 1 :]
        return shim + html

    async def _proxy_external(self, upstream_host: str, request: Request) -> Response:
        """把 <host>.localhost 的请求代理到真实站点，并注入保持面板内跳转的脚本。"""
        upstream_path = request.path if request.path.startswith("/") else f"/{request.path}"
        headers_in = request.headers
        fwd = {
            "Host": upstream_host,
            "User-Agent": headers_in.get("User-Agent") or "Mozilla/5.0",
            "Accept": headers_in.get("Accept") or "*/*",
            "Accept-Language": headers_in.get("Accept-Language") or "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept-Encoding": "identity",
        }
        if headers_in.get("Cookie"):
            fwd["Cookie"] = headers_in["Cookie"]
        if headers_in.get("Referer"):
            fwd["Referer"] = self._upstream_url(headers_in["Referer"])

        resp: httpx.Response | None = None
        last_exc: Exception | None = None
        for scheme in ("https", "http"):
            try:
                async with httpx.AsyncClient(follow_redirects=False, timeout=25.0) as client:
                    resp = await client.get(
                        f"{scheme}://{upstream_host}{upstream_path}", headers=fwd
                    )
                break
            except Exception as exc:
                last_exc = exc
        if resp is None:
            return self._preview_error(502, f"无法访问 {upstream_host}：{last_exc}")

        body = resp.content
        content_type = resp.headers.get("content-type", "")
        out_headers: list[tuple[str, str]] = []
        seen_content_type = False
        for key, value in resp.headers.multi_items():
            lower = key.lower()
            if lower in self._DROP_RESPONSE_HEADERS:
                continue
            if lower == "location":
                value = self._proxy_location(value, str(resp.url))
            elif lower == "set-cookie":
                value = self._rewrite_cookie(value)
            elif lower == "content-type":
                seen_content_type = True
                if "html" in value.lower():
                    value = "text/html; charset=utf-8"
            out_headers.append((key, value))

        if "html" in content_type.lower():
            charset = resp.encoding or "utf-8"
            html = body.decode(charset, errors="replace")
            html = self._rewrite_html_for_proxy(html, upstream_host)
            body = html.encode("utf-8", errors="replace")
            if not seen_content_type:
                out_headers.append(("Content-Type", "text/html; charset=utf-8"))
        out_headers.append(("Cache-Control", "no-store"))
        return Response(
            resp.status_code,
            resp.reason_phrase or "OK",
            websockets.Headers(out_headers),
            body,
        )

    def _preview_error(self, status: int, message: str) -> Response:
        html = (
            "<!doctype html><meta charset='utf-8'>"
            "<body style='margin:0;display:grid;place-items:center;height:100vh;"
            "background:#0b0b0c;color:#8d8d95;font:13px -apple-system,sans-serif'>"
            f"<div style='max-width:420px;text-align:center;line-height:1.6'>{message}</div>"
            "</body>"
        )
        headers = websockets.Headers({"Content-Type": "text/html; charset=utf-8"})
        return Response(status, "Error", headers, html.encode("utf-8"))

    # ------------------------------------------------------------------
    # 初始状态
    # ------------------------------------------------------------------

    def _welcome_messages(self) -> list[dict[str, Any]]:
        messages = super()._welcome_messages()
        messages.append({"type": "session_info", "data": self._session_info()})
        messages.append({"type": "sessions", "data": self._session_payload()})
        messages.append({"type": "projects", "data": self._projects_payload()})
        messages.append({"type": "environment", "data": self._environment_payload()})
        messages.append({"type": "status", "data": self._status_payload()})
        return messages

    def _environment_payload(self) -> dict[str, Any]:
        """Skills 与 MCP 服务器快照，供左侧边栏渲染。"""
        skills: list[dict[str, Any]] = []
        if self.skill_loader is not None:
            active = set(getattr(self.agent, "active_skills", {}) or {})
            for name, desc in self.skill_loader.get_catalog():
                try:
                    source = self.skill_loader.get_source_label(name)
                except Exception:
                    source = ""
                skills.append(
                    {
                        "name": name,
                        "description": desc,
                        "source": source,
                        "active": name in active,
                    }
                )

        mcp_servers: list[dict[str, Any]] = []
        registry_tools = list(self.registry.list_tools()) if self.registry else []
        configs = getattr(self.mcp_manager, "_configs", {}) if self.mcp_manager else {}
        clients = getattr(self.mcp_manager, "_clients", {}) if self.mcp_manager else {}
        for name, cfg in configs.items():
            prefix = f"mcp__{name}__"
            tool_names = [
                t.name[len(prefix):] for t in registry_tools if t.name.startswith(prefix)
            ]
            client = clients.get(name)
            mcp_servers.append(
                {
                    "name": name,
                    "tools": len(tool_names),
                    "toolNames": tool_names,
                    "connected": bool(client is not None and getattr(client, "is_alive", False)),
                    "target": getattr(cfg, "command", None) or getattr(cfg, "url", None) or "",
                }
            )
        return {"skills": skills, "mcpServers": mcp_servers}

    async def _broadcast_environment(self) -> None:
        await self._broadcast({"type": "environment", "data": self._environment_payload()})

    def _status_payload(self) -> dict[str, Any]:
        """token 用量、后台任务与团队快照，供右侧 Inspector 渲染。"""
        tokens = {
            "input": getattr(self.agent, "total_input_tokens", 0) if self.agent else 0,
            "output": getattr(self.agent, "total_output_tokens", 0) if self.agent else 0,
            "contextWindow": self.providers[0].get_context_window(),
        }

        tasks: list[dict[str, Any]] = []
        if self.task_manager is not None:
            import time as _time

            now = _time.monotonic()
            for task in self.task_manager.list_tasks():
                elapsed = (task.end_time or now) - task.start_time
                tasks.append(
                    {
                        "id": task.id,
                        "name": task.name,
                        "status": task.status,
                        "elapsed": round(max(0.0, elapsed), 1),
                    }
                )

        teams: list[dict[str, Any]] = []
        if self.team_manager is not None:
            for name in self.team_manager.list_teams():
                team = self.team_manager.get_team(name)
                if team is None:
                    continue
                teams.append(
                    {
                        "name": name,
                        "members": len(team.members),
                        "description": team.description,
                    }
                )
        return {"tokens": tokens, "tasks": tasks, "teams": teams}

    async def _broadcast_status(self) -> None:
        await self._broadcast({"type": "status", "data": self._status_payload()})

    def _session_info(self) -> dict[str, Any]:
        provider = self.providers[0]
        cwd = str(self.work_dir)
        return {
            "sessionId": self.session_id,
            "title": self._current_title(),
            "cwd": cwd,
            "workspace": Path(cwd).name or cwd,
            "provider": provider.name,
            "model": provider.model,
            "protocol": provider.protocol,
            "permissionMode": self._permission_mode.value,
            "permissionModes": [mode.value for mode in PermissionMode],
            "contextWindow": provider.get_context_window(),
        }

    def _session_payload(self) -> list[dict[str, Any]]:
        """汇总所有最近项目下的会话，按最近活跃时间排序。"""
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for project in self._known_projects():
            try:
                manager = SessionManager(str(project))
                metas = manager.list()
            except OSError:
                continue
            for meta in metas:
                if meta.id in seen:
                    continue
                # 空会话（尚未发过消息且未命名）不展示在侧边栏
                if meta.message_count == 0 and not meta.title:
                    continue
                seen.add(meta.id)
                items.append(
                    {
                        "id": meta.id,
                        "title": meta.title or "未命名对话",
                        "summary": meta.summary,
                        "messageCount": meta.message_count,
                        "lastActive": meta.last_active.isoformat(),
                        "cwd": str(project),
                        "workspace": project.name or str(project),
                    }
                )
        items.sort(key=lambda item: item["lastActive"], reverse=True)
        return items[:80]

    def _projects_payload(self) -> list[dict[str, Any]]:
        projects = self._known_projects()
        return [
            {
                "path": str(path),
                "name": path.name or str(path),
                "current": path == self.work_dir,
            }
            for path in projects
        ]

    async def _broadcast_sessions(self) -> None:
        await self._broadcast({"type": "sessions", "data": self._session_payload()})
        await self._broadcast({"type": "projects", "data": self._projects_payload()})
        await self._broadcast({"type": "session_info", "data": self._session_info()})

    # ------------------------------------------------------------------
    # 桌面端扩展消息
    # ------------------------------------------------------------------

    async def _handle_extension_message(
        self, msg_type: str, data: dict[str, Any], connection: Any = None
    ) -> bool:
        if msg_type == "set_permission_mode":
            await self._set_permission_mode(str(data.get("mode", "")))
            return True
        if msg_type == "set_workspace":
            await self._switch_workspace(str(data.get("path", "")))
            return True
        if msg_type == "new_session":
            cwd = str(data.get("cwd", "") or "").strip()
            await self._new_session(cwd or None)
            return True
        if msg_type == "resume_session":
            await self._resume_session(str(data.get("sessionId", "")))
            return True
        if msg_type == "rename_session":
            await self._rename_session(
                str(data.get("sessionId", "")), str(data.get("title", ""))
            )
            return True
        if msg_type == "delete_session":
            await self._delete_session(str(data.get("sessionId", "")))
            return True
        if msg_type == "cancel":
            # 打断当前这一轮；先唤醒挂起中的权限/提问/计划审批 Future，
            # 否则 Agent 可能永远停在 await future 上。
            self._resolve_pending_interactions_on_cancel()
            if self._cancel_event is not None:
                self._cancel_event.set()
                self._cancel_requested = True
            return True
        if msg_type == "refresh_environment":
            # 左侧栏刷新按钮：重新扫描 skills / MCP 并广播
            if self.skill_loader is not None and self.skill_loader.needs_reload():
                self.skill_loader.reload()
            await self._broadcast_environment()
            return True
        if msg_type == "request_sync":
            # 窗口刷新 / 断线重连后，用当前会话历史重建界面（只回给请求方）
            payload = {
                "type": "session_history",
                "data": {
                    "sessionId": self.session_id,
                    "title": self._current_title(),
                    "entries": serialize_history(
                        self.conversation.history if self.conversation else []
                    ),
                    "streaming": self._streaming,
                    "pendingInteraction": self._pending_interaction_snapshot(),
                },
            }
            if connection is not None:
                await connection.send(json.dumps(payload, ensure_ascii=False))
            else:
                await self._broadcast(payload)
            return True
        return False

    async def _set_permission_mode(self, raw: str) -> None:
        try:
            mode = PermissionMode(raw)
        except ValueError:
            await self._broadcast(
                {
                    "type": "error",
                    "data": {"message": f"Unknown permission mode: {raw or '(empty)'}"},
                }
            )
            return
        self._permission_mode = mode
        if self.agent is not None:
            self.agent.set_permission_mode(mode)
        await self._broadcast(
            {"type": "permission_mode", "data": {"mode": mode.value}}
        )

    def _find_session_project(self, session_id: str) -> Path | None:
        for runtime in self._runtimes.values():
            if runtime.session.session_id == session_id:
                return runtime.work_dir
        for project in self._known_projects():
            sessions_dir = project / ".cbwcode" / "sessions"
            if (sessions_dir / f"{session_id}.meta").exists() and (
                sessions_dir / f"{session_id}.jsonl"
            ).exists():
                return project
        return None

    async def _broadcast_session_history(self) -> None:
        await self._broadcast(
            {
                "type": "session_history",
                "data": {
                    "sessionId": self.session_id,
                    "title": self._current_title(),
                    "entries": serialize_history(
                        self.conversation.history if self.conversation else []
                    ),
                    "streaming": self._streaming,
                    "pendingInteraction": self._pending_interaction_snapshot(),
                },
            }
        )

    async def _create_and_activate_session(self, work_dir: Path) -> bool:
        """在指定目录下创建一个新会话并激活，保留其他会话的运行时。"""
        if self._streaming:
            await self._busy_error()
            return False
        self._store_active_runtime()
        try:
            runtime = self._build_runtime(work_dir)
            if runtime is None:
                raise RuntimeError("无法创建会话")
            manager, instructions = await self._init_mcp_for(runtime.registry)
            runtime.mcp_manager = manager
            runtime.mcp_instructions = instructions
        except Exception as exc:
            log.exception("Failed to create session in %s", work_dir)
            await self._broadcast(
                {"type": "error", "data": {"message": f"创建会话失败：{exc}"}}
            )
            return False
        self._remember_project(runtime.work_dir)
        self._activate_runtime(runtime)
        if self.agent is not None:
            self.agent.set_permission_mode(self._permission_mode)
        self._runtimes[runtime.session.session_id] = runtime
        self._persist_from = 0
        await self._broadcast({"type": "clear", "data": None})
        await self._broadcast_sessions()
        await self._broadcast_status()
        await self._broadcast_environment()
        return True

    async def _switch_workspace(self, raw_path: str) -> bool:
        """选择目录后直接在该目录下新建并激活一个会话。"""
        target, error = _resolve_directory(raw_path)
        if target is None:
            await self._broadcast({"type": "error", "data": {"message": error}})
            return False
        return await self._create_and_activate_session(target)

    async def _new_session(self, cwd: str | None = None) -> None:
        if cwd:
            target, error = _resolve_directory(cwd)
            if target is None:
                await self._broadcast({"type": "error", "data": {"message": error}})
                return
        else:
            target = Path(self.work_dir)
        await self._create_and_activate_session(target)

    async def _resume_session(self, session_id: str) -> None:
        if not session_id:
            return
        if self._streaming:
            await self._busy_error()
            return
        if session_id == self.session_id:
            await self._broadcast_session_history()
            await self._broadcast_sessions()
            return

        self._store_active_runtime()
        runtime = self._runtimes.get(session_id)
        if runtime is None:
            project = self._find_session_project(session_id)
            if project is None:
                await self._broadcast(
                    {
                        "type": "error",
                        "data": {"message": f"Session not found: {session_id}"},
                    }
                )
                return
            try:
                runtime = self._build_runtime(project, session_id=session_id)
                if runtime is None:
                    raise RuntimeError("无法恢复会话")
                manager, instructions = await self._init_mcp_for(runtime.registry)
                runtime.mcp_manager = manager
                runtime.mcp_instructions = instructions
            except Exception as exc:
                log.exception("Failed to resume session %s", session_id)
                await self._broadcast(
                    {"type": "error", "data": {"message": f"恢复会话失败：{exc}"}}
                )
                return

        self._activate_runtime(runtime)
        if self.agent is not None:
            self.agent.set_permission_mode(self._permission_mode)
        self._runtimes[session_id] = runtime
        self._persist_from = len(self.conversation.history) if self.conversation else 0
        self._remember_project(runtime.work_dir)
        await self._broadcast_session_history()
        await self._broadcast_sessions()
        await self._broadcast_status()
        await self._broadcast_environment()

    def _current_title(self) -> str:
        if self.session is not None and self.session.meta.title:
            return self.session.meta.title
        return "新对话"

    async def _rename_session(self, session_id: str, raw_title: str) -> None:
        """重命名会话：更新 .meta 标题并广播最新会话列表。"""
        title = " ".join(raw_title.split())[:TITLE_MAX_LENGTH]
        if not session_id or not title:
            await self._broadcast(
                {"type": "error", "data": {"message": "会话名称不能为空"}}
            )
            return
        runtime = self._runtimes.get(session_id)
        if runtime is not None:
            if runtime.session.session_id == session_id:
                runtime.session.rename(title)
            else:
                runtime = None
        if runtime is None:
            project = self._find_session_project(session_id)
            if project is None or not SessionManager(str(project)).rename(
                session_id, title
            ):
                await self._broadcast(
                    {
                        "type": "error",
                        "data": {"message": f"Session not found: {session_id}"},
                    }
                )
                return
        await self._broadcast_sessions()

    async def _delete_session(self, session_id: str) -> None:
        """删除会话；若删的是当前会话，则在同一工作区新建一个空会话。"""
        if not session_id:
            return
        is_current = session_id == self.session_id
        if is_current and self._streaming:
            await self._busy_error()
            return
        runtime = self._runtimes.pop(session_id, None)
        project = self._find_session_project(session_id)
        if project is None and runtime is not None:
            project = runtime.work_dir
        deleted = False
        if project is not None:
            deleted = SessionManager(str(project)).delete(session_id)
        # 尚未落盘的延迟会话只存在于运行时缓存里，同样视为已删除
        if runtime is not None:
            deleted = True
        if runtime is not None:
            try:
                runtime.session.close()
            except Exception:
                log.warning("Failed to close deleted session %s", session_id, exc_info=True)
        if not deleted:
            await self._broadcast_sessions()
            return
        if is_current:
            # 清空活动引用，避免 _store_active_runtime 把已删除会话重新登记
            work_dir = project or self.work_dir
            self._runtime = None
            self.agent = None
            self.conversation = None
            self.registry = None
            self.session_manager = None
            self.session = None
            self.session_id = ""
            self._persist_from = 0
            await self._create_and_activate_session(Path(work_dir))
            return
        await self._broadcast_sessions()

    async def _busy_error(self) -> None:
        await self._broadcast(
            {
                "type": "error",
                "data": {"message": "Stop the current run before switching sessions."},
            }
        )

    # ------------------------------------------------------------------
    # 会话持久化
    # ------------------------------------------------------------------

    def _record_user_message(self, content: str) -> None:
        if self.session is None or self.conversation is None:
            return
        self.session.append(Message(role="user", content=content))
        self._persist_from = len(self.conversation.history)

    def _after_loop(self) -> None:
        if self._cancel_requested:
            self._cancel_requested = False
            asyncio.ensure_future(self._broadcast({"type": "cancelled", "data": None}))
        if self.session is None or self.conversation is None:
            return
        for message in self.conversation.history[self._persist_from:]:
            self.session.append(message)
        self._persist_from = len(self.conversation.history)
        # 首条消息写入后会话标题才落盘，这里刷新一次侧边栏与状态面板
        asyncio.ensure_future(self._broadcast_sessions())
        asyncio.ensure_future(self._broadcast_status())
        asyncio.ensure_future(self._broadcast_environment())
