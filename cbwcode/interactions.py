"""前端无关的人机交互协议模型。

权限审批已经是 AgentEvent 的一部分；这里把 AskUserQuestion 和 Plan 审批也
提升为同等级阻塞事件：Agent 创建 Future 并挂起，具体前端只负责渲染和回填。
TUI、桌面 GUI、--remote 共用这份结构，避免各写一套流程后逐渐漂移。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import Enum
from typing import Any


ASK_USER_TIMEOUT_SECONDS = 300.0
PLAN_CONTENT_DISPLAY_LIMIT = 200_000

_VALID_QUESTION_TYPES = {"text", "radio", "select", "checkbox"}


def normalize_questions(raw_questions: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """把模型侧问题结构归一化为前端统一格式。

    模型侧保留 ``type/name/message/options: list[str]`` 以降低提示词改动；
    前端侧统一使用 ``name/header/question/type/multiSelect/options``。
    同时兼容已经使用前端格式的调用方，避免历史测试和旧协议失效。
    """

    normalized: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_questions or []):
        if not isinstance(raw, dict):
            raw = {"message": str(raw)}

        name = str(raw.get("name") or raw.get("id") or f"q{index + 1}")
        header = str(raw.get("header") or raw.get("title") or name)
        question = str(
            raw.get("question")
            or raw.get("message")
            or raw.get("text")
            or f"Question {index + 1}"
        )

        qtype = str(raw.get("type") or "radio").strip().lower()
        if qtype not in _VALID_QUESTION_TYPES:
            qtype = "radio"

        raw_options = raw.get("options") or []
        options: list[dict[str, str]] = []
        if isinstance(raw_options, list):
            for option in raw_options:
                if isinstance(option, dict):
                    label = str(
                        option.get("label")
                        or option.get("value")
                        or option.get("text")
                        or ""
                    ).strip()
                    description = str(option.get("description") or "").strip()
                else:
                    label = str(option).strip()
                    description = ""
                if label:
                    options.append({"label": label, "description": description})

        multi_select = bool(
            raw.get("multiSelect", raw.get("multi_select", False))
        ) or qtype == "checkbox"
        if qtype != "text" and not options:
            # 没有选项时退化为自由文本，避免前端渲染一个空列表。
            qtype = "text"
        if qtype == "text":
            multi_select = False

        normalized.append(
            {
                "name": name,
                "header": header,
                "question": question,
                "type": qtype,
                "multiSelect": multi_select,
                "options": options,
            }
        )
    return normalized


def format_question_answers(
    questions: list[dict[str, Any]], answers: dict[str, Any] | None
) -> str:
    """按问题 name 组装 AskUserQuestion 的 tool result。"""

    answers = answers or {}
    lines: list[str] = []
    for question in questions:
        name = str(question.get("name", ""))
        raw = answers.get(name)
        if isinstance(raw, (list, tuple)):
            text = ", ".join(str(item).strip() for item in raw if str(item).strip())
        elif raw is None:
            text = ""
        else:
            text = str(raw).strip()
        if not text:
            text = "(no answer)"
        lines.append(f"{name}: {text}")
    return "\n".join(lines)


@dataclass
class AskUserRequest:
    """Agent 请求前端向用户提问，并等待回答。

    future 的结果：
    - dict[str, str]：按问题 name 映射的答案；
    - None：用户取消。
    """

    tool_id: str
    questions: list[dict[str, Any]]
    future: asyncio.Future[dict[str, str] | None]


class PlanApprovalChoice(str, Enum):
    YOLO = "yolo"
    MANUAL = "manual"
    FEEDBACK = "feedback"
    CANCEL = "cancel"


@dataclass
class PlanApprovalDecision:
    choice: PlanApprovalChoice
    feedback: str = ""


@dataclass
class PlanApprovalRequest:
    """Agent 写好计划后请求用户审批。"""

    plan_path: str
    plan: str
    future: asyncio.Future[PlanApprovalDecision | None]


@dataclass
class PermissionModeChanged:
    """Agent 内部切换了权限模式（例如计划审批后自动恢复）。"""

    mode: Any  # PermissionMode；避免与 permissions 模块形成导入环


def parse_plan_approval_decision(choice: str, feedback: str = "") -> PlanApprovalDecision:
    """把 WebSocket/JSON 字符串解析为计划审批决策。"""

    raw = str(choice or "").strip().lower()
    try:
        parsed = PlanApprovalChoice(raw)
    except ValueError:
        parsed = PlanApprovalChoice.CANCEL
    return PlanApprovalDecision(choice=parsed, feedback=str(feedback or ""))
