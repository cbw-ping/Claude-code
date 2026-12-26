"""P3 方案 A：桌面端进程内团队的观察、控制与人工计划审批测试。"""
from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any, AsyncIterator
from unittest.mock import patch

import pytest

from cbwcode.agent import Agent
from cbwcode.agents.loader import AgentLoader
from cbwcode.agents.task_manager import TaskManager
from cbwcode.agents.trace import TraceManager
from cbwcode.client import LLMClient
from cbwcode.config import ProviderConfig, SandboxAppConfig, WorktreeConfig
from cbwcode.conversation import ConversationManager
from cbwcode.permissions import PermissionMode
from cbwcode.teams import protocol
from cbwcode.teams.manager import TeamManager
from cbwcode.teams.mailbox import Mailbox
from cbwcode.teams.models import BackendType, TeammateInfo
from cbwcode.teams.progress import TeammateProgress
from cbwcode.teams.spawn_inprocess import spawn_inprocess_teammate
from cbwcode.tools import create_default_registry
from cbwcode.tools.agent_tool import AgentTool, AgentToolParams
from cbwcode.tools.base import StreamEnd, StreamEvent, TextDelta
from cbwcode.worktree.manager import WorktreeManager


class ScriptedClient(LLMClient):
    def __init__(self, responses: list[list[StreamEvent]] | None = None) -> None:
        self._responses = list(responses or [])
        self.calls = 0

    async def stream(
        self,
        conversation: ConversationManager,
        system: str = "",
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        if self.calls >= len(self._responses):
            yield TextDelta("done")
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
        worktree=WorktreeConfig(),
        sandbox=SandboxAppConfig(),
    )


