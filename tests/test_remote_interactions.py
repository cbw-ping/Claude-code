"""RemoteServer / DesktopBridge 共用后端的交互协议测试。"""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, AsyncIterator
from unittest.mock import patch

import pytest

from cbwcode.agent import PermissionResponse
from cbwcode.client import LLMClient
from cbwcode.config import ProviderConfig
from cbwcode.conversation import ConversationManager
from cbwcode.interactions import PlanApprovalChoice
from cbwcode.permissions import PermissionMode
from cbwcode.remote import RemoteServer
from cbwcode.tools import create_default_registry
from cbwcode.tools.ask_user import AskUserTool
from cbwcode.tools.base import StreamEnd, StreamEvent, TextDelta, ToolCallComplete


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


def _provider() -> ProviderConfig:
    return ProviderConfig(
        name="test",
        protocol="anthropic",
        base_url="http://localhost",
        model="claude-sonnet-4",
        api_key="test",
        context_window=100_000,
    )


def _config() -> SimpleNamespace:
    return SimpleNamespace(
        enable_fork=False,
        enable_verification_agent=False,
        enable_coordinator_mode=False,
        worktree=None,
    )


def _runtime_server(tmp_path: Path, client: ScriptedClient):
    from cbwcode.gui.bridge import DesktopBridge

    server = DesktopBridge(
        providers=[_provider()],
        permission_mode=PermissionMode.DEFAULT,
        work_dir=tmp_path,
        config=_config(),
    )
    with patch("cbwcode.remote.create_client", return_value=client):
        runtime = server._build_runtime(tmp_path)
    assert runtime is not None
    # 避免测试结束时后台记忆提取任务继续调 LLM。
    runtime.agent.memory_manager = None
    runtime.agent._consolidator = None
    server._activate_runtime(runtime)
    return server, runtime


def test_runtime_registers_interaction_tools(tmp_path: Path):
    server, runtime = _runtime_server(tmp_path, ScriptedClient([]))
    ask_tool = runtime.registry.get("AskUserQuestion")
    exit_tool = runtime.registry.get("ExitPlanMode")
    assert isinstance(ask_tool, AskUserTool)
    assert getattr(ask_tool, "requires_user_input", False) is True
    assert exit_tool is not None
    # 回调必须绑定到当前 runtime 的 Agent，而不是全局状态。
    assert exit_tool._is_plan_mode() is False


@pytest.mark.asyncio
async def test_permission_and_ask_and_plan_response_handlers(tmp_path: Path):
    server = RemoteServer(providers=[], work_dir=tmp_path)
    loop = asyncio.get_running_loop()

    perm_future = loop.create_future()
    server._pending_perms["perm_1"] = perm_future
    server._pending_perm_payloads["perm_1"] = {"type": "permission_request", "data": {}}
    server._handle_permission_response({"id": "perm_1", "response": "allowAlways"})
    assert await perm_future == PermissionResponse.ALLOW_ALWAYS
    assert "perm_1" not in server._pending_perms
    assert "perm_1" not in server._pending_perm_payloads

    ask_future = loop.create_future()
    server._pending_asks["ask_1"] = ask_future
    server._pending_ask_payloads["ask_1"] = {"type": "ask_user_request", "data": {}}
    server._handle_ask_user_response(
        {"id": "ask_1", "answers": {"framework": "React", "features": ["A", "B"]}}
    )
    assert await ask_future == {"framework": "React", "features": "A, B"}

    ask_cancel_future = loop.create_future()
    server._pending_asks["ask_2"] = ask_cancel_future
    server._handle_ask_user_response({"id": "ask_2", "cancelled": True})
    assert await ask_cancel_future is None

    plan_future = loop.create_future()
    server._pending_plans["plan_1"] = plan_future
    server._pending_plan_payloads["plan_1"] = {"type": "plan_approval_request", "data": {}}
    server._handle_plan_approval_response(
        {"id": "plan_1", "choice": "feedback", "feedback": "Add tests"}
    )
    decision = await plan_future
    assert decision.choice == PlanApprovalChoice.FEEDBACK
    assert decision.feedback == "Add tests"

    # 未知 id / 重复响应必须安全忽略。
    server._handle_ask_user_response({"id": "missing", "answers": {}})
    server._handle_plan_approval_response({"id": "plan_1", "choice": "yolo"})


