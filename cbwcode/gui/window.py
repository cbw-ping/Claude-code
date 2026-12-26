"""桌面 GUI 启动器。

在后台线程启动 DesktopBridge，再用 Chromium 系浏览器（默认 Google Chrome）
的无地址栏应用窗口加载本地前端；指定 prefer_native 时改用 pywebview
原生窗口（macOS 上是 WKWebView）。
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from cbwcode.config import AppConfig
from cbwcode.gui.bridge import DesktopBridge
from cbwcode.hooks import HookEngine
from cbwcode.permissions import PermissionMode

log = logging.getLogger(__name__)

WINDOW_TITLE = "mewcode"
WINDOW_SIZE = (1360, 900)
# 支持 --app 无地址栏窗口的浏览器，按优先级排列
_CHROMIUM_APPS = ("Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium")


def run_gui(
    config: AppConfig,
    permission_mode: PermissionMode,
    hook_engine: HookEngine | None,
    port: int = 0,
    prefer_native: bool = False,
    work_dir: str | None = None,
) -> None:
    """启动桥接服务并打开桌面窗口（阻塞到窗口关闭）。"""
    bridge = DesktopBridge(
        providers=config.providers,
        permission_mode=permission_mode,
        mcp_servers=config.mcp_servers,
        hook_engine=hook_engine,
        config=config,
        port=port,
        work_dir=work_dir,
    )
    thread = threading.Thread(
        target=bridge.serve_forever, name="cbwcode-gui-bridge", daemon=True
    )
    thread.start()

    if not bridge.ready.wait(timeout=30):
        raise SystemExit(
            "GUI bridge did not start in time. Check .cbwcode/debug.log for details."
        )

    print(f"\n  mewcode desktop: {bridge.url}\n", file=sys.stderr, flush=True)

    start_dir = work_dir or os.getcwd()
    if not prefer_native or not _open_native_window(bridge.url, start_dir):
        _open_browser_window(bridge.url)
        _block_forever()


class _NativeApi:
    """暴露给前端的原生能力（文件夹选择框）。"""

    def __init__(self) -> None:
        self.window = None

    def pick_directory(self, start_dir: str = "") -> str | None:
        import webview

        if self.window is None:
            return None
        directory = start_dir if start_dir and Path(start_dir).is_dir() else ""
        try:
            result = self.window.create_file_dialog(
                webview.FOLDER_DIALOG, directory=directory
            )
        except Exception as exc:
            log.warning("folder dialog failed: %s", exc)
            return None
        if not result:
            return None
        if isinstance(result, (list, tuple)):
            return str(result[0]) if result else None
        return str(result)


def _open_native_window(url: str, start_dir: str = "") -> bool:
    """用 pywebview 打开原生窗口；不可用时返回 False 让调用方走浏览器。"""
    try:
        import webview
    except ImportError:
        print(
            "  pywebview 未安装，改用浏览器窗口。安装原生窗口支持：uv sync --extra gui",
            file=sys.stderr,
            flush=True,
        )
        return False

    try:
        api = _NativeApi()
        window = webview.create_window(
            WINDOW_TITLE,
            url,
            width=WINDOW_SIZE[0],
            height=WINDOW_SIZE[1],
            min_size=(960, 620),
            background_color="#0b0b0c",
            text_select=True,
            js_api=api,
        )
        api.window = window
        webview.start(debug=bool(os.environ.get("CBWCODE_GUI_DEBUG")))
        return True
    except Exception as exc:  # 无图形会话 / WebView 初始化失败
        log.warning("native window unavailable: %s", exc)
        print(f"  原生窗口不可用（{exc}），改用浏览器窗口。", file=sys.stderr, flush=True)
        return False


def _open_browser_window(url: str) -> None:
    for app in _CHROMIUM_APPS:
        if Path(f"/Applications/{app}.app").exists():
            subprocess.Popen(["open", "-na", app, "--args", f"--app={url}"])
            return
    webbrowser.open(url)


def _block_forever() -> None:
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
