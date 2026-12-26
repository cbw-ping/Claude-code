"""TUI 内联 AskUser / Plan 弹窗状态机测试。"""
from __future__ import annotations

import pytest

from cbwcode.askuser_dialog import InlineAskUserWidget
from cbwcode.interactions import PlanApprovalChoice, normalize_questions
from cbwcode.plan_dialog import InlinePlanWidget


def _capture(widget):
    captured = []
    widget._refresh = lambda: None
    widget.post_message = lambda message: captured.append(message)
    return captured


def test_askuser_radio_posts_answer_keyed_by_name():
    widget = InlineAskUserWidget(
        normalize_questions(
            [{"name": "lang", "message": "Which?", "type": "radio", "options": ["Python", "JS"]}]
        )
    )
    captured = _capture(widget)
    widget.action_select()
    assert len(captured) == 1
    assert captured[0].answers == {"lang": "Python"}


def test_askuser_text_question_accepts_free_input():
    widget = InlineAskUserWidget(
        normalize_questions([{"name": "note", "message": "Note?", "type": "text"}])
    )
    captured = _capture(widget)
    widget._inputs[0] = "hello world"
    widget.action_select()
    assert captured[0].answers == {"note": "hello world"}


def test_askuser_radio_other_value():
    widget = InlineAskUserWidget(
        normalize_questions(
            [{"name": "lang", "message": "Which?", "type": "radio", "options": ["Python", "JS"]}]
        )
    )
    captured = _capture(widget)
    widget.action_cursor_down()
    widget.action_cursor_down()  # Other
    widget._inputs[0] = "Rust"
    widget.action_select()
    assert captured[0].answers == {"lang": "Rust"}


def test_askuser_multi_question_checkbox_and_other():
    questions = normalize_questions(
        [
            {"name": "lang", "message": "Which?", "type": "radio", "options": ["Python", "JS"]},
            {"name": "features", "message": "Features?", "type": "checkbox", "options": ["CLI", "GUI"]},
        ]
    )
    widget = InlineAskUserWidget(questions)
    captured = _capture(widget)

    widget.action_select()  # 第一题选择 Python，进入第二题
    assert widget._q_idx == 1

    widget.action_toggle()  # 选中 CLI
    widget.action_cursor_down()
    widget.action_toggle()  # 选中 GUI
    widget.action_cursor_down()  # 移到 Other
    widget._inputs[1] = "API"
    widget.action_select()  # 保存并进入复核视图
    assert widget._on_submit is True

    widget.action_select()  # 提交
    assert len(captured) == 1
    assert captured[0].answers == {
        "lang": "Python",
        "features": "CLI, GUI, API",
    }


def test_askuser_escape_cancels():
    widget = InlineAskUserWidget(
        normalize_questions([{"name": "q", "message": "?", "type": "text"}])
    )
    captured = _capture(widget)
    widget.action_cancel()
    assert captured[0].answers is None


def test_plan_widget_decisions_and_feedback():
    widget = InlinePlanWidget("/tmp/plan.md", "# Plan\nStep 1")
    captured = _capture(widget)
    widget.action_select()
    assert captured[-1].decision.choice == PlanApprovalChoice.YOLO

    widget.action_cursor_down()
    widget.action_select()
    assert captured[-1].decision.choice == PlanApprovalChoice.MANUAL

    widget.action_cursor_down()
    widget._input = "Add tests"
    widget.action_select()
    assert captured[-1].decision.choice == PlanApprovalChoice.FEEDBACK
    assert captured[-1].decision.feedback == "Add tests"

    widget.action_cursor_down()
    widget.action_select()
    assert captured[-1].decision.choice == PlanApprovalChoice.CANCEL


def test_plan_widget_escape_cancels():
    widget = InlinePlanWidget("/tmp/plan.md", "plan")
    captured = _capture(widget)
    widget.action_cancel()
    assert captured[-1].decision.choice == PlanApprovalChoice.CANCEL


@pytest.mark.asyncio
async def test_askuser_widget_renders_and_accepts_keyboard_input():
    """真实挂载到 Textual App，确认 markup 与键盘输入链路正常。"""
    from textual.app import App, ComposeResult

    class TestApp(App):
        def __init__(self, widget):
            super().__init__()
            self.widget = widget
            self.result = None

        def compose(self) -> ComposeResult:
            yield self.widget

        def on_inline_ask_user_widget_responded(self, event):
            self.result = event.answers

    widget = InlineAskUserWidget(
        normalize_questions([{"name": "q", "message": "Value?", "type": "text"}])
    )
    app = TestApp(widget)
    async with app.run_test() as pilot:
        await pilot.press("h", "i")
        await pilot.press("enter")
        await pilot.pause()
    assert app.result == {"q": "hi"}


@pytest.mark.asyncio
async def test_plan_widget_renders_plan_and_responds():
    from textual.app import App, ComposeResult

    class TestApp(App):
        def __init__(self, widget):
            super().__init__()
            self.widget = widget
            self.result = None

        def compose(self) -> ComposeResult:
            yield self.widget

        def on_inline_plan_widget_responded(self, event):
            self.result = event.decision

    widget = InlinePlanWidget("/tmp/plan.md", "# Plan\n- step one")
    app = TestApp(widget)
    async with app.run_test() as pilot:
        await pilot.press("enter")
        await pilot.pause()
    assert app.result is not None
    assert app.result.choice == PlanApprovalChoice.YOLO