@pytest.mark.asyncio
async def test_cancel_resolves_all_pending_interactions(tmp_path: Path):
    server = RemoteServer(providers=[], work_dir=tmp_path)
    loop = asyncio.get_running_loop()
    perm = loop.create_future()
    ask = loop.create_future()
    plan = loop.create_future()
    server._pending_perms["p"] = perm
    server._pending_asks["a"] = ask
    server._pending_plans["l"] = plan

    server._resolve_pending_interactions_on_cancel()

    assert await perm == PermissionResponse.DENY
    assert await ask is None
    assert (await plan).choice == PlanApprovalChoice.CANCEL
    assert not server._pending_perms
    assert not server._pending_asks
    assert not server._pending_plans


def test_pending_interaction_snapshot_prefers_ask_then_plan_then_permission(tmp_path: Path):
    server = RemoteServer(providers=[], work_dir=tmp_path)
    server._pending_perm_payloads["p"] = {"type": "permission_request", "data": {"id": "p"}}
    assert server._pending_interaction_snapshot()["type"] == "permission_request"
    server._pending_plan_payloads["l"] = {"type": "plan_approval_request", "data": {"id": "l"}}
    assert server._pending_interaction_snapshot()["type"] == "plan_approval_request"
    server._pending_ask_payloads["a"] = {"type": "ask_user_request", "data": {"id": "a"}}
    assert server._pending_interaction_snapshot()["type"] == "ask_user_request"


@pytest.mark.asyncio
async def test_remote_ask_user_roundtrip(tmp_path: Path):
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
                                "name": "framework",
                                "message": "Which framework?",
                                "options": ["React", "Vue"],
                            }
                        ]
                    },
                ),
                StreamEnd("end_turn", input_tokens=10, output_tokens=5),
            ],
            [TextDelta("Using React."), StreamEnd("end_turn", input_tokens=10, output_tokens=5)],
        ]
    )
    server, _runtime = _runtime_server(tmp_path, client)
    sent: list[dict[str, Any]] = []

    async def fake_broadcast(message: dict[str, Any]) -> None:
        sent.append(message)
        if message["type"] == "ask_user_request":
            data = message["data"]
            asyncio.get_running_loop().call_soon(
                server._handle_ask_user_response,
                {"id": data["id"], "answers": {"framework": "React"}},
            )

    server._broadcast = fake_broadcast  # type: ignore[method-assign]
    await server._handle_user_message("Help me choose")

    types = [m["type"] for m in sent]
    assert "ask_user_request" in types
    assert "tool_result" in types
    assert "loop_complete" in types
    ask_payload = next(m["data"] for m in sent if m["type"] == "ask_user_request")
    assert ask_payload["questions"][0]["name"] == "framework"
    assert ask_payload["questions"][0]["question"] == "Which framework?"
    tool_result = next(m["data"] for m in sent if m["type"] == "tool_result")
    assert "framework: React" in tool_result["output"]
    assert tool_result["isError"] is False
    assert not server._streaming


@pytest.mark.asyncio
async def test_remote_plan_approval_roundtrip_restores_mode(tmp_path: Path):
    client = ScriptedClient(
        [
            [
                ToolCallComplete("t1", "ExitPlanMode", {}),
                StreamEnd("end_turn", input_tokens=10, output_tokens=5),
            ],
            [TextDelta("Executing."), StreamEnd("end_turn", input_tokens=10, output_tokens=5)],
        ]
    )
    server, runtime = _runtime_server(tmp_path, client)
    agent = runtime.agent
    agent.set_permission_mode(PermissionMode.ACCEPT_EDITS)
    agent.set_permission_mode(PermissionMode.PLAN)
    agent._get_plan_path().write_text("# Plan\nImplement it\n", encoding="utf-8")

    sent: list[dict[str, Any]] = []

    async def fake_broadcast(message: dict[str, Any]) -> None:
        sent.append(message)
        if message["type"] == "plan_approval_request":
            data = message["data"]
            asyncio.get_running_loop().call_soon(
                server._handle_plan_approval_response,
                {"id": data["id"], "choice": "manual"},
            )

    server._broadcast = fake_broadcast  # type: ignore[method-assign]
    await server._handle_user_message("Plan and implement")

    plan_msg = next(m for m in sent if m["type"] == "plan_approval_request")
    assert "Plan" in plan_msg["data"]["plan"]
    assert plan_msg["data"]["planPath"].endswith(".md")
    mode_msg = next(m for m in sent if m["type"] == "permission_mode")
    assert mode_msg["data"]["mode"] == "acceptEdits"
    assert agent.permission_mode == PermissionMode.ACCEPT_EDITS
    assert any(m["type"] == "loop_complete" for m in sent)
    assert client.calls == 2


