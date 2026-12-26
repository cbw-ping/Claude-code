from __future__ import annotations

from typing import Any

from rich.markup import escape as rich_escape
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import Static


class InlineAskUserWidget(Vertical, can_focus=True):
    """内联 AskUserQuestion 组件。

    问题数据由 ``cbwcode.interactions.normalize_questions`` 统一生成，字段为
    ``name/header/question/type/multiSelect/options``。回答始终按问题 ``name``
    回传，支持 text / radio / select / checkbox、Other 自定义输入、多问题导航
    和提交前复核。
    """

    BINDINGS = [
        Binding("up", "cursor_up", "Up", priority=True),
        Binding("down", "cursor_down", "Down", priority=True),
        Binding("enter", "select", "Select", priority=True),
        Binding("tab", "next_q", "Next", priority=True),
        Binding("shift+tab", "prev_q", "Prev", priority=True),
        Binding("space", "toggle", "Toggle", priority=True),
        Binding("escape", "cancel", "Cancel", priority=True),
    ]

    class Responded(Message):
        def __init__(self, answers: dict[str, str] | None) -> None:
            super().__init__()
            self.answers = answers

    def __init__(self, questions: list[dict[str, Any]], **kwargs) -> None:
        super().__init__(id="askuser-inline", **kwargs)
        self._questions = list(questions)
        count = len(self._questions)
        self._q_idx = 0
        self._cursors = [0] * count
        self._selected: list[set[int]] = [set() for _ in range(count)]
        self._inputs = [""] * count
        self._answers = [""] * count
        self._on_submit = False
        self._submit_idx = 0

    def compose(self) -> ComposeResult:
        yield Static(self._build_content(), id="askuser-content")

    def on_mount(self) -> None:
        self.focus()

    # ------------------------------------------------------------------
    # 问题结构辅助
    # ------------------------------------------------------------------

    def _question(self, index: int) -> dict[str, Any]:
        return self._questions[index]

    def _qtype(self, index: int) -> str:
        return str(self._question(index).get("type") or "radio").lower()

    def _is_text(self, index: int) -> bool:
        return self._qtype(index) == "text"

    def _is_multi(self, index: int) -> bool:
        q = self._question(index)
        return bool(q.get("multiSelect", False)) or q.get("type") == "checkbox"

    def _options(self, index: int) -> list[dict[str, str]]:
        return list(self._question(index).get("options") or [])

    def _option_count(self, q_idx: int) -> int:
        if self._is_text(q_idx):
            return 1
        return len(self._options(q_idx)) + 1  # +1 是 Other

    def _is_other_cursor(self, q_idx: int) -> bool:
        if self._is_text(q_idx):
            return True
        return self._cursors[q_idx] == len(self._options(q_idx))

    def _input_active(self, q_idx: int) -> bool:
        if self._on_submit:
            return False
        return self._is_text(q_idx) or self._is_other_cursor(q_idx)

    # ------------------------------------------------------------------
    # 渲染
    # ------------------------------------------------------------------

    def _build_content(self) -> str:
        if not self._questions:
            return "\n [bold]No questions[/]\n"
        if self._on_submit:
            return self._render_submit()
        return self._render_question()

    def _render_nav_bar(self) -> str:
        parts: list[str] = []
        for i, q in enumerate(self._questions):
            header = rich_escape(str(q.get("header") or f"Q{i + 1}"))
            check = "☑" if self._answers[i].strip() else "☐"
            if i == self._q_idx and not self._on_submit:
                parts.append(f"[bold reverse] {header} {check} [/]")
            else:
                parts.append(f" {header} {check} ")
        submit_part = "[bold reverse] ✓ Submit [/]" if self._on_submit else " ✓ Submit "
        parts.append(submit_part)
        left = "[bold]←[/]" if self._q_idx > 0 else "[dim]←[/]"
        return f" {left} {'|'.join(parts)} → "

    def _render_question(self) -> str:
        lines: list[str] = []
        if len(self._questions) > 1:
            lines.append(self._render_nav_bar())
            lines.append("")

        q = self._question(self._q_idx)
        header = str(q.get("header") or f"Question {self._q_idx + 1}")
        question = str(q.get("question") or header)
        lines.append(f" [bold #875fff]{rich_escape(header)}[/]")
        if question and question != header:
            lines.append(f" {rich_escape(question)}")
        lines.append("")

        if self._is_text(self._q_idx):
            value = self._inputs[self._q_idx]
            display = rich_escape(value) if value else "[dim]Type your answer here...[/]"
            lines.append(f"   {display}█")
            lines.append("\n      [dim]enter to confirm[/]")
            return "\n".join(lines)

        options = self._options(self._q_idx)
        cursor = self._cursors[self._q_idx]
        multi = self._is_multi(self._q_idx)
        for i, opt in enumerate(options):
            label = str(opt.get("label") or "")
            desc = str(opt.get("description") or "")
            prefix = " ❯ " if i == cursor else "   "
            bold = "[bold]" if i == cursor else ""
            end_bold = "[/]" if i == cursor else ""
            if multi:
                check = "● " if i in self._selected[self._q_idx] else "○ "
            else:
                check = "◉ " if self._answers[self._q_idx] == label else "○ "
            desc_part = f" — [dim]{rich_escape(desc)}[/]" if desc else ""
            lines.append(
                f"{prefix}{check}{bold}{rich_escape(label)}{end_bold}{desc_part}"
            )

        other_idx = len(options)
        other_selected = self._answers[self._q_idx] == self._inputs[self._q_idx] and bool(
            self._inputs[self._q_idx]
        )
        other_check = ""
        if multi:
            other_check = "● " if self._inputs[self._q_idx] else "○ "
        elif other_selected:
            other_check = "◉ "
        prefix = " ❯ " if cursor == other_idx else "   "
        bold = "[bold]" if cursor == other_idx else ""
        end_bold = "[/]" if cursor == other_idx else ""
        lines.append(f"{prefix}{other_check}{bold}Other{end_bold}")

        if cursor == other_idx:
            text = self._inputs[self._q_idx]
            display = rich_escape(text) if text else "[dim]Type your answer here...[/]"
            lines.append(f"      {display}█")

        if multi:
            lines.append("\n      [dim]space to toggle · enter to confirm[/]")
        else:
            lines.append("\n      [dim]enter to confirm[/]")
        return "\n".join(lines)

    def _render_submit(self) -> str:
        lines = ["\n [bold #875fff]Review your answers:[/]\n"]
        for i, q in enumerate(self._questions):
            header = str(q.get("header") or q.get("question") or f"Q{i + 1}")
            answer = self._answers[i].strip()
            if answer:
                lines.append(f"   {rich_escape(header)}: {rich_escape(answer)}")
            else:
                lines.append(f"   {rich_escape(header)}: [dim](not answered)[/]")
        lines.append("")
        for j, label in enumerate(["Submit answers", "Cancel"]):
            if j == self._submit_idx:
                lines.append(f" [bold cyan]❯[/] [bold]{label}[/]")
            else:
                lines.append(f"   [dim]{label}[/]")
        return "\n".join(lines)

    def _refresh(self) -> None:
        self.query_one("#askuser-content", Static).update(self._build_content())

    # ------------------------------------------------------------------
    # 状态更新
    # ------------------------------------------------------------------

    def _save_current_answer(self) -> None:
        q_idx = self._q_idx
        if self._is_text(q_idx):
            self._answers[q_idx] = self._inputs[q_idx].strip()
            return

        options = self._options(q_idx)
        cursor = self._cursors[q_idx]
        if self._is_multi(q_idx):
            selected = [
                str(options[i].get("label") or "")
                for i in sorted(self._selected[q_idx])
                if i < len(options)
            ]
            other = self._inputs[q_idx].strip()
            if other:
                selected.append(other)
            self._answers[q_idx] = ", ".join(item for item in selected if item)
            return

        if cursor < len(options):
            self._answers[q_idx] = str(options[cursor].get("label") or "")
        else:
            self._answers[q_idx] = self._inputs[q_idx].strip()

    def _advance_or_submit(self) -> None:
        if len(self._questions) == 1:
            q = self._questions[0]
            name = str(q.get("name") or "q0")
            self.post_message(self.Responded({name: self._answers[0]}))
            return
        if self._q_idx < len(self._questions) - 1:
            self._q_idx += 1
        else:
            self._on_submit = True
            self._submit_idx = 0
        self._refresh()

    # ------------------------------------------------------------------
    # 动作
    # ------------------------------------------------------------------

    def action_cursor_up(self) -> None:
        if self._on_submit:
            if self._submit_idx > 0:
                self._submit_idx -= 1
                self._refresh()
            return
        if self._cursors[self._q_idx] > 0:
            self._cursors[self._q_idx] -= 1
            self._refresh()

    def action_cursor_down(self) -> None:
        if self._on_submit:
            if self._submit_idx < 1:
                self._submit_idx += 1
                self._refresh()
            return
        max_cursor = self._option_count(self._q_idx) - 1
        if self._cursors[self._q_idx] < max_cursor:
            self._cursors[self._q_idx] += 1
            self._refresh()

    def action_next_q(self) -> None:
        if self._on_submit or len(self._questions) <= 1:
            return
        self._save_current_answer()
        self._advance_or_submit()

    def action_prev_q(self) -> None:
        if self._on_submit:
            self._on_submit = False
            self._q_idx = len(self._questions) - 1
            self._refresh()
            return
        if self._q_idx > 0:
            self._save_current_answer()
            self._q_idx -= 1
            self._refresh()

    def action_toggle(self) -> None:
        if self._on_submit:
            return
        # 文本输入状态下，space 属于文本内容而不是多选切换。
        if self._input_active(self._q_idx):
            self._inputs[self._q_idx] += " "
            self._refresh()
            return
        if not self._is_multi(self._q_idx):
            return
        cursor = self._cursors[self._q_idx]
        if cursor < len(self._options(self._q_idx)):
            selected = self._selected[self._q_idx]
            if cursor in selected:
                selected.remove(cursor)
            else:
                selected.add(cursor)
            self._refresh()

    def action_select(self) -> None:
        if self._on_submit:
            if self._submit_idx == 0:
                answers: dict[str, str] = {}
                for i, q in enumerate(self._questions):
                    name = str(q.get("name") or f"q{i}")
                    answers[name] = self._answers[i].strip()
                self.post_message(self.Responded(answers))
            else:
                self.post_message(self.Responded(None))
            return

        self._save_current_answer()
        if not self._answers[self._q_idx].strip():
            # 空答案不提交；Esc 可以明确取消。
            return
        self._advance_or_submit()

    def action_cancel(self) -> None:
        self.post_message(self.Responded(None))

    def on_key(self, event) -> None:
        if not self._input_active(self._q_idx):
            return
        key = event.key
        if key == "backspace":
            if self._inputs[self._q_idx]:
                self._inputs[self._q_idx] = self._inputs[self._q_idx][:-1]
                self._refresh()
            event.stop()
        elif len(key) == 1 and key.isprintable():
            self._inputs[self._q_idx] += key
            self._refresh()
            event.stop()
