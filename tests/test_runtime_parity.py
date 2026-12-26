"""TUI 与桌面端共享运行时及非交互能力对齐测试（P0-P2）。"""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, AsyncIterator
from unittest.mock import patch

import pytest

from cbwcode.client import LLMClient
from cbwcode.config import (
    ProviderConfig,
    SandboxAppConfig,
    WorktreeConfig,
)
from cbwcode.conversation import ConversationManager, Message
from cbwcode.memory.auto_memory import MemoryManager
from cbwcode.permissions import PermissionMode
from cbwcode.runtime import (
    RuntimeOptions,
    build_agent_runtime,
    prefetch_relevant_memories,
)
from cbwcode.tools.base import StreamEnd, StreamEvent, TextDelta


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


async def _desktop_bridge(tmp_path: Path, client: ScriptedClient):
    from cbwcode.gui.bridge import DesktopBridge

    bridge = DesktopBridge(
        providers=[_provider()],
        permission_mode=PermissionMode.DEFAULT,
        work_dir=tmp_path,
        config=_config(),
    )
    with patch("cbwcode.remote.create_client", return_value=client):
        runtime = bridge._build_runtime(tmp_path)
    assert runtime is not None
    bridge._activate_runtime(runtime)
    return bridge, runtime


def _capture_broadcast(bridge):
    sent: list[dict[str, Any]] = []

    async def fake_broadcast(message: dict[str, Any]) -> None:
        sent.append(message)

    bridge._broadcast = fake_broadcast  # type: ignore[method-assign]
    return sent


def test_shared_runtime_builder_registers_full_tui_capability_set(tmp_path: Path):
    runtime = build_agent_runtime(
        RuntimeOptions(
            work_dir=tmp_path,
            provider=_provider(),
            client=ScriptedClient(),
            supports_rich_interactions=True,
            team_interactive=True,
        )
    )
    assert runtime is not None

    tool_names = {tool.name for tool in runtime.registry.list_tools()}
    expected_tools = {
        "ReadFile",
        "WriteFile",
        "EditFile",
        "Bash",
        "Glob",
        "Grep",
        "LoadSkill",
        "InstallSkill",
        "ToolSearch",
        "AskUserQuestion",
        "ExitPlanMode",
        "EnterWorktree",
        "ExitWorktree",
        "Agent",
        "TeamCreate",
        "TeamDelete",
        "TaskStop",
        "SyntheticOutput",
    }
    assert expected_tools <= tool_names

    command_names = {cmd.name for cmd in runtime.command_registry.list_commands()}
    expected_commands = {
        "clear",
        "compact",
        "permission",
        "plan",
        "session",
        "skill",
        "rewind",
        "sandbox",
        "tasks",
        "trace",
        "worktree",
        "help",
    }
    assert expected_commands <= command_names

    assert runtime.agent.file_history is runtime.file_history
    assert runtime.registry.get("WriteFile").file_history is runtime.file_history
    assert runtime.registry.get("EditFile").file_history is runtime.file_history
    assert runtime.install_skill_tool._loader is runtime.skill_loader
    assert runtime.agent._team_manager is runtime.team_manager
    assert runtime.agent._full_registry is runtime.registry
    assert runtime.worktree_manager is not None
    assert runtime.skill_executor is not None
    assert runtime.task_manager is not None
    assert runtime.trace_manager is not None


def test_shared_runtime_builder_applies_coordinator_filter(tmp_path: Path):
    runtime = build_agent_runtime(
        RuntimeOptions(
            work_dir=tmp_path,
            provider=_provider(),
            client=ScriptedClient(),
            enable_coordinator_mode=True,
            supports_rich_interactions=True,
        )
    )
    assert runtime is not None
    assert runtime.agent.coordinator_mode is True
    # Agent 看到裁剪后的工具集，完整注册表仍保留给 MCP / 文件历史等基础设施。
    assert runtime.agent.registry.get("ReadFile") is None
    assert runtime.agent.registry.get("Agent") is not None
    assert runtime.registry.get("ReadFile") is not None
    assert runtime.agent._full_registry is runtime.registry