@pytest.mark.asyncio
async def test_remote_slash_plan_switches_mode_and_broadcasts(tmp_path: Path):
    from cbwcode.gui.bridge import DesktopBridge

    server = DesktopBridge(
        providers=[],
        permission_mode=PermissionMode.DEFAULT,
        work_dir=tmp_path,
    )
    server.agent = AgentStub()  # type: ignore[assignment]
    sent: list[dict[str, Any]] = []

    async def fake_broadcast(message: dict[str, Any]) -> None:
        sent.append(message)

    server._broadcast = fake_broadcast  # type: ignore[method-assign]
    await server._handle_slash_command("/plan")
    # set_plan_mode 使用 ensure_future 广播，给事件循环一次调度机会。
    await asyncio.sleep(0)
    assert server.agent.permission_mode == PermissionMode.PLAN
    assert any(
        m["type"] == "permission_mode" and m["data"]["mode"] == "plan"
        for m in sent
    )


class AgentStub:
    def __init__(self) -> None:
        self.permission_mode = PermissionMode.DEFAULT
        self.pre_plan_mode = PermissionMode.DEFAULT

    def set_permission_mode(self, mode: PermissionMode) -> None:
        if mode == PermissionMode.PLAN and self.permission_mode != PermissionMode.PLAN:
            self.pre_plan_mode = self.permission_mode
        self.permission_mode = mode

    def clear_active_skills(self) -> None:
        pass


class FakeWebSocket:
    def __init__(self, messages: list[dict[str, Any]]) -> None:
        import json

        self._json = json
        self._messages = [json.dumps(m) for m in messages]
        self.sent: list[dict[str, Any]] = []

    async def send(self, raw: str) -> None:
        self.sent.append(self._json.loads(raw))

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        if not self._messages:
            raise StopAsyncIteration
        return self._messages.pop(0)


@pytest.mark.asyncio
async def test_ws_handler_dispatches_permission_ask_and_plan_responses(tmp_path: Path):
    server = RemoteServer(providers=[], work_dir=tmp_path)
    loop = asyncio.get_running_loop()
    perm = loop.create_future()
    ask = loop.create_future()
    plan = loop.create_future()
    server._pending_perms["perm_1"] = perm
    server._pending_asks["ask_1"] = ask
    server._pending_plans["plan_1"] = plan

    ws = FakeWebSocket(
        [
            {"type": "permission_response", "data": {"id": "perm_1", "response": "allow"}},
            {"type": "ask_user_response", "data": {"id": "ask_1", "answers": {"q": "A"}}},
            {"type": "plan_approval_response", "data": {"id": "plan_1", "choice": "yolo"}},
        ]
    )
    await server._ws_handler(ws)

    assert await perm == PermissionResponse.ALLOW
    assert await ask == {"q": "A"}
    assert (await plan).choice == PlanApprovalChoice.YOLO


@pytest.mark.asyncio
async def test_desktop_bridge_cancel_resolves_pending_interactions(tmp_path: Path):
    from cbwcode.gui.bridge import DesktopBridge

    bridge = DesktopBridge(
        providers=[],
        permission_mode=PermissionMode.DEFAULT,
        work_dir=tmp_path,
    )
    loop = asyncio.get_running_loop()
    ask = loop.create_future()
    plan = loop.create_future()
    bridge._pending_asks["a"] = ask
    bridge._pending_plans["p"] = plan

    handled = await bridge._handle_extension_message("cancel", {})
    assert handled is True
    assert await ask is None
    assert (await plan).choice == PlanApprovalChoice.CANCEL


@pytest.mark.asyncio
async def test_desktop_request_sync_includes_pending_interaction(tmp_path: Path):
    import json

    from cbwcode.gui.bridge import DesktopBridge

    bridge = DesktopBridge(
        providers=[],
        permission_mode=PermissionMode.DEFAULT,
        work_dir=tmp_path,
    )
    payload = {"id": "plan_1", "planPath": "/tmp/p.md", "plan": "# Plan"}
    bridge._pending_plan_payloads["plan_1"] = {
        "type": "plan_approval_request",
        "data": payload,
    }

    class Conn:
        def __init__(self) -> None:
            self.sent: list[dict[str, Any]] = []

        async def send(self, raw: str) -> None:
            self.sent.append(json.loads(raw))

    conn = Conn()
    handled = await bridge._handle_extension_message("request_sync", {}, conn)
    assert handled is True
    message = conn.sent[0]
    assert message["type"] == "session_history"
    assert message["data"]["pendingInteraction"]["type"] == "plan_approval_request"
    assert message["data"]["pendingInteraction"]["data"]["id"] == "plan_1"
