"""Agent 运行时共享装配。

TUI、桌面 GUI 和 Remote 前端共用同一份运行时构建逻辑，避免工具注册、
命令注册、文件历史、Worktree、Skill、沙箱与记忆召回等能力在各前端之间漂移。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from cbwcode.agent import Agent
from cbwcode.agents.loader import AgentLoader
from cbwcode.agents.task_manager import TaskManager
from cbwcode.agents.tool_filter import apply_coordinator_filter
from cbwcode.agents.trace import TraceManager
from cbwcode.client import LLMClient, create_client
from cbwcode.commands import CommandRegistry
from cbwcode.commands.handlers import register_all_commands
from cbwcode.commands.handlers.skill_register import register_skill_commands
from cbwcode.commands.handlers.tasks import create_tasks_command
from cbwcode.commands.handlers.trace import create_trace_command
from cbwcode.commands.handlers.worktree import create_worktree_command
from cbwcode.config import AppConfig, ProviderConfig, SandboxAppConfig, WorktreeConfig
from cbwcode.conversation import ConversationManager, Message
from cbwcode.filehistory import FileHistory
from cbwcode.hooks import HookEngine
from cbwcode.memory import (
    MemoryManager,
    Session,
    SessionManager,
    find_relevant_memories,
    load_instructions,
    render_reminder,
)
from cbwcode.permissions import (
    DangerousCommandDetector,
    PathSandbox,
    PermissionChecker,
    PermissionMode,
    RuleEngine,
)
from cbwcode.skills.executor import SkillExecutor
from cbwcode.skills.loader import SkillLoader
from cbwcode.teams.manager import TeamManager
from cbwcode.tools import ToolRegistry, create_default_registry
from cbwcode.tools.agent_tool import AgentTool
from cbwcode.tools.ask_user import AskUserTool
from cbwcode.tools.enter_worktree import EnterWorktreeTool
from cbwcode.tools.exit_plan_mode import ExitPlanModeTool
from cbwcode.tools.exit_worktree import ExitWorktreeTool
from cbwcode.tools.impl.tool_search import ToolSearchTool
from cbwcode.tools.install_skill import InstallSkillTool
from cbwcode.tools.load_skill import LoadSkill
from cbwcode.tools.synthetic_output import SyntheticOutputTool
from cbwcode.tools.task_stop import TaskStopTool
from cbwcode.tools.team_create import TeamCreateTool
from cbwcode.tools.team_delete import TeamDeleteTool
from cbwcode.worktree.manager import WorktreeManager

log = logging.getLogger(__name__)


@dataclass
class RuntimeOptions:
    """构建一套 Agent 运行时所需的配置。"""

    work_dir: str | Path
    provider: ProviderConfig
    permission_mode: PermissionMode = PermissionMode.DEFAULT
    enable_fork: bool = True
    enable_verification_agent: bool = False
    enable_coordinator_mode: bool = False
    worktree_config: WorktreeConfig | None = None
    sandbox_config: SandboxAppConfig | None = None
    teammate_mode: str = ""
    team_interactive: bool = True
    supports_rich_interactions: bool = True
    session_id: str | None = None
    deferred_session: bool = False
    hook_engine: HookEngine | None = None
    client: LLMClient | None = None
    client_factory: Callable[[ProviderConfig], LLMClient] | None = None
    bind_team_notifications: bool = False


@dataclass
class AgentRuntime:
    """一套完整可运行的 Agent 运行时及其附属组件。"""

    work_dir: Path
    provider: ProviderConfig
    client: LLMClient
    agent: Agent
    registry: ToolRegistry
    permission_checker: PermissionChecker
    conversation: ConversationManager
    session_manager: SessionManager
    session: Session
    memory_manager: MemoryManager
    instructions_content: str
    file_history: FileHistory
    skill_loader: SkillLoader
    skill_executor: SkillExecutor
    load_skill_tool: LoadSkill
    install_skill_tool: InstallSkillTool
    worktree_manager: WorktreeManager
    worktree_config: WorktreeConfig
    worktree_restored: bool
    agent_loader: AgentLoader
    task_manager: TaskManager
    trace_manager: TraceManager
    team_manager: TeamManager
    command_registry: CommandRegistry
    exit_plan_tool: ExitPlanModeTool | None = None


def _build_skill_catalog(skill_loader: SkillLoader) -> str:
    catalog = skill_loader.get_catalog()
    if not catalog:
        return ""
    lines = ["You can use the following Skills:", ""]
    for name, desc in catalog:
        lines.append(f"- {name}: {desc}")
    lines.append("")
    lines.append("If the user's request matches a Skill, call LoadSkill to activate it.")
    return "\n".join(lines)


def sync_agent_skill_catalog(agent: Agent, skill_loader: SkillLoader) -> None:
    """把 Skill 目录同步进 Agent 的 system prompt 片段。"""
    agent.set_skill_catalog(_build_skill_catalog(skill_loader))


def refresh_skills_if_needed(
    agent: Agent | None,
    skill_loader: SkillLoader | None,
    command_registry: CommandRegistry | None,
    skill_executor: SkillExecutor | None,
) -> bool:
    """Skill 目录发生变化时重新加载并刷新命令与提示词目录。"""
    if agent is None or skill_loader is None:
        return False
    if not skill_loader.needs_reload():
        return False
    skill_loader.reload()
    if command_registry is not None:
        register_skill_commands(command_registry, skill_loader, skill_executor)
    sync_agent_skill_catalog(agent, skill_loader)
    return True


def bind_file_history(agent: Agent, work_dir: str | Path, session_id: str) -> FileHistory:
    """为 Agent 及所有支持快照的工具绑定新的 FileHistory。"""
    file_history = FileHistory(str(work_dir), session_id)
    agent.file_history = file_history
    for tool in agent.registry.list_tools():
        if hasattr(tool, "file_history"):
            tool.file_history = file_history
    # 未经过滤的注册表里可能有 Agent 已裁掉的工具，也同步绑定。
    original_registry = getattr(agent, "_full_registry", None)
    if original_registry is not None:
        for tool in original_registry.list_tools():
            if hasattr(tool, "file_history"):
                tool.file_history = file_history
    return file_history


async def prefetch_relevant_memories(
    memory_manager: MemoryManager | None,
    provider: ProviderConfig | None,
    query: str,
    *,
    client_factory: Callable[[ProviderConfig], LLMClient] | None = None,
    timeout: float = 8.0,
) -> str:
    """异步召回相关长期记忆；失败或超时返回空字符串，不阻塞主对话。"""
    if memory_manager is None or provider is None or not query.strip():
        return ""

    factory = client_factory or create_client

    async def selector(system_prompt: str, user_message: str) -> str:
        from cbwcode.tools.base import StreamEnd, TextDelta

        side_client = factory(provider)
        mini_conv = ConversationManager()
        mini_conv.history = [Message(role="user", content=user_message)]
        collected = ""
        async for event in side_client.stream(mini_conv, system=system_prompt):
            if isinstance(event, TextDelta):
                collected += event.text
            elif isinstance(event, StreamEnd):
                pass
        return collected

    try:
        results = await asyncio.wait_for(
            find_relevant_memories(
                query=query,
                user_mem_dir=memory_manager.user_mem_dir,
                project_mem_dir=memory_manager.project_mem_dir,
                recent_tools=None,
                already_surfaced=None,
                selector=selector,
            ),
            timeout=timeout,
        )
        return render_reminder(results)
    except (asyncio.TimeoutError, Exception):
        return ""


def _attach_os_sandbox(
    agent: Agent,
    work_dir: str,
    sandbox_config: SandboxAppConfig,
) -> None:
    """按配置为 Bash 挂载操作系统级沙箱。"""
    if not sandbox_config.enabled:
        return
    from cbwcode.sandbox import SandboxConfig, create_sandbox

    os_sandbox = create_sandbox()
    if os_sandbox is None or not os_sandbox.available():
        return
    bash_tool = agent.registry.get("Bash")
    if bash_tool is None:
        return
    bash_tool.sandbox = os_sandbox
    bash_tool.sandbox_config = SandboxConfig(
        allow_write=[work_dir, "/tmp"],
        deny_write=[
            f"{work_dir}/.cbwcode/config.yaml",
            f"{work_dir}/.cbwcode/permissions.local.yaml",
        ],
        network_enabled=sandbox_config.network_enabled,
    )


def build_agent_runtime(options: RuntimeOptions) -> AgentRuntime | None:
    """构建 TUI / 桌面端共享的完整 Agent 运行时。"""
    provider = options.provider
    work_path = Path(options.work_dir).expanduser().resolve()
    work_str = str(work_path)
    home = Path.home()
    sandbox_cfg = options.sandbox_config or SandboxAppConfig()
    wt_cfg = options.worktree_config or WorktreeConfig()

    sandbox_auto_allow = sandbox_cfg.enabled and sandbox_cfg.auto_allow
    checker = PermissionChecker(
        detector=DangerousCommandDetector(),
        sandbox=PathSandbox(work_str),
        rule_engine=RuleEngine(
            user_rules_path=home / ".cbwcode" / "permissions.yaml",
            project_rules_path=work_path / ".cbwcode" / "permissions.yaml",
            local_rules_path=work_path / ".cbwcode" / "permissions.local.yaml",
        ),
        mode=options.permission_mode,
        sandbox_enabled=sandbox_auto_allow,
    )

    instructions = load_instructions(work_str)
    memory_manager = MemoryManager(work_str)
    session_manager = SessionManager(work_str)
    conversation = ConversationManager()

    if options.session_id is not None:
        resumed = session_manager.resume(options.session_id)
        if resumed is None:
            return None
        session = resumed.session
        conversation.history = resumed.messages
    else:
        session = session_manager.create(deferred=options.deferred_session)

    factory = options.client_factory or create_client
    client = options.client or factory(provider)

    file_history = FileHistory(work_str, session.session_id)
    registry = create_default_registry(file_history=file_history)
    registry.register(ToolSearchTool(registry, protocol=provider.protocol))

    skill_loader = SkillLoader(work_str)
    skill_loader.load_all()
    load_skill_tool = LoadSkill()
    registry.register(load_skill_tool)
    install_skill_tool = InstallSkillTool()
    registry.register(install_skill_tool)

    exit_plan_tool: ExitPlanModeTool | None = None
    if options.supports_rich_interactions:
        registry.register(AskUserTool())
        exit_plan_tool = ExitPlanModeTool()
        registry.register(exit_plan_tool)

    worktree_manager = WorktreeManager(
        repo_root=work_str,
        symlink_directories=wt_cfg.symlink_directories,
    )
    restored_worktree = worktree_manager.restore_session()
    effective_work_dir = (
        restored_worktree.worktree_path if restored_worktree else work_str
    )

    agent = Agent(
        client=client,
        registry=registry,
        protocol=provider.protocol,
        work_dir=effective_work_dir,
        permission_checker=checker,
        context_window=provider.get_context_window(),
        instructions_content=instructions,
        memory_manager=memory_manager,
        hook_engine=options.hook_engine,
    )
    agent.session_id = session.session_id
    agent.file_history = file_history
    registry.register(EnterWorktreeTool(worktree_manager=worktree_manager, agent=agent))
    registry.register(ExitWorktreeTool(worktree_manager=worktree_manager, agent=agent))
    agent.set_work_dir(effective_work_dir)
    # 保留未经过滤的完整工具表；coordinator 模式会裁剪 agent.registry，
    # 但文件历史等跨会话状态仍需要绑定到所有工具实例。
    agent._full_registry = registry
    if exit_plan_tool is not None:
        exit_plan_tool._is_plan_mode = lambda: agent.plan_mode
        exit_plan_tool._plan_exists = lambda: agent._get_plan_path().exists()

    _attach_os_sandbox(agent, work_str, sandbox_cfg)

    skill_executor = SkillExecutor(
        agent=agent,
        client=client,
        protocol=provider.protocol,
    )
    load_skill_tool.set_loader(skill_loader)
    load_skill_tool.set_agent(agent)
    load_skill_tool.set_executor(skill_executor)
    install_skill_tool.set_loader(skill_loader)
    sync_agent_skill_catalog(agent, skill_loader)

    task_manager = TaskManager()
    trace_manager = TraceManager()
    agent_loader = AgentLoader(
        work_str,
        enable_verification=options.enable_verification_agent,
    )
    agent_loader.load_all()
    team_manager = TeamManager(
        worktree_manager=worktree_manager,
        trace_manager=trace_manager,
        teammate_mode=options.teammate_mode,
        is_interactive=options.team_interactive,
    )

    registry.register(AgentTool(
        agent_loader=agent_loader,
        task_manager=task_manager,
        trace_manager=trace_manager,
        parent_agent=agent,
        enable_fork=options.enable_fork,
        provider_config=provider,
        worktree_manager=worktree_manager,
        team_manager=team_manager,
    ))
    registry.register(TeamCreateTool(
        team_manager=team_manager,
        parent_agent=agent,
        teammate_mode=options.teammate_mode,
        is_interactive=options.team_interactive,
        enable_coordinator_mode=options.enable_coordinator_mode,
    ))
    registry.register(TeamDeleteTool(
        team_manager=team_manager,
        parent_agent=agent,
    ))
    registry.register(TaskStopTool(team_manager=team_manager))
    registry.register(SyntheticOutputTool())

    agent_catalog = agent_loader.list_agents()
    if agent_catalog:
        lines = [
            "## Available Sub-Agent Types",
            "",
            "Use the Agent tool with subagent_type parameter to delegate tasks:",
            "",
        ]
        for agent_type, when_to_use in agent_catalog:
            lines.append(f"- **{agent_type}**: {when_to_use}")
        if options.enable_fork:
            lines.append("")
            lines.append(
                "Leave subagent_type empty to fork the current conversation "
                "(inherits full dialog history)."
            )
        lines.append("")
        lines.append(
            "IMPORTANT: Sub-agents run in the background. "
            "After calling the Agent tool, you will get a task ID immediately. "
            "Do NOT wait, sleep, or poll for the result. "
            "Simply report the task ID to the user and end your turn. "
            "The system will automatically notify when the task completes."
        )
        agent.set_agent_catalog("\n".join(lines), catalog_list=agent_catalog)

    if options.enable_coordinator_mode:
        agent.enable_coordinator_mode = True
        agent.registry = apply_coordinator_filter(agent.registry)
    agent._team_manager = team_manager
    if options.bind_team_notifications:
        agent.notification_fn = team_manager.drain_lead_mailbox

    command_registry = CommandRegistry()
    register_all_commands(command_registry)
    command_registry.register_sync(create_tasks_command(task_manager))
    command_registry.register_sync(
        create_trace_command(trace_manager, agent.agent_id)
    )
    command_registry.register_sync(create_worktree_command(worktree_manager))
    register_skill_commands(command_registry, skill_loader, skill_executor)

    def _on_skill_installed(_name: str) -> None:
        register_skill_commands(command_registry, skill_loader, skill_executor)

    install_skill_tool.set_on_installed(_on_skill_installed)

    return AgentRuntime(
        work_dir=work_path,
        provider=provider,
        client=client,
        agent=agent,
        registry=registry,
        permission_checker=checker,
        conversation=conversation,
        session_manager=session_manager,
        session=session,
        memory_manager=memory_manager,
        instructions_content=instructions,
        file_history=file_history,
        skill_loader=skill_loader,
        skill_executor=skill_executor,
        load_skill_tool=load_skill_tool,
        install_skill_tool=install_skill_tool,
        worktree_manager=worktree_manager,
        worktree_config=wt_cfg,
        worktree_restored=restored_worktree is not None,
        agent_loader=agent_loader,
        task_manager=task_manager,
        trace_manager=trace_manager,
        team_manager=team_manager,
        command_registry=command_registry,
        exit_plan_tool=exit_plan_tool,
    )
