from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from cbwcode.interactions import (
    AskUserRequest,
    format_question_answers,
    normalize_questions,
)
from cbwcode.tools.base import Tool, ToolResult


class QuestionItem(BaseModel):
    type: str = Field(description="Question type: text, radio, select, checkbox")
    name: str = Field(description="Question identifier")
    message: str = Field(description="Question text to display")
    options: list[str] = Field(
        default_factory=list,
        description="Options for radio/select/checkbox types",
    )


class AskUserParams(BaseModel):
    questions: list[QuestionItem] = Field(
        description="List of questions to ask the user"
    )


class AskUserTool(Tool):
    name = "AskUserQuestion"
    description = (
        "Ask the user one or more questions when you need information "
        "that cannot be determined from code or context alone. Supports "
        "text input, radio (single select), select, and checkbox (multi select) "
        "question types."
    )
    params_model = AskUserParams
    category: str = "read"
    # Agent 据此把工具调用延后到模型流结束，并走交互式 Future 流程。
    requires_user_input: bool = True

    def build_questions(self, params: AskUserParams) -> list[dict[str, Any]]:
        """生成前端统一格式的问题列表。"""
        return normalize_questions([item.model_dump() for item in params.questions])

    def format_result(
        self, params: AskUserParams, answers: dict[str, Any] | None
    ) -> ToolResult:
        questions = self.build_questions(params)
        return ToolResult(output=format_question_answers(questions, answers))

    async def execute(self, params: AskUserParams) -> ToolResult:
        # 正常交互路径由 Agent 捕获 AskUserRequest 后回填答案，不直接走到这里。
        return ToolResult(
            output="AskUserQuestion requires an interactive frontend",
            is_error=True,
        )


# 兼容旧导入；新代码应使用 cbwcode.interactions.AskUserRequest。
AskUserEvent = AskUserRequest
