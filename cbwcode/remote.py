
"""
Remote Control 服务器：通过 WebSocket 桥接 Agent 事件和 Web UI。

使用 websockets 库提供 HTTP（静态 HTML）+ WebSocket 服务，
让用户在浏览器中与 CBWCode Agent 交互。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import websockets
from websockets.asyncio.server import Server as WSServer, ServerConnection
from websockets.http11 import Request, Response

from cbwcode.agent import (
    Agent,
    AskUserRequest,
    CompactNotification,
    ErrorEvent,
    HookEvent,
    LoopComplete,
    PermissionModeChanged,
    PermissionRequest,
    PermissionResponse,
    PlanApprovalRequest,
    RetryEvent,
    StreamText,
    ThinkingText,
    ToolResultEvent,
    ToolUseEvent,
    TurnComplete,
    UsageEvent,
)
from cbwcode.client import create_client, resolve_context_window
from cbwcode.commands import CommandContext, CommandRegistry, CommandType
from cbwcode.commands.handlers import register_all_commands
from cbwcode.commands.parser import parse_command
from cbwcode.config import MCPServerConfig, ProviderConfig
from cbwcode.conversation import ConversationManager
from cbwcode.hooks import HookEngine
from cbwcode.interactions import (
    PlanApprovalChoice,
    PlanApprovalDecision,
    parse_plan_approval_decision,
)
from cbwcode.mcp import MCPManager
from cbwcode.memory import MemoryManager, load_instructions
from cbwcode.memory.session import Session, SessionManager
from cbwcode.permissions import (
    DangerousCommandDetector,
    PathSandbox,
    PermissionChecker,
    PermissionMode,
    RuleEngine,
)
from cbwcode.skills.loader import SkillLoader
from cbwcode.tools import ToolRegistry, create_default_registry
from cbwcode.tools.impl.tool_search import ToolSearchTool
from cbwcode.tools.load_skill import LoadSkill
from cbwcode.web_content import INDEX_HTML

log = logging.getLogger(__name__)


@dataclass
class SessionRuntime:
    """一个会话独占的运行时状态（工作目录、Agent、对话历史等）。"""

    work_dir: Path
    agent: Agent
    conversation: ConversationManager
    registry: ToolRegistry
    session_manager: SessionManager
    session: Session
    memory_manager: MemoryManager
    skill_loader: SkillLoader
    mcp_manager: MCPManager | None = None
    mcp_instructions: str = ""
    task_manager: Any = None
    team_manager: Any = None
    cancel_event: asyncio.Event | None = None
    pending_perms: dict[str, asyncio.Future[PermissionResponse]] = field(default_factory=dict)
    pending_perm_payloads: dict[str, dict[str, Any]] = field(default_factory=dict)
    pending_asks: dict[str, asyncio.Future[dict[str, str] | None]] = field(default_factory=dict)
    pending_ask_payloads: dict[str, dict[str, Any]] = field(default_factory=dict)
    ask_ids_by_tool: dict[str, str] = field(default_factory=dict)
    pending_plans: dict[str, asyncio.Future[PlanApprovalDecision | None]] = field(default_factory=dict)
    pending_plan_payloads: dict[str, dict[str, Any]] = field(default_factory=dict)


class ProjectStore:
    """持久化最近使用过的工作目录列表。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (Path.home() / ".cbwcode" / "projects.json")

    def load(self) -> list[Path]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        if not isinstance(data, list):
            return []
        result: list[Path] = []
        for item in data:
            try:
                path = Path(str(item)).expanduser().resolve()
            except OSError:
                continue
            if path.is_dir() and path not in result:
                result.append(path)
        return result

    def save(self, paths: list[Path]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps([str(p) for p in paths], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            log.warning("Failed to save recent projects", exc_info=True)


class RemoteServer:
    """Remote Control 核心：桥接 Agent 事件和 WebSocket 客户端。"""

    # 旧版浏览器前端（web_content.py）只实现权限确认；桌面端继承时打开
    # 该开关，注册 AskUserQuestion / ExitPlanMode 并启用完整人机协同协议。
    supports_rich_interactions: bool = False

    def __init__(
        self,
        providers: list[ProviderConfig],
        mcp_servers: list[MCPServerConfig] | None = None,
        hook_engine: HookEngine | None = None,
        addr: str = "0.0.0.0",
        port: int = 18888,
        config: object | None = None,
        work_dir: str | Path | None = None,
    ) -> None:
        self._config = config
        self.providers = providers
        self._mcp_server_configs = mcp_servers or []
        self.hook_engine = hook_engine
        self.addr = addr
        self.port = port
        self.work_dir = Path(work_dir or os.getcwd()).expanduser().resolve()

        # WebSocket 连接池（支持多客户端广播）
        self._connections: set[ServerConnection] = set()

        # Agent 相关状态
        self.agent: Agent | None = None
        self.conversation: ConversationManager | None = None
        self.registry: ToolRegistry | None = None
        self.session_id: str = ""
        self._streaming = False
        self._cancel_event: asyncio.Event | None = None

        self._permission_mode = PermissionMode.DEFAULT

        # 人机交互 pending 队列：前端回复时按 id resolve 对应 Future。
        self._pending_perms: dict[str, asyncio.Future[PermissionResponse]] = {}
        self._pending_perm_payloads: dict[str, dict[str, Any]] = {}
        self._pending_asks: dict[str, asyncio.Future[dict[str, str] | None]] = {}
        self._pending_ask_payloads: dict[str, dict[str, Any]] = {}
        self._ask_ids_by_tool: dict[str, str] = {}
        self._pending_plans: dict[str, asyncio.Future[PlanApprovalDecision | None]] = {}
        self._pending_plan_payloads: dict[str, dict[str, Any]] = {}

        # 命令注册表
        self.command_registry = CommandRegistry()
        register_all_commands(self.command_registry)

        # MCP 相关
        self.mcp_manager: MCPManager | None = None
        self._mcp_instructions: str = ""

        # Skill 加载器
        self.skill_loader: SkillLoader | None = None

        # Memory / Session
        self.memory_manager: MemoryManager | None = None
        self.session_manager: SessionManager | None = None
        self.session: Session | None = None

        # 后台任务 / 团队
        self.task_manager: Any = None
        self.team_manager: Any = None

        # 多会话 / 多工作区运行时缓存
        self._runtime: SessionRuntime | None = None
        self._runtimes: dict[str, SessionRuntime] = {}
        self._project_store = ProjectStore()
        self._recent_projects: list[Path] = self._project_store.load()

    # ------------------------------------------------------------------
    # 启动入口
    # ------------------------------------------------------------------

    async def run(self) -> None:
        """启动 HTTP + WebSocket 服务器。"""
        # 初始化 Agent
        self._init_agent()

        # 初始化 MCP（如果有配置）
        await self._init_mcp()
        self._remember_project(self.work_dir)
        self._store_active_runtime()

        print(f"\n  Remote UI: http://localhost:{self.port}\n")

        # websockets 的 serve 支持 process_request 回调来处理普通 HTTP
        async with websockets.serve(
            self._ws_handler,
            self.addr,
            self.port,
            process_request=self._process_http_request,
            max_size=4 * 1024 * 1024,  # 4MB 消息上限
        ):
            # 服务器启动后永久阻塞
            await asyncio.Future()

    # ------------------------------------------------------------------
    # HTTP 请求处理（为 / 路径提供前端 HTML）
    # ------------------------------------------------------------------

    def _process_http_request(
        self, connection: ServerConnection, request: Request
    ) -> Response | None:
        """拦截 HTTP 请求，对 / 路径返回 HTML 页面。
        返回 None 表示继续走 WebSocket 升级流程。
        """
        if request.path == "/":
            return Response(
                200,
                "OK",
                websockets.Headers({"Content-Type": "text/html; charset=utf-8"}),
                INDEX_HTML.encode("utf-8"),
            )
        if request.path != "/ws":
            return Response(404, "Not Found", websockets.Headers(), b"404 Not Found")
        # /ws 路径 → 继续 WebSocket 升级
        return None

    # ------------------------------------------------------------------
    # WebSocket 连接处理
    # ------------------------------------------------------------------

    async def _ws_handler(self, websocket: ServerConnection) -> None:
        """处理单个 WebSocket 连接的全生命周期。"""
        self._connections.add(websocket)
        try:
            # 连接建立时只给这个客户端推送初始状态（会话信息、命令列表等）
            for message in self._welcome_messages():
                await websocket.send(json.dumps(message, ensure_ascii=False))

            # 消息循环
            async for raw in websocket:
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue

                msg_type = msg.get("type", "")
                data = msg.get("data", {})

                # 子类（桌面 GUI）的扩展消息先过一遍，处理掉就不再走下面的分支
                if await self._handle_extension_message(msg_type, data, websocket):
                    continue

                if msg_type == "user_message":
                    content = data.get("content", "").strip()
                    if content:
                        # 在后台任务中处理，不阻塞 WebSocket 读循环
                        asyncio.create_task(self._handle_user_message(content))

                elif msg_type == "permission_response":
                    self._handle_permission_response(data)

                elif msg_type == "ask_user_response":
                    self._handle_ask_user_response(data)

                elif msg_type == "plan_approval_response":
                    self._handle_plan_approval_response(data)

                elif msg_type == "cancel":
                    self._resolve_pending_interactions_on_cancel()
                    if self._cancel_event is not None:
                        self._cancel_event.set()

                elif msg_type == "ping":
                    # 应用层保活
                    await self._broadcast({"type": "pong", "data": None})

        except websockets.ConnectionClosed:
            pass
        finally:
            self._connections.discard(websocket)

    # ------------------------------------------------------------------
    # Agent 初始化（复刻 TUI 的 _select_provider 流程）
    # ------------------------------------------------------------------

    def _known_projects(self) -> list[Path]:
        """当前工作区 + 最近使用过的项目 + 已缓存运行时所在目录。"""
        seen: list[Path] = []
        candidates = [self.work_dir, *self._recent_projects]
        candidates += [rt.work_dir for rt in self._runtimes.values()]
        for path in candidates:
            try:
                resolved = Path(path).expanduser().resolve()
            except OSError:
                continue
            if resolved.is_dir() and resolved not in seen:
                seen.append(resolved)
        return seen

    def _remember_project(self, work_dir: str | Path) -> None:
        path = Path(work_dir).expanduser().resolve()
        self._recent_projects = [path] + [p for p in self._recent_projects if p != path]
        self._recent_projects = self._recent_projects[:20]
        self._project_store.save(self._recent_projects)

    def _build_runtime(
        self, work_dir: str | Path, session_id: str | None = None
    ) -> SessionRuntime | None:
        """构建一套绑定到指定目录的运行时；session_id 非空时从磁盘恢复会话。"""
        provider = self.providers[0]
        work_path = Path(work_dir).expanduser().resolve()
        work_str = str(work_path)
        home = Path.home()

        checker = PermissionChecker(
            detector=DangerousCommandDetector(),
            sandbox=PathSandbox(work_str),
            rule_engine=RuleEngine(
                user_rules_path=home / ".cbwcode" / "permissions.yaml",
                project_rules_path=work_path / ".cbwcode" / "permissions.yaml",
                local_rules_path=work_path / ".cbwcode" / "permissions.local.yaml",
            ),
            mode=PermissionMode.DEFAULT,
        )

        instructions = load_instructions(work_str)
        memory_manager = MemoryManager(work_str)
        session_manager = SessionManager(work_str)
        conversation = ConversationManager()
        if session_id is not None:
            resumed = session_manager.resume(session_id)
            if resumed is None:
                return None
            session = resumed.session
            conversation.history = resumed.messages
        else:
            session = session_manager.create(deferred=True)

        client = create_client(provider)

        registry = create_default_registry()
        registry.register(ToolSearchTool(registry, protocol=provider.protocol))

        skill_loader = SkillLoader(work_str)
        skill_loader.load_all()
        load_skill_tool = LoadSkill()
        registry.register(load_skill_tool)

        agent = Agent(
            client=client,
            registry=registry,
            protocol=provider.protocol,
            work_dir=work_str,
            permission_checker=checker,
            context_window=provider.get_context_window(),
            instructions_content=instructions,
            memory_manager=memory_manager,
            hook_engine=self.hook_engine,
        )
        agent.session_id = session.session_id

        # 人机协同工具：桌面端与 TUI 保持一致，具备提问与计划审批能力。
        # 旧版浏览器 Remote 前端尚未实现这两个协议，因此按能力开关注册，
        # 避免模型发出无人应答的交互请求后卡到超时。
        if self.supports_rich_interactions:
            from cbwcode.tools.ask_user import AskUserTool
            from cbwcode.tools.exit_plan_mode import ExitPlanModeTool

            registry.register(AskUserTool())
            exit_plan_tool = ExitPlanModeTool()
            exit_plan_tool._is_plan_mode = lambda: agent.plan_mode
            exit_plan_tool._plan_exists = lambda: agent._get_plan_path().exists()
            registry.register(exit_plan_tool)

        # 团队工具在 remote 模式下同样可用，Lead 能在浏览器会话里组建团队把活派出去
        from cbwcode.agents.loader import AgentLoader
        from cbwcode.agents.task_manager import TaskManager
        from cbwcode.agents.trace import TraceManager
        from cbwcode.config import WorktreeConfig
        from cbwcode.teams.manager import TeamManager
        from cbwcode.tools.agent_tool import AgentTool
        from cbwcode.tools.synthetic_output import SyntheticOutputTool
        from cbwcode.tools.task_stop import TaskStopTool
        from cbwcode.tools.team_create import TeamCreateTool
        from cbwcode.tools.team_delete import TeamDeleteTool
        from cbwcode.worktree import WorktreeManager

        cfg = self._config
        enable_fork = getattr(cfg, "enable_fork", False)
        enable_verification = getattr(cfg, "enable_verification_agent", False)
        enable_coordinator = getattr(cfg, "enable_coordinator_mode", False)
        wt_cfg = getattr(cfg, "worktree", None) or WorktreeConfig()

        wt_manager = WorktreeManager(
            repo_root=work_str,
            symlink_directories=wt_cfg.symlink_directories,
        )
        trace_manager = TraceManager()
        task_manager = TaskManager()
        agent_loader = AgentLoader(work_str, enable_verification=enable_verification)
        agent_loader.load_all()
        team_manager = TeamManager(
            worktree_manager=wt_manager, trace_manager=trace_manager
        )

        registry.register(AgentTool(
            agent_loader=agent_loader,
            task_manager=task_manager,
            trace_manager=trace_manager,
            parent_agent=agent,
            enable_fork=enable_fork,
            provider_config=provider,
            worktree_manager=wt_manager,
            team_manager=team_manager,
        ))
        registry.register(TeamCreateTool(
            team_manager=team_manager,
            parent_agent=agent,
            teammate_mode="in-process",
            is_interactive=False,
            enable_coordinator_mode=enable_coordinator,
        ))
        registry.register(TeamDeleteTool(
            team_manager=team_manager, parent_agent=agent
        ))
        registry.register(TaskStopTool(team_manager=team_manager))
        registry.register(SyntheticOutputTool())

        agent.notification_fn = team_manager.drain_lead_mailbox

        load_skill_tool.set_loader(skill_loader)
        load_skill_tool.set_agent(agent)

        catalog = skill_loader.get_catalog()
        if catalog:
            lines = ["You can use the following Skills:", ""]
            for name, desc in catalog:
                lines.append(f"- {name}: {desc}")
            lines.append("")
            lines.append("If the user's request matches a Skill, call LoadSkill to activate it.")
            agent.set_skill_catalog("\n".join(lines))

        return SessionRuntime(
            work_dir=work_path,
            agent=agent,
            conversation=conversation,
            registry=registry,
            session_manager=session_manager,
            session=session,
            memory_manager=memory_manager,
            skill_loader=skill_loader,
            task_manager=task_manager,
            team_manager=team_manager,
        )

    def _snapshot_runtime(self) -> SessionRuntime:
        assert self.agent is not None
        assert self.conversation is not None
        assert self.registry is not None
        assert self.session_manager is not None
        assert self.session is not None
        assert self.memory_manager is not None
        assert self.skill_loader is not None
        return SessionRuntime(
            work_dir=Path(self.work_dir),
            agent=self.agent,
            conversation=self.conversation,
            registry=self.registry,
            session_manager=self.session_manager,
            session=self.session,
            memory_manager=self.memory_manager,
            skill_loader=self.skill_loader,
            mcp_manager=self.mcp_manager,
            mcp_instructions=self._mcp_instructions,
            task_manager=self.task_manager,
            team_manager=self.team_manager,
            cancel_event=self._cancel_event,
            pending_perms=self._pending_perms,
            pending_perm_payloads=self._pending_perm_payloads,
            pending_asks=self._pending_asks,
            pending_ask_payloads=self._pending_ask_payloads,
            ask_ids_by_tool=self._ask_ids_by_tool,
            pending_plans=self._pending_plans,
            pending_plan_payloads=self._pending_plan_payloads,
        )

    def _activate_runtime(self, runtime: SessionRuntime) -> None:
        self._runtime = runtime
        self.work_dir = runtime.work_dir
        self.agent = runtime.agent
        self.conversation = runtime.conversation
        self.registry = runtime.registry
        self.session_manager = runtime.session_manager
        self.session = runtime.session
        self.session_id = runtime.session.session_id
        self.memory_manager = runtime.memory_manager
        self.skill_loader = runtime.skill_loader
        self.mcp_manager = runtime.mcp_manager
        self._mcp_instructions = runtime.mcp_instructions
        self.task_manager = runtime.task_manager
        self.team_manager = runtime.team_manager
        self._cancel_event = runtime.cancel_event
        self._pending_perms = runtime.pending_perms
        self._pending_perm_payloads = runtime.pending_perm_payloads
        self._pending_asks = runtime.pending_asks
        self._pending_ask_payloads = runtime.pending_ask_payloads
        self._ask_ids_by_tool = runtime.ask_ids_by_tool
        self._pending_plans = runtime.pending_plans
        self._pending_plan_payloads = runtime.pending_plan_payloads

    def _store_active_runtime(self) -> None:
        if self.agent is None or self.session is None or not self.session_id:
            return
        runtime = self._snapshot_runtime()
        self._runtime = runtime
        self._runtimes[self.session_id] = runtime

    def _init_agent(
        self, work_dir: str | Path | None = None, session_id: str | None = None
    ) -> SessionRuntime:
        """初始化 Agent 并激活为当前运行时。"""
        if work_dir is not None:
            self.work_dir = Path(work_dir).expanduser().resolve()
        runtime = self._build_runtime(self.work_dir, session_id=session_id)
        if runtime is None:
            raise RuntimeError(f"Unable to resume session: {session_id}")
        self._activate_runtime(runtime)
        self._runtimes[runtime.session.session_id] = runtime
        log.info(
            "Agent initialized: session=%s, model=%s, cwd=%s",
            self.session_id,
            self.providers[0].model,
            self.work_dir,
        )
        return runtime

    # ------------------------------------------------------------------
    # MCP 初始化
    # ------------------------------------------------------------------

    async def _init_mcp_for(
        self, registry: ToolRegistry | None
    ) -> tuple[MCPManager | None, str]:
        """为指定工具注册表连接 MCP 服务器，返回 (manager, instructions)。"""
        if not self._mcp_server_configs or registry is None:
            return None, ""

        manager = MCPManager()
        manager.load_configs(self._mcp_server_configs)
        connect_result = await manager.register_all_tools(registry)

        for err in connect_result.errors:
            log.warning("MCP error: %s", err)

        instructions = ""
        if connect_result.servers:
            parts = []
            for srv_info in connect_result.servers:
                section = f"## {srv_info.name}\n"
                if srv_info.instructions:
                    section += srv_info.instructions
                else:
                    tool_names = [
                        t.name for t in registry.list_tools()
                        if t.name.startswith(f"mcp__{srv_info.name}__")
                    ]
                    if tool_names:
                        section += "Available tools: " + ", ".join(tool_names)
                parts.append(section)
            instructions = (
                "# MCP Server Instructions\n\n"
                "The following MCP servers have provided instructions "
                "for how to use their tools and resources:\n\n"
                + "\n\n".join(parts)
            )
        return manager, instructions

    async def _init_mcp(self) -> None:
        """连接所有配置的 MCP 服务器，注册工具到当前运行时。"""
        manager, instructions = await self._init_mcp_for(self.registry)
        self.mcp_manager = manager
        self._mcp_instructions = instructions
        if self._runtime is not None:
            self._runtime.mcp_manager = manager
            self._runtime.mcp_instructions = instructions

    # ------------------------------------------------------------------
    # 用户消息处理
    # ------------------------------------------------------------------

    async def _handle_user_message(self, content: str) -> None:
        """处理来自 Web UI 的用户消息或斜杠命令。"""
        if self._streaming:
            return

        # 斜杠命令
        if content.startswith("/"):
            await self._handle_slash_command(content)
            return

        # 普通消息 → 发给 Agent
        self._streaming = True
        assert self.conversation is not None
        assert self.agent is not None

        self.conversation.add_user_message(content)
        self._record_user_message(content)

        # 首次注入 MCP 指令
        if self._mcp_instructions:
            self.conversation.add_system_reminder(self._mcp_instructions)
            self._mcp_instructions = ""

        # 创建取消事件
        self._cancel_event = asyncio.Event()
        start_time = time.monotonic()
        stream_buf = ""

        try:
            async for event in self.agent.run(self.conversation):
                # 检查取消信号
                if self._cancel_event.is_set():
                    break

                if isinstance(event, StreamText):
                    stream_buf += event.text
                    await self._broadcast({
                        "type": "stream_text",
                        "data": {"text": event.text},
                    })

                elif isinstance(event, ThinkingText):
                    await self._broadcast({
                        "type": "thinking_text",
                        "data": {"text": event.text},
                    })

                elif isinstance(event, ToolUseEvent):
                    await self._broadcast({
                        "type": "tool_use",
                        "data": {
                            "toolId": event.tool_id,
                            "toolName": event.tool_name,
                            "args": event.arguments,
                        },
                    })

                elif isinstance(event, ToolResultEvent):
                    # 如果之前有累积的流式文本，先结束它
                    if stream_buf:
                        await self._broadcast({
                            "type": "stream_end",
                            "data": {"text": stream_buf},
                        })
                        stream_buf = ""
                    await self._broadcast({
                        "type": "tool_result",
                        "data": {
                            "toolId": event.tool_id,
                            "toolName": event.tool_name,
                            "output": event.output,
                            "isError": event.is_error,
                            "elapsed": event.elapsed,
                        },
                    })
                    if event.tool_name == "AskUserQuestion":
                        ask_id = self._ask_ids_by_tool.pop(event.tool_id, None)
                        if ask_id:
                            future = self._pending_asks.pop(ask_id, None)
                            self._pending_ask_payloads.pop(ask_id, None)
                            if future is not None and not future.done():
                                future.set_result(None)
                            await self._broadcast({
                                "type": "ask_user_closed",
                                "data": {"id": ask_id},
                            })

                elif isinstance(event, PermissionRequest):
                    # 生成唯一 ID，等待 Web 端回复
                    perm_id = f"perm_{time.time_ns()}"
                    self._pending_perms[perm_id] = event.future
                    perm_payload = {
                        "id": perm_id,
                        "toolName": event.tool_name,
                        "description": event.description,
                    }
                    self._pending_perm_payloads[perm_id] = {
                        "type": "permission_request",
                        "data": perm_payload,
                    }
                    await self._broadcast({
                        "type": "permission_request",
                        "data": perm_payload,
                    })

                elif isinstance(event, AskUserRequest):
                    ask_id = f"ask_{time.time_ns()}"
                    self._pending_asks[ask_id] = event.future
                    self._ask_ids_by_tool[event.tool_id] = ask_id
                    ask_payload = {
                        "id": ask_id,
                        "toolId": event.tool_id,
                        "questions": event.questions,
                    }
                    self._pending_ask_payloads[ask_id] = {
                        "type": "ask_user_request",
                        "data": ask_payload,
                    }
                    await self._broadcast({
                        "type": "ask_user_request",
                        "data": ask_payload,
                    })

                elif isinstance(event, PlanApprovalRequest):
                    plan_id = f"plan_{time.time_ns()}"
                    self._pending_plans[plan_id] = event.future
                    plan_payload = {
                        "id": plan_id,
                        "planPath": event.plan_path,
                        "plan": event.plan,
                    }
                    self._pending_plan_payloads[plan_id] = {
                        "type": "plan_approval_request",
                        "data": plan_payload,
                    }
                    await self._broadcast({
                        "type": "plan_approval_request",
                        "data": plan_payload,
                    })

                elif isinstance(event, PermissionModeChanged):
                    self._permission_mode = event.mode
                    await self._broadcast({
                        "type": "permission_mode",
                        "data": {"mode": event.mode.value},
                    })

                elif isinstance(event, TurnComplete):
                    if stream_buf:
                        await self._broadcast({
                            "type": "stream_end",
                            "data": {"text": stream_buf},
                        })
                        stream_buf = ""
                    await self._broadcast({
                        "type": "turn_complete",
                        "data": {"turn": event.turn},
                    })

                elif isinstance(event, LoopComplete):
                    if stream_buf:
                        await self._broadcast({
                            "type": "stream_end",
                            "data": {"text": stream_buf},
                        })
                        stream_buf = ""
                    elapsed = time.monotonic() - start_time
                    await self._broadcast({
                        "type": "loop_complete",
                        "data": {
                            "totalTurns": event.total_turns,
                            "elapsed": elapsed,
                        },
                    })

                elif isinstance(event, UsageEvent):
                    await self._broadcast({
                        "type": "usage",
                        "data": {
                            "inputTokens": event.input_tokens,
                            "outputTokens": event.output_tokens,
                        },
                    })

                elif isinstance(event, ErrorEvent):
                    await self._broadcast({
                        "type": "error",
                        "data": {"message": event.message},
                    })

                elif isinstance(event, CompactNotification):
                    await self._broadcast({
                        "type": "compact",
                        "data": {"message": event.message},
                    })

                elif isinstance(event, RetryEvent):
                    await self._broadcast({
                        "type": "retry",
                        "data": {
                            "reason": event.reason,
                            "waitMs": int(event.wait * 1000),
                        },
                    })

                elif isinstance(event, HookEvent):
                    status = "ok" if event.success else "error"
                    await self._broadcast({
                        "type": "system",
                        "data": {
                            "message": f"Hook [{event.hook_id}] {status}: {event.output}"
                        },
                    })

        except asyncio.CancelledError:
            await self._broadcast({
                "type": "error",
                "data": {"message": "Operation cancelled"},
            })
        except Exception as exc:
            log.exception("Agent run error")
            await self._broadcast({
                "type": "error",
                "data": {"message": str(exc)},
            })
        finally:
            self._streaming = False
            self._cancel_event = None
            self._expire_pending_interactions()
            self._after_loop()

    # ------------------------------------------------------------------
    # 斜杠命令处理
    # ------------------------------------------------------------------

    async def _handle_slash_command(self, input_text: str) -> None:
        """分发斜杠命令。"""
        name, args, is_command = parse_command(input_text)
        if not is_command or not name:
            return

        cmd = self.command_registry.find(name)
        if cmd is None:
            await self._broadcast({
                "type": "error",
                "data": {"message": f"Unknown command: /{name} — type /help to see available commands"},
            })
            await self._broadcast({"type": "command_done", "data": None})
            return

        # 需要参数但没给
        if not args and cmd.arg_prompt:
            await self._broadcast({
                "type": "system",
                "data": {"message": cmd.arg_prompt},
            })
            await self._broadcast({"type": "command_done", "data": None})
            return

        if cmd.type == CommandType.LOCAL:
            # 本地命令直接执行
            ctx = self._build_command_context(args)
            try:
                await cmd.handler(ctx)
            except Exception as exc:
                await self._broadcast({
                    "type": "error",
                    "data": {"message": f"Command error: {exc}"},
                })
            await self._broadcast({"type": "command_done", "data": None})

        elif cmd.type == CommandType.LOCAL_UI:
            # UI 命令需要特殊处理
            if name == "clear":
                self.conversation = ConversationManager()
                if self.agent is not None:
                    self.agent.clear_active_skills()
                await self._broadcast({"type": "clear", "data": None})

            elif name == "compact":
                await self._handle_compact()
                return

            elif name == "plan" and self.supports_rich_interactions:
                ctx = self._build_command_context(args)
                try:
                    await cmd.handler(ctx)
                except Exception as exc:
                    await self._broadcast({
                        "type": "error",
                        "data": {"message": f"Command error: {exc}"},
                    })
                if self.agent is not None:
                    self._permission_mode = self.agent.permission_mode
                    await self._broadcast({
                        "type": "permission_mode",
                        "data": {"mode": self.agent.permission_mode.value},
                    })

            else:
                await self._broadcast({
                    "type": "system",
                    "data": {"message": f"/{name} is not fully supported in remote mode."},
                })

            await self._broadcast({"type": "command_done", "data": None})

        elif cmd.type == CommandType.PROMPT:
            # Prompt 类命令：handler 返回 prompt 文本，注入给 agent
            ctx = self._build_command_context(args)
            try:
                await cmd.handler(ctx)
            except Exception as exc:
                await self._broadcast({
                    "type": "error",
                    "data": {"message": f"Command error: {exc}"},
                })
                await self._broadcast({"type": "command_done", "data": None})

    def _build_command_context(self, args: str) -> CommandContext:
        """构建命令上下文。"""
        return CommandContext(
            args=args,
            agent=self.agent,
            conversation=self.conversation,
            session=self.session,
            session_manager=self.session_manager,
            memory_manager=self.memory_manager,
            ui=self,  # type: ignore[arg-type]
            config={
                "registry": self.command_registry,
            },
        )

    async def _handle_compact(self) -> None:
        """处理 /compact 命令。"""
        if self.agent is None or self.conversation is None:
            await self._broadcast({
                "type": "error",
                "data": {"message": "Compact requires an active agent."},
            })
            await self._broadcast({"type": "command_done", "data": None})
            return

        await self._broadcast({
            "type": "system",
            "data": {"message": "Compacting conversation..."},
        })

        result = await self.agent.manual_compact(self.conversation)
        if isinstance(result, CompactNotification):
            await self._broadcast({
                "type": "system",
                "data": {"message": result.message},
            })
        elif isinstance(result, ErrorEvent):
            await self._broadcast({
                "type": "error",
                "data": {"message": result.message},
            })

        await self._broadcast({"type": "command_done", "data": None})

    # ------------------------------------------------------------------
    # UIController 协议实现（供命令系统回调）
    # ------------------------------------------------------------------

    def add_system_message(self, text: str) -> None:
        """同步接口 — 在事件循环中调度广播。"""
        asyncio.ensure_future(self._broadcast({
            "type": "system",
            "data": {"message": text},
        }))

    def send_user_message(self, text: str) -> None:
        """同步接口 — 注入用户消息并触发 agent。"""
        asyncio.create_task(self._handle_user_message(text))

    def set_plan_mode(self, enabled: bool) -> None:
        if self.agent is None:
            return
        if enabled:
            self.agent.set_permission_mode(PermissionMode.PLAN)
        else:
            self.agent.set_permission_mode(self.agent.pre_plan_mode)
        self._permission_mode = self.agent.permission_mode
        asyncio.ensure_future(self._broadcast({
            "type": "permission_mode",
            "data": {"mode": self.agent.permission_mode.value},
        }))

    def get_token_count(self) -> tuple[int, int]:
        if self.agent:
            return self.agent.total_input_tokens, self.agent.total_output_tokens
        return 0, 0

    def refresh_status(self) -> None:
        # /permission 等命令改完模式后，把最新状态同步给所有前端。
        if self.agent is None:
            return
        self._permission_mode = self.agent.permission_mode
        asyncio.ensure_future(self._broadcast({
            "type": "permission_mode",
            "data": {"mode": self.agent.permission_mode.value},
        }))

    # ------------------------------------------------------------------
    # 权限响应处理
    # ------------------------------------------------------------------

    def _handle_permission_response(self, data: dict[str, Any]) -> None:
        """处理来自 Web UI 的权限回复。"""
        perm_id = data.get("id", "")
        response_str = data.get("response", "deny")

        self._pending_perm_payloads.pop(perm_id, None)
        future = self._pending_perms.pop(perm_id, None)
        if future is None or future.done():
            return

        # 映射字符串到枚举
        mapping = {
            "allow": PermissionResponse.ALLOW,
            "deny": PermissionResponse.DENY,
            "allowAlways": PermissionResponse.ALLOW_ALWAYS,
        }
        response = mapping.get(response_str, PermissionResponse.DENY)
        future.set_result(response)

    def _handle_ask_user_response(self, data: dict[str, Any]) -> None:
        """处理 AskUserQuestion 的前端回答。"""
        ask_id = str(data.get("id", ""))
        future = self._pending_asks.pop(ask_id, None)
        self._pending_ask_payloads.pop(ask_id, None)
        if future is None or future.done():
            return
        if data.get("cancelled"):
            future.set_result(None)
            return
        raw_answers = data.get("answers") or {}
        answers: dict[str, str] = {}
        if isinstance(raw_answers, dict):
            for key, value in raw_answers.items():
                if isinstance(value, (list, tuple)):
                    answers[str(key)] = ", ".join(
                        str(item).strip() for item in value if str(item).strip()
                    )
                elif value is not None:
                    answers[str(key)] = str(value)
        future.set_result(answers)

    def _handle_plan_approval_response(self, data: dict[str, Any]) -> None:
        """处理计划审批结果。"""
        plan_id = str(data.get("id", ""))
        future = self._pending_plans.pop(plan_id, None)
        self._pending_plan_payloads.pop(plan_id, None)
        if future is None or future.done():
            return
        decision = parse_plan_approval_decision(
            str(data.get("choice", "cancel")),
            str(data.get("feedback", "")),
        )
        future.set_result(decision)

    def _resolve_pending_interactions_on_cancel(self) -> None:
        """用户停止任务时，用拒绝/取消结果唤醒所有挂起的交互 Future。"""
        for future in list(self._pending_perms.values()):
            if not future.done():
                future.set_result(PermissionResponse.DENY)
        for future in list(self._pending_asks.values()):
            if not future.done():
                future.set_result(None)
        for future in list(self._pending_plans.values()):
            if not future.done():
                future.set_result(
                    PlanApprovalDecision(PlanApprovalChoice.CANCEL)
                )
        self._expire_pending_interactions()

    def _expire_pending_interactions(self) -> None:
        """清理本轮结束后残留的交互状态，避免下一次请求串线。"""
        self._pending_perms.clear()
        self._pending_perm_payloads.clear()
        self._pending_asks.clear()
        self._pending_ask_payloads.clear()
        self._ask_ids_by_tool.clear()
        self._pending_plans.clear()
        self._pending_plan_payloads.clear()

    def _pending_interaction_snapshot(self) -> dict[str, Any] | None:
        """返回当前等待中的交互，供桌面端刷新/重连后恢复弹窗。"""
        if self._pending_ask_payloads:
            return next(iter(self._pending_ask_payloads.values()))
        if self._pending_plan_payloads:
            return next(iter(self._pending_plan_payloads.values()))
        if self._pending_perm_payloads:
            return next(iter(self._pending_perm_payloads.values()))
        return None

    # ------------------------------------------------------------------
    # 扩展点（桌面 GUI 子类复用同一套 agent 装配与事件流）
    # ------------------------------------------------------------------

    def _welcome_messages(self) -> list[dict[str, Any]]:
        """客户端接入时推送的首批消息，子类可追加自己的初始状态。"""
        return [
            {
                "type": "connected",
                "data": {
                    "session": self.session_id,
                    "cwd": str(self.work_dir),
                },
            },
            {"type": "commands", "data": self._build_command_list()},
        ]

    async def _handle_extension_message(
        self, msg_type: str, data: dict[str, Any], connection: Any = None
    ) -> bool:
        """子类扩展消息入口，返回 True 表示该消息已被处理。"""
        return False

    def _record_user_message(self, content: str) -> None:
        """用户消息写入 conversation 之后的回调（默认不做任何事）。"""

    def _after_loop(self) -> None:
        """一轮 agent.run() 结束后的回调（默认不做任何事）。"""

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------

    def _build_command_list(self) -> list[dict[str, str]]:
        """构建命令列表，推送给前端用于斜杠命令菜单。"""
        result = []
        for cmd in self.command_registry.list_commands():
            result.append({
                "name": cmd.name,
                "description": cmd.description,
            })
        return result

    async def _broadcast(self, msg: dict[str, Any]) -> None:
        """向所有已连接的 WebSocket 客户端广播消息。"""
        if not self._connections:
            return
        data = json.dumps(msg, ensure_ascii=False)
        # 复制集合避免迭代中修改
        closed = []
        for ws in list(self._connections):
            try:
                await ws.send(data)
            except websockets.ConnectionClosed:
                closed.append(ws)
            except Exception:
                closed.append(ws)
        for ws in closed:
            self._connections.discard(ws)