def test_shared_runtime_builder_attaches_os_sandbox(tmp_path: Path, monkeypatch):
    class FakeSandbox:
        def available(self) -> bool:
            return True

        def wrap(self, command: str, config) -> str:
            return f"sandboxed:{command}"

    fake = FakeSandbox()
    monkeypatch.setattr("cbwcode.sandbox.create_sandbox", lambda: fake)

    runtime = build_agent_runtime(
        RuntimeOptions(
            work_dir=tmp_path,
            provider=_provider(),
            client=ScriptedClient(),
            sandbox_config=SandboxAppConfig(
                enabled=True, auto_allow=True, network_enabled=False
            ),
        )
    )
    assert runtime is not None
    bash = runtime.registry.get("Bash")
    assert bash.sandbox is fake
    assert bash.sandbox_config is not None
    assert str(tmp_path.resolve()) in bash.sandbox_config.allow_write
    assert runtime.permission_checker.sandbox_enabled is True


def test_shared_runtime_builder_attaches_sandbox_without_auto_allow(tmp_path: Path, monkeypatch):
    class FakeSandbox:
        def available(self) -> bool:
            return True

        def wrap(self, command: str, config) -> str:
            return command

    monkeypatch.setattr("cbwcode.sandbox.create_sandbox", lambda: FakeSandbox())
    runtime = build_agent_runtime(
        RuntimeOptions(
            work_dir=tmp_path,
            provider=_provider(),
            client=ScriptedClient(),
            sandbox_config=SandboxAppConfig(enabled=True, auto_allow=False),
        )
    )
    assert runtime is not None
    assert runtime.registry.get("Bash").sandbox is not None
    assert runtime.permission_checker.sandbox_enabled is False


@pytest.mark.asyncio
async def test_prefetch_relevant_memories_returns_rendered_reminder(tmp_path: Path):
    class SelectorClient(LLMClient):
        async def stream(self, conversation, system="", tools=None):
            yield TextDelta('{"selected_memories": ["relevant.md"]}')
            yield StreamEnd("end_turn", input_tokens=1, output_tokens=1)

    manager = MemoryManager(str(tmp_path))
    user_dir = tmp_path / "empty-user-mem"
    user_dir.mkdir()
    project_dir = tmp_path / ".cbwcode" / "memory"
    project_dir.mkdir(parents=True)
    (project_dir / "relevant.md").write_text(
        "---\nname: relevant\ndescription: DB rule\ntype: project\n---\n"
        "Always use transactions for writes.\n",
        encoding="utf-8",
    )
    manager._user_mem_dir = str(user_dir)
    manager._mem_dir = str(project_dir)

    reminder = await prefetch_relevant_memories(
        manager,
        _provider(),
        "how should I write this?",
        client_factory=lambda _provider: SelectorClient(),
    )
    assert "Always use transactions for writes." in reminder


@pytest.mark.asyncio
async def test_prefetch_relevant_memories_is_best_effort_on_failure(tmp_path: Path):
    def failing_factory(_provider):
        raise RuntimeError("network down")

    manager = MemoryManager(str(tmp_path))
    user_dir = tmp_path / "empty-user-mem"
    user_dir.mkdir()
    project_dir = tmp_path / ".cbwcode" / "memory"
    project_dir.mkdir(parents=True)
    (project_dir / "m.md").write_text("memory body", encoding="utf-8")
    manager._user_mem_dir = str(user_dir)
    manager._mem_dir = str(project_dir)

    assert await prefetch_relevant_memories(
        manager, _provider(), "query", client_factory=failing_factory
    ) == ""


