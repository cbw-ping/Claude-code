from __future__ import annotations

from rich.markup import escape as rich_escape
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import Static

from cbwcode.interactions import (
    PlanApprovalChoice,
    PlanApprovalDecision,
)

# 兼容旧名称：外部代码/测试可以继续从 plan_dialog 导入 PlanChoice。
PlanChoice = PlanApprovalChoice

_TUI_PLAN_PREVIEW_LIMIT = 12_000

_OPTIONS = [
    ("Yes, enter YOLO mode (auto-approve all)", PlanApprovalChoice.YOLO),
    ("Yes, execute with the current approval mode", PlanApprovalChoice.MANUAL),
    ("Tell CBWCode what to change", PlanApprovalChoice.FEEDBACK),
    ("Cancel and stay in plan mode", PlanApprovalChoice.CANCEL),
]


class InlinePlanWidget(Vertical, can_focus=True):
    """内联计划审批组件。

    展示计划文件路径与内容，用户选择会作为 PlanApprovalDecision 回传给
    Agent；模式切换、执行提示注入等状态变更全部由 Agent 统一处理。
    """

    BINDINGS = [
        Binding("up", "cursor_up", "Up", priority=True),
        Binding("down", "cursor_down", "Down", priority=True),
        Binding("enter", "select", "Select", priority=True),
        Binding("escape", "cancel", "Cancel", priority=True),
    ]

    class Responded(Message):
        def __init__(self, decision: PlanApprovalDecision | None) -> None:
            super().__init__()
            self.decision = decision

    def __init__(
        self,
        plan_path: str = "",
        plan: str = "",
        **kwargs,
    ) -> None:
        super().__init__(id="plan-inline", **kwargs)
        self._plan_path = plan_path
        self._plan = plan
        self._cursor = 0
        self._input = ""

    def compose(self) -> ComposeResult:
        yield Static(self._build_content(), id="plan-content")

    def on_mount(self) -> None:
        self.focus()

    def _render_plan(self) -> list[str]:
        lines: list[str] = []
        if self._plan_path:
            lines.append(f" [dim]Plan file: {rich_escape(self._plan_path)}[/]")
        text = self._plan.strip()
        if not text:
            lines.append(" [dim](plan file is empty)[/]")
            return lines
        if len(text) > _TUI_PLAN_PREVIEW_LIMIT:
            text = text[:_TUI_PLAN_PREVIEW_LIMIT] + "\n… (truncated, see plan file for full content)"
        lines.append("")
        for raw_line in text.splitlines():
            lines.append(f"  [dim]{rich_escape(raw_line)}[/]")
        return lines

    def _build_content(self) -> str:
        lines = [
            "\n [bold #875fff]CBWCode has written up a plan and is ready to execute. "
            "Would you like to proceed?[/bold #875fff]\n"
        ]
        lines.extend(self._render_plan())
        lines.append("")
        for i, (label, _choice) in enumerate(_OPTIONS):
            if i == self._cursor:
                lines.append(f" [bold cyan]❯[/bold cyan] {i + 1}. [bold]{label}[/bold]")
            else:
                lines.append(f"   {i + 1}. [dim]{label}[/dim]")

        if self._cursor == 2:
            display = rich_escape(self._input) if self._input else "[dim]Type feedback here...[/dim]"
            lines.append(f"      {display}█")
            lines.append("      [dim]enter to submit feedback[/]")
        return "\n".join(lines)

    def _refresh(self) -> None:
        self.query_one("#plan-content", Static).update(self._build_content())

    def action_cursor_up(self) -> None:
        if self._cursor > 0:
            self._cursor -= 1
            self._refresh()

    def action_cursor_down(self) -> None:
        if self._cursor < len(_OPTIONS) - 1:
            self._cursor += 1
            self._refresh()

    def action_select(self) -> None:
        if self._cursor == 0:
            self.post_message(
                self.Responded(PlanApprovalDecision(PlanApprovalChoice.YOLO))
            )
        elif self._cursor == 1:
            self.post_message(
                self.Responded(PlanApprovalDecision(PlanApprovalChoice.MANUAL))
            )
        elif self._cursor == 2:
            feedback = self._input.strip()
            if feedback:
                self.post_message(
                    self.Responded(
                        PlanApprovalDecision(PlanApprovalChoice.FEEDBACK, feedback)
                    )
                )
        elif self._cursor == 3:
            self.post_message(
                self.Responded(PlanApprovalDecision(PlanApprovalChoice.CANCEL))
            )

    def action_cancel(self) -> None:
        self.post_message(
            self.Responded(PlanApprovalDecision(PlanApprovalChoice.CANCEL))
        )

    def on_key(self, event) -> None:
        if self._cursor != 2:
            return
        key = event.key
        if key == "backspace":
            if self._input:
                self._input = self._input[:-1]
                self._refresh()
            event.stop()
        elif key == "space":
            self._input += " "
            self._refresh()
            event.stop()
        elif len(key) == 1 and key.isprintable():
            self._input += key
            self._refresh()
            event.stop()