def _init_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=str(path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=str(path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(path), capture_output=True, check=True)
    (path / "README.md").write_text("init\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(path), capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(path), capture_output=True, check=True)
    return path


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    return _init_git_repo(tmp_path / "repo")


def _capture_broadcast(bridge):
    sent: list[dict[str, Any]] = []

    async def fake_broadcast(message: dict[str, Any]) -> None:
        sent.append(message)

    bridge._broadcast = fake_broadcast  # type: ignore[method-assign]
    return sent


def test_team_snapshot_exposes_member_progress():
    manager = TeamManager(teammate_mode="in-process", is_interactive=False)
    team = manager.create_team(
        name="demo",
        lead_agent_id="lead-1",
        description="demo team",
        teammate_mode="in-process",
        is_interactive=False,
    )
    progress = TeammateProgress(name="alice", team_name=team.name, status="running")
    progress.record_tool_use("ReadFile", {"file_path": "a.py"})
    progress.record_tokens(1200, 300)
    progress.last_message = "looking at a.py"
    member = TeammateInfo(
        name="alice",
        agent_id="a1",
        agent_type="general-purpose",
        model="inherit",
        worktree_path="/tmp/wt",
        backend_type="in-process",
        is_active=True,
        progress=progress,
    )
    manager.register_member(team.name, member)

    snapshot = manager.teams_snapshot()
    assert snapshot[0]["name"] == team.name
    assert snapshot[0]["memberCount"] == 1
    entry = snapshot[0]["members"][0]
    assert entry["name"] == "alice"
    assert entry["status"] == "running"
    assert entry["isolation"] == "worktree"
    assert entry["tokens"] == 1500
    assert entry["toolUseCount"] == 1
    assert "Reading a.py" in entry["activity"]
    assert entry["lastMessage"] == "looking at a.py"


def test_desktop_team_manager_defaults_to_in_process_even_in_tmux(monkeypatch):
    monkeypatch.setenv("TMUX", "/tmp/tmux-test")
    manager = TeamManager(teammate_mode="in-process", is_interactive=False)
    assert manager.detect_backend() == BackendType.IN_PROCESS


class FakePlanAgent:
    def __init__(self, plan_path: Path) -> None:
        self.permission_mode = PermissionMode.PLAN
        self._plan_path = plan_path
        self.calls = 0
        self.prompts: list[str] = []
        self.team_name = ""
        self._team_manager = None

    @property
    def plan_mode(self) -> bool:
        return self.permission_mode == PermissionMode.PLAN

    def set_permission_mode(self, mode: PermissionMode) -> None:
        self.permission_mode = mode

    def _get_plan_path(self) -> Path:
        return self._plan_path

    async def run_to_completion(self, task: str, conversation=None, event_callback=None) -> str:
        self.calls += 1
        self.prompts.append(task)
        return f"turn-{self.calls}"


@pytest.mark.asyncio
async def test_human_plan_approval_switches_teammate_to_bypass_and_continues(tmp_path: Path):
    plan_path = tmp_path / "plan.md"
    plan_path.write_text("# Plan\n1. Change code\n", encoding="utf-8")
    agent = FakePlanAgent(plan_path)
    mailbox = Mailbox(tmp_path / "inbox")
    member = TeammateInfo(
        name="alice",
        agent_id="a1",
        agent_type="general-purpose",
        model="inherit",
        worktree_path=str(tmp_path),
        backend_type="in-process",
    )
    approvals: list[tuple[str, str, str]] = []
    statuses_during_approval: list[str] = []

    async def approver(team_name: str, member_name: str, plan: str) -> tuple[bool, str]:
        approvals.append((team_name, member_name, plan))
        statuses_during_approval.append(member.progress.status)
        return True, ""

    handle = spawn_inprocess_teammate(
        agent=agent,
        prompt="work",
        name="alice",
        member=member,
        team_name="demo",
        mailbox=mailbox,
        lead_key="lead-1",
        plan_approver=approver,
    )

    for _ in range(50):
        if agent.calls >= 2:
            break
        await asyncio.sleep(0.02)

    assert approvals
    assert approvals[0][0] == "demo"
    assert approvals[0][1] == "alice"
    assert "Change code" in approvals[0][2]
    assert statuses_during_approval == ["awaiting plan approval"]
    assert agent.permission_mode == PermissionMode.BYPASS
    assert agent.calls >= 2
    assert member.progress is not None
    assert member.progress.status in {"running", "idle"}

    mailbox.write(
        "alice",
        protocol.shutdown_request("lead-1", "alice", "done"),
    )
    await asyncio.wait_for(handle.task, timeout=3)


@pytest.mark.asyncio
async def test_human_plan_rejection_keeps_plan_mode_and_returns_feedback(tmp_path: Path):
    plan_path = tmp_path / "plan.md"
    plan_path.write_text("# Plan\n", encoding="utf-8")
    agent = FakePlanAgent(plan_path)
    mailbox = Mailbox(tmp_path / "inbox")
    member = TeammateInfo(
        name="alice",
        agent_id="a1",
        agent_type="general-purpose",
        model="inherit",
        worktree_path=str(tmp_path),
        backend_type="in-process",
    )

    approval_calls = 0

    async def approver(team_name: str, member_name: str, plan: str) -> tuple[bool, str]:
        nonlocal approval_calls
        approval_calls += 1
        if approval_calls == 1:
            return False, "请补充测试步骤"
        # 第二次进入审批时挂起，等待测试取消；避免假 Agent 无暂停地循环。
        await asyncio.Event().wait()
        return False, ""

    handle = spawn_inprocess_teammate(
        agent=agent,
        prompt="work",
        name="alice",
        member=member,
        team_name="demo",
        mailbox=mailbox,
        lead_key="lead-1",
        plan_approver=approver,
    )

    for _ in range(50):
        if agent.calls >= 2:
            break
        await asyncio.sleep(0.02)

    assert agent.permission_mode == PermissionMode.PLAN
    assert agent.calls >= 2
    assert any("请补充测试步骤" in p for p in agent.prompts)

    handle.cancel()
    with pytest.raises(asyncio.CancelledError):
        await handle.task


@pytest.mark.asyncio
async def test_agent_tool_plan_mode_teammate_gets_exit_plan_tool_and_approver(git_repo: Path):
    parent = Agent(
        client=ScriptedClient(),
        registry=create_default_registry(),
        protocol="anthropic",
        work_dir=str(git_repo),
    )
    parent._full_registry = parent.registry
    sentinel = object()
    parent.team_plan_approver = sentinel
    worktree_manager = WorktreeManager(str(git_repo))
    team_manager = TeamManager(
        worktree_manager=worktree_manager,
        trace_manager=TraceManager(),
        teammate_mode="in-process",
        is_interactive=False,
    )
    team_manager.create_team(
        name="demo",
        lead_agent_id=parent.agent_id,
        teammate_mode="in-process",
        is_interactive=False,
    )
    captured: dict[str, Any] = {}

    class FakeHandle:
        done = False

        def cancel(self) -> None:
            self.done = True

    def fake_spawn(**kwargs):
        captured.update(kwargs)
        return FakeHandle()

    tool = AgentTool(
        agent_loader=AgentLoader(str(git_repo)),
        task_manager=TaskManager(),
        trace_manager=TraceManager(),
        parent_agent=parent,
        enable_fork=False,
        worktree_manager=worktree_manager,
        team_manager=team_manager,
    )
    tool._agent_loader.load_all()

    with patch("cbwcode.teams.spawn_inprocess.spawn_inprocess_teammate", side_effect=fake_spawn):
        result = await tool.execute(
            AgentToolParams(
                prompt="investigate",
                description="planning teammate",
                team_name="demo",
                name="planner",
                plan_mode_required=True,
            )
        )

    assert not result.is_error
    spawned_agent = captured["agent"]
    assert spawned_agent.plan_mode is True
    assert spawned_agent.registry.get("ExitPlanMode") is not None
    assert "Plan mode is active" in spawned_agent.instructions_content
    assert captured["plan_approver"] is sentinel
    assert captured["team_name"] == "demo"
    assert captured["member"].name == "planner"


@pytest.mark.asyncio
async def test_desktop_status_and_team_controls(tmp_path: Path):
    from cbwcode.gui.bridge import DesktopBridge

    bridge = DesktopBridge(
        providers=[_provider()],
        permission_mode=PermissionMode.DEFAULT,
        work_dir=tmp_path,
        config=_config(),
    )
    bridge.team_manager = TeamManager(
        teammate_mode="in-process", is_interactive=False
    )
    team = bridge.team_manager.create_team(
        "demo", "lead-1", teammate_mode="in-process", is_interactive=False
    )
    progress = TeammateProgress(name="alice", team_name=team.name, status="running")
    progress.record_tokens(10, 5)
    member = TeammateInfo(
        name="alice",
        agent_id="a1",
        agent_type="general-purpose",
        model="inherit",
        worktree_path=str(tmp_path),
        backend_type="in-process",
        is_active=True,
        progress=progress,
    )
    bridge.team_manager.register_member(team.name, member)

    payload = bridge._status_payload()
    team_payload = next(t for t in payload["teams"] if t["name"] == team.name)
    assert team_payload["memberCount"] == 1
    assert team_payload["members"][0]["name"] == "alice"
    assert team_payload["members"][0]["status"] == "running"

    sent = _capture_broadcast(bridge)
    stopped: list[str] = []

    class FakeHandle:
        done = False

        def cancel(self) -> None:
            stopped.append("alice")
            self.done = True

    handle = FakeHandle()
    bridge.team_manager.register_inprocess_handle("a1", handle)

    handled = await bridge._handle_extension_message(
        "team_stop_member", {"teamName": team.name, "memberName": "alice"}
    )
    assert handled is True
    assert stopped == ["alice"]
    assert member.is_active is False
    assert any(
        m["type"] == "system" and "已停止队友" in m["data"].get("message", "")
        for m in sent
    )

    # 重置换一个 live member 测试人工发消息。
    member.is_active = True
    handled = await bridge._handle_extension_message(
        "team_send_message",
        {"teamName": team.name, "memberName": "alice", "content": "请先写测试"},
    )
    assert handled is True
    mailbox = bridge.team_manager.get_mailbox(team.name)
    messages = mailbox.consume("a1")
    assert len(messages) == 1
    assert messages[0].from_agent == "user"
    assert "请先写测试" in messages[0].text


@pytest.mark.asyncio
async def test_desktop_team_plan_approval_roundtrip_via_ws_message(tmp_path: Path):
    from cbwcode.gui.bridge import DesktopBridge

    bridge = DesktopBridge(
        providers=[_provider()],
        permission_mode=PermissionMode.DEFAULT,
        work_dir=tmp_path,
        config=_config(),
    )
    sent = _capture_broadcast(bridge)
    approval_task = asyncio.create_task(
        bridge._request_team_plan_approval("demo", "planner", "# Plan\nDo it")
    )
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    request = next(m for m in sent if m["type"] == "team_plan_approval_request")
    assert request["data"]["teamName"] == "demo"
    assert request["data"]["memberName"] == "planner"
    assert "Do it" in request["data"]["plan"]

    handled = await bridge._handle_extension_message(
        "team_plan_approval_response",
        {
            "id": request["data"]["id"],
            "approve": False,
            "feedback": "补上测试步骤",
        },
    )
    assert handled is True
    approved, feedback = await approval_task
    assert approved is False
    assert feedback == "补上测试步骤"
    assert any(m["type"] == "team_plan_approval_closed" for m in sent)
    assert not bridge._pending_team_approvals


@pytest.mark.asyncio
async def test_desktop_agent_receives_human_plan_approver(tmp_path: Path):
    from cbwcode.gui.bridge import DesktopBridge

    bridge = DesktopBridge(
        providers=[_provider()],
        permission_mode=PermissionMode.DEFAULT,
        work_dir=tmp_path,
        config=_config(),
    )
    with patch("cbwcode.remote.create_client", return_value=ScriptedClient()):
        runtime = bridge._build_runtime(tmp_path)
    assert runtime is not None
    bridge._activate_runtime(runtime)
    assert bridge.agent is not None
    assert bridge.agent.team_plan_approver == bridge._request_team_plan_approval


@pytest.mark.asyncio
async def test_agent_tool_spawns_observable_long_running_in_process_teammate(git_repo: Path):
    import contextlib

    client = ScriptedClient()
    parent = Agent(
        client=client,
        registry=create_default_registry(),
        protocol="anthropic",
        work_dir=str(git_repo),
    )
    parent._full_registry = parent.registry
    worktree_manager = WorktreeManager(str(git_repo))
    team_manager = TeamManager(
        worktree_manager=worktree_manager,
        trace_manager=TraceManager(),
        teammate_mode="in-process",
        is_interactive=False,
    )
    team_manager.create_team(
        name="demo",
        lead_agent_id=parent.agent_id,
        teammate_mode="in-process",
        is_interactive=False,
    )
    tool = AgentTool(
        agent_loader=AgentLoader(str(git_repo)),
        task_manager=TaskManager(),
        trace_manager=TraceManager(),
        parent_agent=parent,
        enable_fork=False,
        worktree_manager=worktree_manager,
        team_manager=team_manager,
    )
    tool._agent_loader.load_all()

    result = await tool.execute(
        AgentToolParams(
            prompt="say hi",
            description="basic teammate",
            team_name="demo",
            name="worker",
        )
    )
    assert not result.is_error
    assert "Backend: in-process" in result.output

    team = team_manager.get_team("demo")
    assert team is not None
    member = team.get_member("worker")
    assert member is not None
    assert member.progress is not None
    handle = team_manager._inprocess_handles.get(member.agent_id)
    assert handle is not None and not handle.done

    for _ in range(50):
        if member.progress.status == "idle":
            break
        await asyncio.sleep(0.02)

    snapshot = team_manager.teams_snapshot()
    worker_data = snapshot[0]["members"][0]
    assert worker_data["name"] == "worker"
    assert worker_data["status"] == "idle"
    assert worker_data["isActive"] is False
    assert worker_data["tokens"] == member.progress.token_count

    stopped = team_manager.stop_member("worker")
    assert stopped is not None and stopped[1] is True
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.wait_for(handle.task, timeout=2)
    assert member.progress.status == "stopped"


@pytest.mark.asyncio
async def test_agent_tool_uses_shared_workspace_in_non_git_dir(tmp_path: Path):
    import contextlib

    workspace = tmp_path / "plain-folder"
    workspace.mkdir()
    (workspace / "notes.txt").write_text("hello\n", encoding="utf-8")
    client = ScriptedClient()
    parent = Agent(
        client=client,
        registry=create_default_registry(),
        protocol="anthropic",
        work_dir=str(workspace),
    )
    parent._full_registry = parent.registry
    worktree_manager = WorktreeManager(str(workspace))
    team_manager = TeamManager(
        worktree_manager=worktree_manager,
        trace_manager=TraceManager(),
        teammate_mode="in-process",
        is_interactive=False,
    )
    team_manager.create_team(
        name="demo",
        lead_agent_id=parent.agent_id,
        teammate_mode="in-process",
        is_interactive=False,
    )
    tool = AgentTool(
        agent_loader=AgentLoader(str(workspace)),
        task_manager=TaskManager(),
        trace_manager=TraceManager(),
        parent_agent=parent,
        enable_fork=False,
        worktree_manager=worktree_manager,
        team_manager=team_manager,
    )
    tool._agent_loader.load_all()

    result = await tool.execute(
        AgentToolParams(
            prompt="read notes",
            description="shared workspace teammate",
            team_name="demo",
            name="worker",
        )
    )

    assert not result.is_error
    assert "Isolation: shared workspace" in result.output
    assert "Workspace:" in result.output
    # 非 Git 目录不能被偷偷初始化成 Git 仓库，也不能残留空的 worktree 目录。
    assert not (workspace / ".git").exists()
    assert not (workspace / ".cbwcode" / "worktrees").exists()

    team = team_manager.get_team("demo")
    member = team.get_member("worker")
    assert member is not None
    assert member.isolation == "shared"
    assert member.worktree_path == ""
    handle = team_manager._inprocess_handles.get(member.agent_id)
    assert handle is not None
    assert handle.agent.work_dir == str(workspace.resolve())
    assert "shared project workspace" in handle.agent.instructions_content

    for _ in range(50):
        if member.progress is not None and member.progress.status == "idle":
            break
        await asyncio.sleep(0.02)

    stopped = team_manager.stop_member("worker")
    assert stopped is not None and stopped[1] is True
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.wait_for(handle.task, timeout=2)


@pytest.mark.asyncio
async def test_agent_tool_respects_explicit_shared_isolation_in_git_repo(git_repo: Path):
    from unittest.mock import patch

    parent = Agent(
        client=ScriptedClient(),
        registry=create_default_registry(),
        protocol="anthropic",
        work_dir=str(git_repo),
    )
    parent._full_registry = parent.registry
    worktree_manager = WorktreeManager(str(git_repo))
    assert worktree_manager.can_create_worktree() is True
    team_manager = TeamManager(
        worktree_manager=worktree_manager,
        trace_manager=TraceManager(),
        teammate_mode="in-process",
        is_interactive=False,
    )
    team_manager.create_team(
        name="demo",
        lead_agent_id=parent.agent_id,
        teammate_mode="in-process",
        is_interactive=False,
    )
    captured: dict[str, Any] = {}

    class FakeHandle:
        done = False

        def cancel(self) -> None:
            self.done = True

    def fake_spawn(**kwargs):
        captured.update(kwargs)
        return FakeHandle()

    tool = AgentTool(
        agent_loader=AgentLoader(str(git_repo)),
        task_manager=TaskManager(),
        trace_manager=TraceManager(),
        parent_agent=parent,
        enable_fork=False,
        worktree_manager=worktree_manager,
        team_manager=team_manager,
    )
    tool._agent_loader.load_all()
    with patch("cbwcode.teams.spawn_inprocess.spawn_inprocess_teammate", side_effect=fake_spawn):
        result = await tool.execute(
            AgentToolParams(
                prompt="work in shared",
                description="shared teammate",
                team_name="demo",
                name="worker",
                isolation="none",
            )
        )

    assert not result.is_error
    assert "Isolation: shared workspace" in result.output
    assert captured["agent"].work_dir == str(git_repo.resolve())
    member = team_manager.get_team("demo").get_member("worker")
    assert member is not None
    assert member.isolation == "shared"
    assert member.worktree_path == ""
    assert not worktree_manager.active
    assert not (git_repo / ".cbwcode" / "worktrees").exists()
