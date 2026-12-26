"""统一人机交互数据模型测试。"""
from __future__ import annotations

from cbwcode.interactions import (
    PlanApprovalChoice,
    format_question_answers,
    normalize_questions,
    parse_plan_approval_decision,
)


def test_normalize_legacy_question_schema():
    """模型侧旧结构应转换为前端统一结构。"""
    raw = [
        {
            "type": "checkbox",
            "name": "features",
            "message": "需要哪些功能？",
            "options": ["导出", "搜索"],
        },
        {
            "type": "text",
            "name": "note",
            "message": "补充说明",
        },
    ]
    questions = normalize_questions(raw)
    assert questions[0]["name"] == "features"
    assert questions[0]["header"] == "features"
    assert questions[0]["question"] == "需要哪些功能？"
    assert questions[0]["multiSelect"] is True
    assert questions[0]["options"] == [
        {"label": "导出", "description": ""},
        {"label": "搜索", "description": ""},
    ]
    assert questions[1]["type"] == "text"
    assert questions[1]["options"] == []


def test_normalize_frontend_schema_and_fallback():
    """前端格式也兼容；无选项的选择题退化为文本。"""
    raw = [
        {
            "name": "framework",
            "header": "框架",
            "question": "选哪个？",
            "type": "radio",
            "multiSelect": False,
            "options": [{"label": "React", "description": "组件化"}],
        },
        {"name": "empty", "message": "没有选项", "type": "select", "options": []},
    ]
    questions = normalize_questions(raw)
    assert questions[0]["header"] == "框架"
    assert questions[0]["options"][0]["description"] == "组件化"
    assert questions[1]["type"] == "text"


def test_answers_are_keyed_by_question_name_not_text():
    questions = normalize_questions(
        [
            {"name": "lang", "message": "Which language?", "options": ["Python"]},
            {"name": "note", "type": "text", "message": "Anything else?"},
        ]
    )
    output = format_question_answers(
        questions,
        {"lang": "Python", "note": "保持简单", "Which language?": "错误 key"},
    )
    assert "lang: Python" in output
    assert "note: 保持简单" in output
    assert "错误 key" not in output


def test_missing_or_list_answers_formatting():
    questions = normalize_questions(
        [
            {"name": "features", "type": "checkbox", "message": "功能", "options": ["a", "b"]},
            {"name": "empty", "type": "text", "message": "空"},
        ]
    )
    output = format_question_answers(questions, {"features": ["a", "b"], "empty": ""})
    assert "features: a, b" in output
    assert "empty: (no answer)" in output


def test_parse_plan_approval_decision():
    decision = parse_plan_approval_decision("feedback", "别忘了测试")
    assert decision.choice == PlanApprovalChoice.FEEDBACK
    assert decision.feedback == "别忘了测试"
    # 未知值保守地按取消处理，而不是误执行。
    assert parse_plan_approval_decision("unknown").choice == PlanApprovalChoice.CANCEL