@pytest.mark.asyncio
async def test_desktop_runtime_includes_noninteractive_tui_capabilities(tmp_path: Path):
    bridge, runtime = await _desktop_bridge(tmp_path, ScriptedClient())
    assert bridge.command_registry.find("tasks") is not None
    assert bridge.command_registry.find("trace") is not None
    assert bridge.command_registry.find("worktree") is not None
    assert bridge.command_registry.find("rewind") is not None
    assert runtime.registry.get("InstallSkill") is not None
    assert runtime.registry.get("EnterWorktree") is not None
    assert runtime.registry.get("ExitWorktree") is not None
    assert runtime.file_history is not None
    assert runtime.worktree_manager is not None
    assert bridge.file_history is runtime.file_history


@pytest.mark.asyncio
async def test_desktop_rewind_restores_file_and_refreshes_history(tmp_path: Path):
    target = tmp_path / "sample.txt"
    target.write_text("before", encoding="utf-8")
    bridge, runtime = await _desktop_bridge(tmp_path, ScriptedClient())
    sent = _capture_broadcast(bridge)

    bridge.conversation.history.append(Message(role="user", content="hello"))
    runtime.file_history.track_edit(str(target))
    target.write_text("after", encoding="utf-8")
    runtime.file_history.make_snapshot(1, "first")

    await bridge._handle_slash_command("/rewind 1 1")
    await asyncio.sleep(0)

    assert target.read_text(encoding="utf-8") == "before"
    assert bridge._persist_from == len(bridge.conversation.history)
    assert any(m["type"] == "session_history" for m in sent)
    assert any(m["type"] == "command_done" for m in sent)


@pytest.mark.asyncio
async def test_desktop_clear_creates_new_session_and_rebinds_file_history(tmp_path: Path):
    bridge, runtime = await _desktop_bridge(tmp_path, ScriptedClient())
    sent = _capture_broadcast(bridge)
    old_session_id = bridge.session_id
    old_history = bridge.file_history
    runtime.file_history.make_snapshot(0, "x")

    await bridge._handle_slash_command("/clear")
    await asyncio.sleep(0)

    assert bridge.session_id != old_session_id
    assert bridge.agent.session_id == bridge.session_id
    assert runtime.session.session_id == bridge.session_id
    assert bridge.file_history is not old_history
    assert runtime.file_history is bridge.file_history
    assert bridge.conversation.history == []
    assert bridge._persist_from == 0
    assert any(m["type"] == "clear" for m in sent)
    assert any(m["type"] == "command_done" for m in sent)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("/tasks", "后台任务"),
        ("/trace", "追踪"),
        ("/worktree list", "worktree"),
        ("/skill list", "Skill"),
        ("/session list", "会话"),
        ("/sandbox", "沙箱"),
    ],
)
async def test_desktop_commands_have_required_context(
    tmp_path: Path, command: str, expected: str
):
    bridge, _runtime = await _desktop_bridge(tmp_path, ScriptedClient())
    sent = _capture_broadcast(bridge)

    await bridge._handle_slash_command(command)
    await asyncio.sleep(0)

    errors = [m for m in sent if m["type"] == "error"]
    assert not errors, errors
    system_messages = [
        m["data"].get("message", "") for m in sent if m["type"] == "system"
    ]
    assert any(expected in msg for msg in system_messages), system_messages


@pytest.mark.asyncio
async def test_desktop_skill_reload_uses_shared_context(tmp_path: Path):
    bridge, _runtime = await _desktop_bridge(tmp_path, ScriptedClient())
    sent = _capture_broadcast(bridge)

    await bridge._handle_slash_command("/skill reload")
    await asyncio.sleep(0)

    assert not [m for m in sent if m["type"] == "error"]
    assert any(
        m["type"] == "system" and "Skill" in m["data"].get("message", "")
        for m in sent
    )


