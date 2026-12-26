"""Agent 内核的人机交互事件测试：AskUserQuestion 与 Plan 审批。"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, AsyncIterator

import pytest

from cbwcode.agent import (
    Agent,
    AskUserRequest,
    LoopComplete,
    PermissionModeChanged,
    PlanApprovalRequest,
    StreamText,
    ToolResultEvent,
    TurnComplete,
)
from cbwcode.client import LLMClient
from cbwcode.conversation import ConversationManager
from cbwcode.interactions import PlanApprovalChoice, PlanApprovalDecision
from cbwcode.permissions import (
    DangerousCommandDetector,
    PathSandbox,
    PermissionChecker,
    PermissionMode,
    RuleEngine,
)
from cbwcode.tools import ToolRegistry, create_default_registry
from cbwcode.tools.ask_user import AskUserTool
from cbwcode.tools.base import StreamEnd, StreamEvent, TextDelta, ToolCallComplete
from cbwcode.tools.exit_plan_mode import ExitPlanModeTool


class ScriptedClient(LLMClient):
    def __init__(self, responses: list[list[StreamEvent]]) -> None:
        self._responses = list(responses)
        self.calls = 0

    async def stream(
        self,
        conversation: ConversationManager,
        system: str = "",
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        if self.calls >= len(self._responses):
            yield StreamEnd("end_turn", input_tokens=1, output_tokens=1)
            return
        events = self._responses[self.calls]
        self.calls += 1
        for event in events:
            yield event


def _make_checker(tmp_path: Path, mode: PermissionMode) -> PermissionChecker:
    return PermissionChecker(
        detector=DangerousCommandDetector(),
        sandbox=PathSandbox(str(tmp_path)),
        rule_engine=RuleEngine(),
        mode=mode,
    )


def _make_plan_agent(
    tmp_path: Path,
    responses: list[list[StreamEvent]],
    *,
    mode: PermissionMode = PermissionMode.ACCEPT_EDITS,
) -> tuple[Agent, ExitPlanModeTool, ScriptedClient]:
    registry = create_default_registry()
    exit_tool = ExitPlanModeTool()
    registry.register(exit_tool)
    client = ScriptedClient(responses)
    checker = _make_checker(tmp_path, mode)
    agent = Agent(
        client,
        registry,
        "anthropic",
        work_dir=str(tmp_path),
        permission_checker=checker,
    )
    exit_tool._is_plan_mode = lambda: agent.plan_mode
    exit_tool._plan_exists = lambda: agent._get_plan_path().exists()
    agent.set_permission_mode(PermissionMode.PLAN)
    agent._get_plan_path().write_text("# Plan\n1. Do the work\n", encoding="utf-8")
    return agent, exit_tool, client


@pytest.mark.asyncio
async def test_ask_user_request_blocks_until_answered_and_returns_by_name(tmp_path: Path):
    registry = create_default_registry()
    registry.register(AskUserTool())
    client = ScriptedClient(
        [
            [
                ToolCallComplete(
                    "t1",
                    "AskUserQuestion",
                    {
                        "questions": [
                            {
                                "type": "radio",
                                "name": "lang",
                                "message": "Which language?",
                                "options": ["Python", "JavaScript"],
                            },
                            {
                                "type": "checkbox",
                                "name": "features",
                                "message": "Features?",
                                "options": ["CLI", "GUI"],
                            },
                        ]
                    },
                ),
                StreamEnd("end_turn", input_tokens=10, output_tokens=5),
            ],
            [
                TextDelta("Thanks, proceeding with Python."),
                StreamEnd("end_turn", input_tokens=10, output_tokens=5),
            ],
        ]
    )
    agent = Agent(client, registry, "anthropic", work_dir=str(tmp_path))
    conv = ConversationManager()
    conv.add_user_message("Build a tool")

    events = []
    async for event in agent.run(conv):
        events.append(event)
        if isinstance(event, AskUserRequest):
            assert event.questions[0]["name"] == "lang"
            assert event.questions[0]["type"] == "radio"
            assert event.questions[1]["multiSelect"] is True
            event.future.set_result({"lang": "Python", "features": "CLI, GUI"})

    ask_events = [e for e in events if isinstance(e, AskUserRequest)]
    assert len(ask_events) == 1
    results = [e for e in events if isinstance(e, ToolResultEvent)]
    assert len(results) == 1
    assert results[0].tool_name == "AskUserQuestion"
    assert not results[0].is_error
    assert "lang: Python" in results[0].output
    assert "features: CLI, GUI" in results[0].output
    assert client.calls == 2
    loops = [e for e in events if isinstance(e, LoopComplete)]
    assert len(loops) == 1 and loops[0].total_turns == 2


@pytest.mark.asyncio
async def test_ask_user_cancelled_returns_error_result(tmp_path: Path):
    registry = create_default_registry()
    registry.register(AskUserTool())
    client = ScriptedClient(
        [
            [
                ToolCallComplete(
                    "t1",
                    "AskUserQuestion",
                    {"questions": [{"type": "text", "name": "q", "message": "Value?"}]},
                ),
                StreamEnd("end_turn", input_tokens=5, output_tokens=5),
            ],
            [TextDelta("Okay."), StreamEnd("end_turn", input_tokens=5, output_tokens=5)],
        ]
    )
    agent = Agent(client, registry, "anthropic", work_dir=str(tmp_path))
    conv = ConversationManager()
    conv.add_user_message("Go")

    events = []
    async for event in agent.run(conv):
        events.append(event)
        if isinstance(event, AskUserRequest):
            event.future.set_result(None)

    result = next(e for e in events if isinstance(e, ToolResultEvent))
    assert result.is_error
    assert "cancelled" in result.output.lower()


@pytest.mark.asyncio
async def test_ask_user_timeout_returns_error_result(tmp_path: Path, monkeypatch):
    import cbwcode.agent as agent_module

    monkeypatch.setattr(agent_module, "ASK_USER_TIMEOUT_SECONDS", 0.01)

    registry = create_default_registry()
    registry.register(AskUserTool())
    client = ScriptedClient(
        [
            [
                ToolCallComplete(
                    "t1",
                    "AskUserQuestion",
                    {"questions": [{"type": "text", "name": "q", "message": "Value?"}]},
                ),
                StreamEnd("end_turn", input_tokens=5, output_tokens=5),
            ],
            [TextDelta("No answer."), StreamEnd("end_turn", input_tokens=5, output_tokens=5)],
        ]
    )
    agent = Agent(client, registry, "anthropic", work_dir=str(tmp_path))
    conv = ConversationManager()
    conv.add_user_message("Go")

    events = []
    async for event in agent.run(conv):
        events.append(event)
        if isinstance(event, AskUserRequest):
            # 故意不回答，等超时。
            await asyncio.sleep(0)

    result = next(e for e in events if isinstance(e, ToolResultEvent))
    assert result.is_error
    assert "did not respond" in result.output.lower()


@pytest.mark.asyncio
async def test_plan_manual_approval_restores_previous_mode_and_continues_same_run(tmp_path: Path):
    agent, _tool, client = _make_plan_agent(
        tmp_path,
        [
            [
                ToolCallComplete("t1", "ExitPlanMode", {}),
                StreamEnd("end_turn", input_tokens=10, output_tokens=5),
            ],
            [
                TextDelta("Executing the approved plan."),
                StreamEnd("end_turn", input_tokens=10, output_tokens=5),
            ],
        ],
        mode=PermissionMode.ACCEPT_EDITS,
    )
    conv = ConversationManager()
    conv.add_user_message("Plan then implement")

    events = []
    async for event in agent.run(conv):
        events.append(event)
        if isinstance(event, PlanApprovalRequest):
            assert event.plan_path.endswith(".md")
            assert "Do the work" in event.plan
            event.future.set_result(
                PlanApprovalDecision(PlanApprovalChoice.MANUAL)
            )

    plan_idx = next(i for i, e in enumerate(events) if isinstance(e, PlanApprovalRequest))
    assert any(isinstance(e, TurnComplete) for e in events[:plan_idx])
    mode_changes = [e for e in events if isinstance(e, PermissionModeChanged)]
    assert mode_changes and mode_changes[0].mode == PermissionMode.ACCEPT_EDITS
    assert agent.permission_mode == PermissionMode.ACCEPT_EDITS
    assert not agent.plan_mode
    assert client.calls == 2
    user_texts = [m.content for m in conv.history if m.role == "user"]
    assert any(
        "User has approved your plan" in text and "Approved Plan:" in text and "Do the work" in text
        for text in user_texts
    )
    loops = [e for e in events if isinstance(e, LoopComplete)]
    assert len(loops) == 1 and loops[0].total_turns == 2


@pytest.mark.asyncio
async def test_plan_yolo_approval_switches_to_bypass(tmp_path: Path):
    agent, _tool, _client = _make_plan_agent(
        tmp_path,
        [
            [
                ToolCallComplete("t1", "ExitPlanMode", {}),
                StreamEnd("end_turn", input_tokens=10, output_tokens=5),
            ],
            [TextDelta("Done."), StreamEnd("end_turn", input_tokens=10, output_tokens=5)],
        ],
    )
    conv = ConversationManager()
    conv.add_user_message("Plan")

    events = []
    async for event in agent.run(conv):
        events.append(event)
        if isinstance(event, PlanApprovalRequest):
            event.future.set_result(PlanApprovalDecision(PlanApprovalChoice.YOLO))

    mode_changes = [e for e in events if isinstance(e, PermissionModeChanged)]
    assert mode_changes and mode_changes[0].mode == PermissionMode.BYPASS
    assert agent.permission_mode == PermissionMode.BYPASS


@pytest.mark.asyncio
async def test_plan_feedback_stays_in_plan_mode_and_injects_feedback(tmp_path: Path):
    agent, _tool, client = _make_plan_agent(
        tmp_path,
        [
            [
                ToolCallComplete("t1", "ExitPlanMode", {}),
                StreamEnd("end_turn", input_tokens=10, output_tokens=5),
            ],
            [TextDelta("Revising."), StreamEnd("end_turn", input_tokens=10, output_tokens=5)],
        ],
    )
    conv = ConversationManager()
    conv.add_user_message("Plan")

    events = []
    async for event in agent.run(conv):
        events.append(event)
        if isinstance(event, PlanApprovalRequest):
            event.future.set_result(
                PlanApprovalDecision(
                    PlanApprovalChoice.FEEDBACK, "Add a testing step"
                )
            )

    assert agent.permission_mode == PermissionMode.PLAN
    assert client.calls == 2
    assert any(
        "Add a testing step" in m.content
        for m in conv.history
        if m.role == "user"
    )
    assert not any(isinstance(e, PermissionModeChanged) for e in events)


@pytest.mark.asyncio
async def test_plan_cancel_stays_in_plan_mode_and_ends_without_second_llm_call(tmp_path: Path):
    agent, _tool, client = _make_plan_agent(
        tmp_path,
        [
            [
                ToolCallComplete("t1", "ExitPlanMode", {}),
                StreamEnd("end_turn", input_tokens=10, output_tokens=5),
            ]
        ],
    )
    conv = ConversationManager()
    conv.add_user_message("Plan")

    events = []
    async for event in agent.run(conv):
        events.append(event)
        if isinstance(event, PlanApprovalRequest):
            event.future.set_result(
                PlanApprovalDecision(PlanApprovalChoice.CANCEL)
            )

    assert agent.permission_mode == PermissionMode.PLAN
    assert client.calls == 1
    loops = [e for e in events if isinstance(e, LoopComplete)]
    assert len(loops) == 1 and loops[0].total_turns == 1


@pytest.mark.asyncio
async def test_failed_exit_plan_does_not_trigger_plan_approval(tmp_path: Path):
    registry = create_default_registry()
    exit_tool = ExitPlanModeTool()
    registry.register(exit_tool)
    client = ScriptedClient(
        [
            [
                ToolCallComplete("t1", "ExitPlanMode", {}),
                StreamEnd("end_turn", input_tokens=10, output_tokens=5),
            ],
            [TextDelta("I need to write the plan file first."), StreamEnd("end_turn", input_tokens=10, output_tokens=5)],
        ]
    )
    checker = _make_checker(tmp_path, PermissionMode.PLAN)
    agent = Agent(client, registry, "anthropic", work_dir=str(tmp_path), permission_checker=checker)
    exit_tool._is_plan_mode = lambda: agent.plan_mode
    exit_tool._plan_exists = lambda: agent._get_plan_path().exists()
    # 不创建计划文件：ExitPlanMode 应返回错误，而不是弹审批。
    conv = ConversationManager()
    conv.add_user_message("Plan")
    events = []
    async for event in agent.run(conv):
        events.append(event)

    assert not any(isinstance(e, PlanApprovalRequest) for e in events)
    result = next(e for e in events if isinstance(e, ToolResultEvent))
    assert result.is_error
    assert client.calls == 2


@pytest.mark.asyncio
async def test_noninteractive_agent_refuses_ask_user(tmp_path: Path):
    registry = create_default_registry()
    registry.register(AskUserTool())
    agent = Agent(ScriptedClient([]), registry, "anthropic", work_dir=str(tmp_path))
    result = await agent._execute_tool_noninteractive(
        ToolCallComplete(
            "t1",
            "AskUserQuestion",
            {"questions": [{"type": "text", "name": "q", "message": "?"}]},
        )
    )
    assert result.is_error
    assert "non-interactive" in result.output
