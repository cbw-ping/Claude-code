"""桌面 GUI 展示层。

在保留终端 TUI 与 `--remote` 浏览器模式的前提下，复用 RemoteServer 的
agent 装配与事件流，为原生桌面窗口（pywebview）提供同一套 WebSocket 通道。
"""

from __future__ import annotations

from cbwcode.gui.bridge import DesktopBridge

__all__ = ["DesktopBridge"]