def _init_git_repo(path: Path) -> Path:
    import subprocess

    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=str(path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=str(path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(path), capture_output=True, check=True)
    (path / "README.md").write_text("init\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(path), capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(path), capture_output=True, check=True)
    return path


@pytest.mark.asyncio
async def test_shared_runtime_restores_persisted_worktree_session(tmp_path: Path):
    from cbwcode.worktree.manager import WorktreeManager

    repo = _init_git_repo(tmp_path / "repo")
    manager = WorktreeManager(str(repo))
    await manager.create("demo")
    session = await manager.enter("demo")

    runtime = build_agent_runtime(
        RuntimeOptions(
            work_dir=repo,
            provider=_provider(),
            client=ScriptedClient(),
        )
    )
    assert runtime is not None
    assert runtime.worktree_restored is True
    assert Path(runtime.agent.work_dir) == Path(session.worktree_path)
    assert runtime.worktree_manager.get_current_session() is not None
    assert runtime.worktree_manager.get_current_session().worktree_name == "demo"


@pytest.mark.asyncio
async def test_desktop_worktree_command_enter_status_and_exit(tmp_path: Path):
    from cbwcode.gui.bridge import DesktopBridge

    repo = _init_git_repo(tmp_path / "repo")
    bridge = DesktopBridge(
        providers=[_provider()],
        permission_mode=PermissionMode.DEFAULT,
        work_dir=repo,
        config=_config(),
    )
    with patch("cbwcode.remote.create_client", return_value=ScriptedClient()):
        runtime = bridge._build_runtime(repo)
    assert runtime is not None
    bridge._activate_runtime(runtime)
    sent = _capture_broadcast(bridge)

    await bridge._handle_slash_command("/worktree create demo")
    await asyncio.sleep(0)
    assert bridge.worktree_manager.get_current_session() is not None
    assert bridge.worktree_manager.get_current_session().worktree_name == "demo"
    assert Path(bridge.agent.work_dir) != repo
    assert Path(bridge.agent.work_dir).is_dir()

    await bridge._handle_slash_command("/worktree status")
    await asyncio.sleep(0)
    messages = [m["data"].get("message", "") for m in sent if m["type"] == "system"]
    assert any("demo" in message for message in messages)

    await bridge._handle_slash_command("/worktree exit")
    await asyncio.sleep(0)
    assert bridge.worktree_manager.get_current_session() is None
    assert Path(bridge.agent.work_dir) == repo

    bridge._start_worktree_cleanup()
    assert getattr(bridge, "_stale_cleanup_task", None) is not None
    bridge._stale_cleanup_task.cancel()
    try:
        await bridge._stale_cleanup_task
    except asyncio.CancelledError:
        pass


@pytest.mark.asyncio
async def test_relative_file_and_bash_tools_use_runtime_work_dir(tmp_path: Path):
    from cbwcode.tools.bash import Params as BashParams
    from cbwcode.tools.read_file import Params as ReadParams
    from cbwcode.tools.write_file import Params as WriteParams

    runtime = build_agent_runtime(
        RuntimeOptions(
            work_dir=tmp_path,
            provider=_provider(),
            client=ScriptedClient(),
        )
    )
    assert runtime is not None

    write_tool = runtime.registry.get("WriteFile")
    write_result = await write_tool.execute(
        WriteParams(file_path="nested/hello.txt", content="hello")
    )
    assert not write_result.is_error
    assert (tmp_path / "nested" / "hello.txt").read_text(encoding="utf-8") == "hello"

    read_tool = runtime.registry.get("ReadFile")
    read_result = await read_tool.execute(ReadParams(file_path="nested/hello.txt"))
    assert not read_result.is_error
    assert "hello" in read_result.output

    bash = runtime.registry.get("Bash")
    bash_result = await bash.execute(BashParams(command="pwd"))
    assert not bash_result.is_error
    assert str(tmp_path.resolve()) in bash_result.output


@pytest.mark.asyncio
async def test_worktree_tools_switch_agent_and_tool_working_directory(tmp_path: Path):
    from cbwcode.tools.enter_worktree import EnterWorktreeParams
    from cbwcode.tools.exit_worktree import ExitWorktreeParams

    repo = _init_git_repo(tmp_path / "repo")
    runtime = build_agent_runtime(
        RuntimeOptions(
            work_dir=repo,
            provider=_provider(),
            client=ScriptedClient(),
        )
    )
    assert runtime is not None

    enter = runtime.registry.get("EnterWorktree")
    result = await enter.execute(EnterWorktreeParams(name="tool-demo"))
    assert not result.is_error
    wt_path = Path(runtime.agent.work_dir)
    assert wt_path != repo
    assert runtime.registry.get("Bash").work_dir == str(wt_path)
    assert runtime.registry.get("WriteFile").work_dir == str(wt_path)

    exit_tool = runtime.registry.get("ExitWorktree")
    exit_result = await exit_tool.execute(ExitWorktreeParams(action="keep"))
    assert not exit_result.is_error
    assert Path(runtime.agent.work_dir) == repo
    assert runtime.registry.get("Bash").work_dir == str(repo)
    assert runtime.registry.get("WriteFile").work_dir == str(repo)


@pytest.mark.asyncio
async def test_tui_bootstraps_same_shared_runtime_capabilities(tmp_path: Path, monkeypatch):
    from cbwcode.app import CBWCodeApp

    monkeypatch.chdir(tmp_path)
    with patch("cbwcode.app.create_client", return_value=ScriptedClient()):
        app = CBWCodeApp(providers=[_provider()])
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.agent is not None
            assert app.registry.get("InstallSkill") is not None
            assert app.registry.get("EnterWorktree") is not None
            assert app.command_registry.find("tasks") is not None
            assert app.command_registry.find("trace") is not None
            assert app.command_registry.find("worktree") is not None
            assert app.file_history is not None
            assert app.agent.permission_checker is not None
            for attr in ("_stale_cleanup_task", "_notification_check_task", "_mcp_init_task"):
                task = getattr(app, attr, None)
                if task is not None:
                    task.cancel()
            app.exit()


def test_shared_runtime_loads_skill_commands_and_install_callback_registers_new_skill(tmp_path: Path):
    skill_dir = tmp_path / ".cbwcode" / "skills"
    skill_dir.mkdir(parents=True)
    (skill_dir / "first.md").write_text(
        "---\nname: first-skill\ndescription: First\nmode: inline\n---\nDo it.\n",
        encoding="utf-8",
    )
    runtime = build_agent_runtime(
        RuntimeOptions(
            work_dir=tmp_path,
            provider=_provider(),
            client=ScriptedClient(),
        )
    )
    assert runtime is not None
    assert runtime.command_registry.find("first-skill") is not None

    (skill_dir / "second.md").write_text(
        "---\nname: second-skill\ndescription: Second\nmode: inline\n---\nDo it too.\n",
        encoding="utf-8",
    )
    runtime.skill_loader.reload()
    runtime.install_skill_tool._on_installed("second-skill")
    assert runtime.command_registry.find("second-skill") is not None


@pytest.mark.asyncio
async def test_desktop_polls_completed_background_tasks_and_continues_run(tmp_path: Path):
    from cbwcode.agents.task_manager import BackgroundTask

    bridge, runtime = await _desktop_bridge(tmp_path, ScriptedClient([]))
    # 隔离记忆提取与召回，聚焦后台任务通知链路。
    bridge.memory_manager = None
    runtime.agent.memory_manager = None
    sent = _capture_broadcast(bridge)

    completed = BackgroundTask(
        id="t1",
        name="background-worker",
        agent=runtime.agent,
        task="do work",
        status="completed",
        result="finished",
        end_time=1.0,
    )
    bridge.task_manager._tasks["t1"] = completed
    bridge.task_manager._notify_queue.put_nowait("t1")

    handled = await bridge._handle_background_notifications_once()
    assert handled is True
    assert not bridge._streaming
    assert any(
        m["type"] == "system" and "后台任务完成" in m["data"].get("message", "")
        for m in sent
    )
    assert any(
        "<task-notification>" in (message.content or "")
        for message in bridge.conversation.history
    )
