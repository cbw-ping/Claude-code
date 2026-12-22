# 后端流程与状态机

本文描述一次会话从建立、发送消息、流式输出、工具调用、权限与计划审批、中断，到错误处理与结束的完整时序，并给出运行状态定义、转移条件，以及断线重连与消息重放的实际行为。

内容依据当前仓库代码实读整理（基线 commit `abf0ac2`），以代码实际行为为准。凡代码中未找到实现、或存在两种合理理解的地方，均标注 **待确认**，不做推测性描述。

阅读前建议先了解两个内存对象：

- `ConversationManager`（`cbwcode/conversation.py`）：纯内存的消息历史，是发给模型的唯一事实来源。
- `Session`（`cbwcode/memory/session.py`）：磁盘上的追加式记录，见 [domain-concepts.md](domain-concepts.md)。

---

## 1. 运行形态与「建立连接」

### 1.1 四种入口

`cbwcode/__main__.py::main()` 在 argparse 之前先拦截 `--teammate`，其余按参数分流：

| 入口 | 触发方式 | 是否长连接 | 说明 |
| --- | --- | --- | --- |
| 交互式 TUI | `cbwcode` | 无（进程内） | `CBWCodeApp`（Textual） |
| 非交互 | `cbwcode -p "<prompt>"` | 无 | 一次性跑 `Agent.run()`，`text` 或 `stream-json` 输出 |
| Remote | `cbwcode --remote` | WebSocket | `RemoteServer`，浏览器访问 `http://localhost:18888` |
| 队友 worker | `cbwcode --teammate --team-name <t> --agent-name <n>` | 无（邮箱轮询） | 由 tmux/iTerm2 窗格或 `-m cbwcode` 拉起，非 TUI |

### 1.2 TUI 的「连接建立」

TUI 没有网络连接概念，「建立连接」对应的是**选择 provider 并装配运行时**：

```mermaid
flowchart TD
    A[app.on_mount] --> B{providers 数量}
    B -- 1 --> C[_select_provider]
    B -- 多个 --> D[显示 provider 列表]
    D --> E[option_selected] --> C
    C --> F[create_client: 缺 API key 直接报错返回]
    F --> G[构造 PermissionChecker + RuleEngine + PathSandbox]
    G --> H[可选: 为 Bash 挂 OS 沙箱]
    H --> I[load_instructions + MemoryManager + SessionManager.cleanup]
    I --> J[SessionManager.create: 新 session_id]
    J --> K[FileHistory 绑定]
    K --> L[注册内置工具 + ToolSearch + AskUserQuestion + ExitPlanMode]
    L --> M[构造 Agent]
    M --> N[注册 Agent/TeamCreate/TeamDelete/TaskStop/SyntheticOutput]
    N --> O[team_manager / task_manager / trace_manager]
    O --> P[注册 /trace /tasks 命令]
    P --> Q[MCP 异步连接: 不阻塞 UI]
    Q --> R[startup hook]
```

要点：

- 只有一个 provider 时自动选中；多个时先渲染选择列表（`app.py::on_option_list_option_selected`）。
- `create_client()` 缺 API key 抛 `AuthenticationError`，TUI 只显示错误，**不会**继续装配后续组件（`app.py::_select_provider`）。
- MCP 连接在后台任务中进行；用户在连接完成前发消息时，`_send_message` 会先等待 `_mcp_init_task` 并提示 "Waiting for MCP servers to connect..."。
- TUI 每次启动都会 `SessionManager.cleanup()`（默认清理 30 天未活跃的会话）并立即 `create()` 一个新会话；Remote 只 `create()`，不调用 `cleanup()`。

### 1.3 Remote 的「连接建立」

`cbwcode/remote.py` 用 `websockets` 同时提供 HTTP（`/` 返回内嵌 HTML）与 WebSocket（`/ws`），其他路径返回 404，单帧上限 4 MB。启动顺序为：`_init_agent()` → `_init_mcp()` → 起服务。

单个 WebSocket 连接的处理：

1. 加入 `_connections` 集合；
2. 广播 `connected`（含 `session` 与 `cwd`）与 `commands`（斜杠命令表）；
3. 进入读循环，处理客户端消息。

客户端 → 服务端只有四种消息类型（`remote.py::_ws_handler`）：

| 类型 | 行为 |
| --- | --- |
| `user_message` | `asyncio.create_task(_handle_user_message(...))`，不阻塞读循环 |
| `permission_response` | 按 `id` 找到 pending future 并 set_result（`allow` / `deny` / `allowAlways`） |
| `cancel` | 设置 `_cancel_event` |
| `ping` | 广播 `pong` |

服务端 → 客户端的事件类型见 §2.7。

### 1.4 非交互与 worker 的差异

- `-p`：`PermissionRequest` 一律自动 `ALLOW`（`__main__.py`），因此不会出现人工确认；有 team 时会进入轮询，用 `run_to_completion` 处理队友回传。
- teammate worker：权限模式固定 `BYPASS`（`__main__.py::_run_teammate`），主循环是 `run_to_completion` + 邮箱轮询，不产生 `AgentEvent` 流。

---

## 2. 一次会话的完整时序（TUI）

### 2.1 总览

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户
    participant T as TUI app.py
    participant A as Agent agent.py
    participant C as LLMClient client.py
    participant L as LLM API
    participant P as PermissionChecker
    participant X as 工具/MCP
    participant S as Session jsonl

    U->>T: 提交输入
    T->>T: 若正在流式则取消上一次任务
    T->>A: conversation.add_user_message + session.append
    T->>A: agent.run(conversation)

    loop 每轮迭代
        A->>A: turn_start hook / 消费邮箱 / 通知注入
        A->>A: pre_send hook / 构造 system prompt
        A->>A: plan、coordinator、deferred tools 提醒
        A->>A: auto_compact（接近窗口上限时）
        A->>C: stream(conversation, system, tools)
        C->>L: 请求
        L-->>C: 流式增量
        C-->>A: TextDelta / ThinkingDelta / ToolCall*
        A-->>T: StreamText / ThinkingText / ToolUseEvent
        Note over A,X: 非 ask 工具在流式期间并发提交执行
        C-->>A: StreamEnd(usage)
        A-->>T: UsageEvent（累计值）
        alt 无工具调用
            A->>A: add_assistant_message
            A-->>T: LoopComplete
        else 有工具调用
            A->>A: add_assistant_message(tool_uses) + usage anchor
            A->>X: 执行工具（并发结果 + 顺序 ask 结果）
            X-->>A: ToolResult
            A->>A: 单条溢写 + 聚合预算
            A->>A: add_tool_results_message
            A-->>T: ToolResultEvent
            A-->>T: TurnComplete
        end
    end
    T->>S: 按 history_cursor 追加本轮新消息
```

### 2.2 阶段 1：用户提交

`app.py::on_chat_input_submitted` → `_dispatch_command`：

1. **抢占**：若 `_streaming` 为真且输入不以 `/` 开头，取消当前 `_agent_task` 并提示 `(response interrupted)`。
2. **斜杠命令**：以 `/` 开头走命令注册表，不进 Agent 循环。
3. **普通消息**：`_agent_task = asyncio.create_task(self._send_message(text))`。

`_send_message` 的准备工作（顺序固定）：

1. `_refresh_skills_if_needed()`；
2. MCP 未就绪则等待；
3. `@` 文件引用展开为文件内容；
4. 启动 memory recall 预取任务（与后续 LLM 调用并行，工具执行后注入）；
5. 渲染用户气泡，`conversation.add_user_message(text)`，`session.append(Message(role="user", ...))`；
6. 首次注入 MCP 指令（`_mcp_instructions_ok` 只放行一次）；
7. 记录 `history_cursor = len(conversation.history)`，用于收尾时增量落盘；
8. 挂载 AI 回复区、spinner、teammate 树，`_start_teammate_polling()`（0.5s）；
9. `async for event in self.agent.run(self.conversation)`。

### 2.3 阶段 2：Agent 每轮迭代（准备）

`agent.py::Agent.run()` 在进入循环前做三件事：注入环境上下文（`build_environment_context`）、注入长期记忆与 `CBWCODE.md`（`inject_long_term_memory`）、执行 `session_start` hook。

此后每轮 `while True` 固定执行：

| 顺序 | 动作 | 代码 |
| --- | --- | --- |
| 1 | `iteration += 1`；`max_iterations > 0` 且超限则 `ErrorEvent` 并 break | `Agent.run` |
| 2 | `turn_start` hook | `hook_engine.run_hooks` |
| 3 | 消费团队成员邮箱，消息以 `[Message from X]` 形式作为 user 消息入历史 | `_consume_mailbox` |
| 4 | `notification_fn()` 取后台任务/团队回传，作为 system-reminder 入历史（仅 Remote 与 `-p` 设置该回调；TUI 用 2 秒轮询在两次请求之间注入，其中任务通知按 user 消息、团队通知按 system-reminder） | `add_system_reminder` |
| 5 | `pre_send` hook | `run_hooks` |
| 6 | `build_system_prompt(hook_prompts)` | `prompts.py` |
| 7 | Plan 模式：生成 plan 文件路径 + 每轮注入 plan 提醒 | `build_plan_mode_reminder` |
| 8 | Coordinator 模式：每轮注入调度提醒 | `teams/coordinator.py` |
| 9 | 未发现的 deferred 工具清单提醒（提示用 ToolSearch 加载 schema） | `registry.get_deferred_tool_names` |
| 10 | `tools = registry.get_all_schemas(protocol)` | — |
| 11 | `auto_compact(...)`：接近上下文上限时压缩 | `context/manager.py` |
| 12 | `client.stream(...)` 并逐事件转发 | 见 §2.4 |

Plan 提醒的节奏（`prompts.py::build_plan_mode_reminder`）：第 1 轮注入完整版；第 2–5 轮仍是完整版（附件档位为 0）；此后每 5 轮一个档位，档位为 5 的倍数时回到完整版（即第 26–30 轮），其余轮为精简版。

自动压缩（`context/manager.py::auto_compact`）的关键参数与行为：

- 软阈值 = `context_window - 20000 - 13000`，低于此不压缩；
- 硬阈值 = `context_window - 20000 - 3000`，达到即强制压缩、**绕过**熔断器；
- 软硬之间走熔断器：连续失败 3 次后返回字符串 `"自动压缩已熔断（连续失败 3 次）..."`，由 `Agent.run` 转成 `ErrorEvent`；
- 压缩只摘要前缀，尾部按 `KEEP_RECENT_TOKENS=10000` / `MIN_KEEP_MESSAGES=5` / `KEEP_MAX_TOKENS=40000` 原样保留；前缀小于 `MIN_SUMMARIZE_PREFIX_TOKENS=2000` 时放弃压缩；
- 摘要调用失败会重试 3 次；遇到「prompt too long」类错误时丢弃约 1/5 的轮次分组后重试；
- 成功后 `conversation.replace_history(...)` 清空用量锚点，并 `cleanup_tool_results` 清空溢写目录；返回 `CompactEvent(before_tokens, boundary)`。

### 2.4 阶段 3：流式输出与工具并发执行

`client.py` 三个实现（`AnthropicClient` / `OpenAIClient` / `OpenAICompatClient`）都把各自的流式协议收敛成同一组事件：`TextDelta`、`ThinkingDelta`、`ThinkingComplete`、`ToolCallStart`、`ToolCallDelta`、`ToolCallComplete`、`StreamEnd`。

`StreamCollector.consume()` 边收集边转发：

| 上游事件 | 累积到 `LLMResponse` | 对下游产出 |
| --- | --- | --- |
| `TextDelta` | `text` | `StreamText` |
| `ThinkingDelta` | —（仅透传） | `ThinkingText` |
| `ThinkingComplete` | `thinking_blocks` | 无 |
| `ToolCallComplete` | `tool_calls` | `ToolUseEvent` |
| `StreamEnd` | `stop_reason` / tokens / cache | 无 |

收到 `ToolUseEvent` 时，`Agent.run` **立即**做一次权限预判：

- `decision.effect == "ask"` → 放入 `deferred_tool_calls`，等流结束后顺序执行；
- 其他（`allow` / `deny`）→ `executor.submit(self._execute_single_tool_direct(tc))`，工具在 LLM 仍在输出时就开始跑。

流结束后 `executor.collect_results()` 用 `asyncio.gather(..., return_exceptions=True)` 收集，**按提交顺序**返回。

> 注意：`agent.py::partition_tool_calls`（按 `is_concurrency_safe` 分批）在生产路径中未被调用，仅被 `tests/test_agent.py` 引用。实际行为是所有非 ask 工具一起并发提交，不区分工具是否声明为并发安全。**待确认**这是否为遗留实现。

### 2.5 阶段 4：工具结果入历史

对每个结果依次做三件事，然后一次性写入历史：

1. `_maybe_persist_or_truncate`：单条结果超过 `MAX_OUTPUT_CHARS = 50000` 字符时写盘到 `.cbwcode/sessions/<session_id>/tool-results/<tool_use_id>.txt`，历史里替换为前 2KB 预览 + 文件路径；写盘失败则保留原文。溢写文件被 `ReadFile` 读回的结果（`is_spill_readback`）豁免，避免「读回—再溢写」循环。
2. `apply_tool_result_budget`：一条 user 消息内所有结果合计超过 `AGGREGATE_CHAR_LIMIT = 200000` 时，从最长的开始补溢写，直到回到限额内（豁免项不参与）。
3. `add_tool_results_message(tool_results)`：一次性作为一条 user 消息入历史。

顺序确认路径（`deferred_tool_calls`）是逐个串行：每轮 `async for item in self._execute_tool(tc)`，遇到 `PermissionRequest` 就 yield 给 UI 并 `await future`，拿到答复后继续。因此**同一轮里只要第一个工具需要确认，后续工具都必须排队等它**。

### 2.6 阶段 5：本轮结束判定

| 条件 | 行为 |
| --- | --- |
| `response.stop_reason == "max_tokens"` 且未升级过 | 把 `max_output_tokens` 提到 `MAX_TOKENS_CEILING = 64000`；若已产出文本，则入历史并追加「继续」提示；`RetryEvent("max_tokens escalation")`，`continue` 重来本轮 |
| `max_tokens` 且已升级 | 最多再做 `MAX_OUTPUT_TOKENS_RECOVERIES = 3` 次恢复，每次同样入历史 + 提示 + `RetryEvent`；超过后不再恢复，走正常分支 |
| 无 `tool_calls` | 入历史 → 触发记忆提取与 consolidation → `turn_end` + `session_end` hook → `file_history.make_snapshot` → `LoopComplete` → break |
| 有 `tool_calls` 且包含 `ExitPlanMode` | 工具照常执行、结果入历史，然后 `TurnComplete` + `LoopComplete` 并 break（不等模型再说一句） |
| 有 `tool_calls`（其他） | `turn_end` hook → `TurnComplete` → 进入下一轮 |

TUI 侧在 `TurnComplete` / `LoopComplete` 时把 `conversation.history[history_cursor:]` 逐条 `session.append` 落盘；`LoopComplete` 时还会写 `SessionMeta.total_tokens` 并异步生成会话摘要。`CompactNotification` 会先持久化 `compact_boundary`，再把 `history_cursor` 推进到重建后历史的末尾，避免压缩前缀重复写盘。

### 2.7 事件与前端映射

`AgentEvent`（`agent.py`）→ TUI / Remote 的处理：

| 事件 | TUI | Remote（WebSocket `type`） |
| --- | --- | --- |
| `StreamText` | 累积渲染 Markdown | `stream_text` |
| `ThinkingText` | 触发滚动 | `thinking_text` |
| `RetryEvent` | 系统消息 `↻ Retrying: ...` | `retry`（含 `waitMs`） |
| `ToolUseEvent` | 挂 `ToolCallBlock` / `SubAgentBlock` | `tool_use` |
| `ToolResultEvent` | 回填工具块结果 | `tool_result`（先补发 `stream_end`） |
| `PermissionRequest` | 内联权限组件 | `permission_request`（带 `id`） |
| `TurnComplete` | 落盘 + 折叠工具组 + 开新回复区 | `turn_complete` |
| `LoopComplete` | 显示耗时；Plan 模式下弹审批 | `loop_complete`（含 `elapsed`） |
| `UsageEvent` | 显式忽略（`pass`） | `usage` |
| `CompactNotification` | 系统消息 + 持久化 boundary | `compact`（只发 message，不含 boundary） |
| `HookEvent` | 系统消息 | `system` |
| `ErrorEvent` | 红色错误消息 | `error` |

除上表外，Remote 还会发出与连接/命令相关、不来自 `AgentEvent` 的消息：`connected`（含 `session`、`cwd`）、`commands`、`pong`、`clear`、`command_done`、`system`（文本提示）。

---

## 3. 工具调用与权限

### 3.1 执行前检查顺序

两条执行路径（`_execute_single_tool_direct` / `_execute_tool`）的前置检查顺序一致：

1. 工具不存在 → `Error: unknown tool '<name>'`；
2. 工具被禁用（`registry.is_enabled` 为假）→ `Error: tool '<name>' is disabled`；
3. `pre_tool_use` hook 返回拒绝 → `Hook rejected: <reason>`；
4. 权限判定为 `deny` → `Permission denied: <reason>`；
5. 权限判定为 `ask`：顺序路径询问用户，流式路径不会走到这里（已在预判阶段延迟）；
6. `params_model.model_validate` 失败 → `Parameter validation error: ...`；
7. `tool.execute` 抛异常 → `Tool execution error: ...`；
8. `post_tool_use` hook；
9. `ReadFile` 成功时记录 recovery 快照（供压缩后重建上下文）。

第 1–4、6、7 步的失败都以 `is_error=True` 的**工具结果**返回给模型，不中断循环——模型可以自行换工具或改参数重试。

### 3.2 权限分层判定

`permissions/checker.py::PermissionChecker.check()` 按固定优先级逐层判定，任一层命中即返回：

| 层 | 条件 | 结果 |
| --- | --- | --- |
| 0 | Plan 模式且工具属于 `Agent` / `ToolSearch` / `AskUserQuestion` / `ExitPlanMode`，或写的是 plan 文件 | allow |
| 1 | 命令类工具且 `is_safe_command` 判定为只读 | allow |
| 1b | 命令类工具命中危险命令黑名单（如 `rm -rf`、`git push --force`） | **deny** |
| 1c | OS 沙箱开启且为命令类工具：按逻辑与/或、分号、管道符拆分复合命令，逐条查规则，命中 deny 则 deny，命中 ask 则 ask，否则 | allow |
| 2 | 文件类工具被路径沙箱拦截（非 BYPASS 模式） | ask |
| 3 | 规则引擎（用户 / 项目 / 本地三级 YAML） | allow / deny |
| 4b | 会话级 `allow-always` 集合（内存，前缀通配） | allow |
| 4 | 权限模式矩阵兜底 | allow / deny |
| 5 | 以上都没有结论 | **ask**（HITL） |

权限模式矩阵（`permissions/modes.py`）：

| 模式 | read | write | command |
| --- | --- | --- | --- |
| `default` | allow | ask | ask |
| `acceptEdits` | allow | allow | ask |
| `plan` | allow | ask | ask |
| `bypassPermissions` | allow | allow | allow |

TUI 用 `shift+tab` 在 `default → acceptEdits → plan → bypassPermissions` 之间循环（`_MODE_CYCLE`）。

### 3.3 HITL 的三种答复

`PermissionRequest(tool_name, description, future)` 由 UI 决定答复；TUI 的内联组件提供三个选项（`permission_dialog.py`）：

| 答复 | 行为 |
| --- | --- |
| `ALLOW` | 执行工具 |
| `ALLOW_ALWAYS` | 追加一条本地持久化规则（`permissions.local.yaml`，pattern 为内容前 60 字符 + `*`），同时加入会话级放行集合，本轮立即生效 |
| `DENY` | 返回 `REJECTED_TOOL_RESULT`（"The user rejected this tool use. Nothing was changed..."），`is_error=True` |

描述文本由 `PermissionChecker.describe_tool_action` 生成：优先用 `extract_content` 取出的路径/命令，取不到则拼接参数摘要（单值截断 80 字符）。

### 3.4 两条执行路径的差异

| 维度 | 流式并发路径 | 顺序确认路径 |
| --- | --- | --- |
| 触发条件 | 预判不是 `ask` | 预判是 `ask` |
| 时机 | LLM 仍在输出时 | 整个流结束、其他结果已收集后 |
| 并发 | 全部一起提交 | 逐个串行 |
| `ask` 处理 | 不可能出现（被延迟） | yield `PermissionRequest` 并阻塞等待 |
| 工具名/禁用/权限 | 会二次校验（`allow`/`deny` 再判一次） | 同左 |
| 结果顺序 | 按提交顺序 | 按 `tool_calls` 顺序 |

同一个工具因此可能被 `check()` 两次（预判一次、执行前一次）。判定是纯函数式读取，不产生副作用，但**待确认**是否需要去重。

---

## 4. 计划审批

### 4.1 Plan 模式的进入与约束

进入方式：`shift+tab` 循环到 `plan`、`/plan [任务]` 命令、或 teammate 的 `plan_mode_required=true`。`/plan` 会记住进入前的模式（`_pre_plan_mode`），以便审批时恢复。

Plan 模式生效期间：

- 每轮追加 plan 提醒，且提示词明确「除 plan 文件外禁止任何写入与非只读操作」；
- plan 文件路径由 `Agent._get_plan_path()` 惰性生成：`.cbwcode/plans/<形容词>-<名词>-<MMDD-HHMM>.md`，缓存在 `_plan_path_cache`；
- 权限检查层 0 放行 `Agent` / `ToolSearch` / `AskUserQuestion` / `ExitPlanMode` 以及针对该 plan 文件的 `WriteFile` / `EditFile`；
- 其他写入会落到模式矩阵的 `ask`，由 HITL 兜住。

### 4.2 ExitPlanMode 与用户审批

```mermaid
sequenceDiagram
    participant M as 模型
    participant A as Agent
    participant T as TUI
    participant U as 用户

    M->>A: tool_use: ExitPlanMode
    A->>A: 执行工具（校验处于 plan 模式且 plan 文件存在）
    A->>A: 结果入历史
    A-->>T: TurnComplete + LoopComplete（本轮直接结束）
    T->>T: LoopComplete 时若 agent.plan_mode 为真
    T->>U: 渲染 InlinePlanWidget
    U->>T: 选择 YOLO / MANUAL / FEEDBACK
    alt YOLO
        T->>A: set_permission_mode(BYPASS)
        T->>A: 发送「已退出 plan + 已批准计划全文」
    else MANUAL
        T->>A: 恢复 _pre_plan_mode
        T->>A: 发送「已退出 plan + 已批准计划全文」
    else FEEDBACK
        T->>A: 把用户反馈作为新消息发送（模式不变，仍在 plan）
    end
```

细节：

- `ExitPlanModeTool` 有三个前置校验：不在 plan 模式 → 错误结果；plan 文件不存在 → 错误结果；通过则返回「本轮结束后退出」的提示文本。
- 「本轮直接结束」由 `Agent.run` 中的 `exit_plan_called` 判断驱动，不依赖模型是否继续输出。
- `FEEDBACK` 分支不调用 `set_permission_mode`，因此用户提交反馈后仍在 plan 模式内继续规划。
- 重入提示：若本会话曾通过审批退出过 plan 模式（`_has_exited_plan_mode`），再次 `/plan` 且 plan 文件存在时，会注入「你已经重新进入 plan 模式，之前的计划在 …」的提醒。

### 4.3 队内计划审批（teammate）

只对 `plan_mode_required=true` 拉起的队友生效，走邮箱而非 UI：

1. 队友以 `PermissionMode.PLAN` 启动（`AgentTool._execute_as_teammate` 中 `plan_mode_required` 为真时）；
2. 队友一轮结束（意味着调过 `ExitPlanMode`）后，`spawn_inprocess.py::_run_plan_approval` 读取 plan 文件全文，写入 lead 邮箱，类型 `plan_approval_request`，并置 `progress.status = "awaiting plan approval"`；
3. 队友每 0.5s 轮询邮箱，**不设超时**，只接受 `request_id` 匹配的 `plan_approval_response`；
4. 批准 → 切回 `DEFAULT` 模式并可执行；驳回 → 把反馈拼成下一轮 prompt，继续修订计划。

适用范围限制（按当前代码）：

- 这段逻辑位于 `spawn_inprocess.py`，仅被 `__main__._run_teammate`（即 tmux / iTerm2 窗格拉起的独立 worker 进程）使用。
- backend 为 `in-process` 的队友由 lead 进程内的 `TaskManager.launch` 驱动（`_run_background`），**没有**计划审批分支：一轮跑完后只发 `[idle]` 通知，并在最多 60 次、每次 1 秒的窗口内轮询自己的邮箱。
- 因此 `plan_mode_required` 的实际效果依赖 backend 类型。**待确认** in-process 队友是否也应支持计划审批。

---

## 5. 中断

### 5.1 触发方式

| 方式 | 代码 | 语义 |
| --- | --- | --- |
| `Esc` | `app.py::action_cancel` | 若存在运行中的子任务，先把子任务 `adopt_running` 转后台并返回；否则 `_agent_task.cancel()`。注意 `_subagent_task` 在代码中从未被赋值，该分支实际不会触发（**待确认**），因此当前等价于直接取消 |
| `Ctrl+C`（流式中） | `app.py::action_handle_ctrl_c` | 取消 `_agent_task`，提示 `(response interrupted)`，立即 `_finish_streaming()` |
| 流式中提交新消息 | `on_chat_input_submitted` | 取消旧任务 → `_finish_streaming()` → 用新消息开新任务 |
| Remote `cancel` 消息 | `remote.py::_handle_user_message` | 置位 `_cancel_event`，事件转发循环 `break` |

### 5.2 实际后果

- TUI 取消的是 **asyncio 任务**：`CancelledError` 在 `async for` 处抛出，`_send_message` 的 `except asyncio.CancelledError` 渲染已累积文本 + `*[cancelled]*`，`finally` 中 `_finish_streaming()` 复位 spinner、teammate 轮询等。
- **未落盘**：中断时正在生成的 assistant 消息没有机会 `add_assistant_message`，因此不进入历史（UI 上仍显示为已中断的文本）。
- **已入历史的悬空 tool_use**：若中断发生在「assistant 消息（含 tool_uses）已入历史、tool_results 尚未入历史」之间，历史里会留下没有结果的工具调用。下次请求前由 `ensure_tool_pairing` 补一条 `is_error=True` 的 `INTERRUPTED_TOOL_RESULT`，**只作用于本次请求**，不写回历史。
- **已提交的工具任务不保证停止**：`StreamingExecutor.submit` 创建的 `asyncio.Task` 在取消时没有被显式 `cancel()`（代码中无对应调用）。**待确认**这是否有意——影响是中断后某些工具（如写文件、Bash）可能仍继续执行到结束。
- Remote 的 `cancel` 只停止事件转发，**不取消** `agent.run()` 的 asyncio 任务，与 TUI 不同；转发循环退出后 `agent` 的异步生成器被关闭。
- `AskUserQuestion` 工具自带 300 秒超时，超时返回 "User did not respond within 5 minutes"。

---

## 6. 错误处理

| 错误来源 | 触发点 | 表现 | 是否中断循环 |
| --- | --- | --- | --- |
| 鉴权失败 | `create_client` / 各 client 的 `AuthenticationError` | 装配阶段直接报错，TUI 只显示错误 | 是（无法启动） |
| 限流 | `client.py` 转成 `RateLimitError`（带 `retry_after`） | 冒泡到 UI；`error` 消息 / 红色文本 | 是（本轮结束） |
| 网络错误 | 转成 `NetworkError` | 同上 | 是 |
| API 状态码错误 | 转成 `LLMError("API error (<code>): ...")` | 同上 | 是 |
| 输出长度超限 | `stop_reason == "max_tokens"` | `RetryEvent`，先提升上限，再最多 3 次续写 | 否（重试） |
| 迭代超上限 | `max_iterations > 0` 且超限 | `ErrorEvent("Agent reached maximum iterations (...)")` | 是 |
| 压缩失败 | `auto_compact` 返回字符串 | `ErrorEvent`（TUI 显示压缩失败消息） | 否 |
| 压缩熔断 | 软硬阈值之间且连续失败 3 次 | `ErrorEvent("自动压缩已熔断...")` | 否 |
| 未知/禁用工具 | 执行前检查 | 错误工具结果 | 否 |
| 参数校验失败 | `model_validate` | `Parameter validation error: ...` | 否 |
| 工具执行异常 | `tool.execute` | `Tool execution error: ...` | 否 |
| Hook 拒绝 | `pre_tool_use` 且 `hook.reject` | `Hook rejected: ...` | 否 |
| 用户拒绝 | HITL `DENY` | `REJECTED_TOOL_RESULT` | 否 |
| 斜杠命令异常 | handler 抛异常 | TUI `命令执行失败: ...`；Remote `Command error: ...` | 否 |
| 后台任务异常 | `_run_background` | `status="failed"`，结果 `Error: ...`，经通知回传 | 否（主循环不受影响） |

`Agent.run()` 自身**没有**针对 `LLMError` 的 try/except，异常直接冒到调用方：

- TUI：`_send_message` 捕获 `LLMError` → `_show_error(str(e))`；
- Remote：`_handle_user_message` 捕获 `Exception` → 广播 `error`；
- `-p`：`_run_prompt` 没有包裹异常处理，`LLMError` 会从 `asyncio.run` 抛出（进程以 traceback 退出）。**待确认**是否符合预期。

一个容易忽略的行为：流式中途抛错时，已产出的文本只存在于 UI 的 `accumulated_text` 里，**不会**入历史；后续轮次的模型看不到这段内容。

---

## 7. 运行状态与转移

状态按「谁在等待」分两类：`Prepare` / `Streaming` / `ToolRunning` / `Compacting` 由 Agent 主循环推进；`AwaitingPermission` / `AwaitingPlanApproval` 由调用方（TUI / Remote / lead）阻塞等待 future 或用户输入，`Interrupted` 由取消信号进入。

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Prepare: 用户提交普通消息
    Prepare --> Compacting: token 估算 ≥ 软阈值
    Compacting --> Prepare: 摘要成功并 replace_history
    Compacting --> Error: 摘要失败 / 熔断
    Prepare --> Streaming: 发出 LLM 请求
    Streaming --> ToolRunning: 收到 ToolCallComplete（非 ask，已在流式期间并发提交）
    Streaming --> ToolRunning: 流结束后执行 deferred（ask）工具
    Streaming --> Completed: 流结束且无 tool_calls
    Streaming --> Interrupted: Esc / Ctrl+C / 新消息抢占
    Streaming --> Error: LLMError / max_iterations 超限
    ToolRunning --> AwaitingPermission: 工具判定为 ask
    AwaitingPermission --> ToolRunning: ALLOW / ALLOW_ALWAYS / DENY
    ToolRunning --> Prepare: 结果入历史，进入下一轮
    ToolRunning --> Completed: 本轮包含 ExitPlanMode
    ToolRunning --> Interrupted: 任务被取消
    AwaitingPermission --> Interrupted: 任务被取消
    Completed --> AwaitingPlanApproval: TUI 且处于 plan 模式
    AwaitingPlanApproval --> Idle: YOLO / MANUAL / FEEDBACK
    Completed --> Idle
    Error --> Idle
    Interrupted --> Idle
```

### 7.1 状态定义与转移条件

| 状态 | 定义 | 进入条件 | 退出条件 | 关键代码 |
| --- | --- | --- | --- | --- |
| **Idle** | 没有运行中的请求；输入可用 | 启动、上一轮完成/中断/报错后 | 用户提交普通消息 | `app.py::on_chat_input_submitted` |
| **Prepare** | 每轮迭代的准备阶段：hook、邮箱、提醒、压缩判定 | 循环进入新一轮 | `auto_compact` 返回后发请求 | `Agent.run` 循环体 |
| **Compacting** | 调用 LLM 生成摘要并重建历史 | 估算 token ≥ 软阈值（或手动 `/compact`） | 成功 → `replace_history` 回到 Prepare；失败/熔断 → Error 事件 | `context/manager.py::auto_compact` |
| **Streaming** | 正在接收 LLM 流式事件 | 发出请求 | 流结束（`StreamEnd`）或异常 | `client.stream` + `StreamCollector` |
| **ToolRunning** | 工具执行中（并发或串行） | 收到 `ToolCallComplete` | 所有结果收集并入历史 | `StreamingExecutor` / `_execute_tool` |
| **AwaitingPermission** | 等待用户对 `ask` 工具表态 | 顺序路径判定 `ask` 并 yield `PermissionRequest` | 三种答复任一兑现 future | `agent.py` + `permission_dialog.py` |
| **AwaitingPlanApproval** | 等待计划审批 | `LoopComplete` 且 `agent.plan_mode` 为真 | 用户选择三个选项之一 | `app.py::_show_plan_approval` |
| **Interrupted** | 任务被取消 | `_agent_task.cancel()` / Remote `cancel` | `_finish_streaming()` 执行完 | `action_cancel` / `action_handle_ctrl_c` |
| **Error** | 本轮以错误结束 | `ErrorEvent` 或异常冒泡 | UI 展示后回到 Idle | `_show_error` / `error` 广播 |
| **Completed** | 本轮自然结束 | 无工具调用，或 `ExitPlanMode` 提前收尾 | `LoopComplete` 处理完 | `Agent.run` |

补充约束：

- `TurnComplete` 不等于结束，只是「一轮工具循环完成」；只有 `LoopComplete` 才代表整个 `agent.run()` 结束。
- TUI 的 `_streaming` 与 Remote 的 `_streaming` 是两个独立布尔量，分别把「同一时间只允许一个请求」。Remote 在 `_streaming` 期间收到 `user_message` 会**静默丢弃**（直接 return，无提示）。
- `/clear`、`/session new|resume` 会重建 `ConversationManager` 并把 `agent._loop_count` 归零，但不会中断正在运行的任务（**待确认**是否需要先取消）。

### 7.2 附属状态机

**权限模式**（`PermissionMode`）

```mermaid
stateDiagram-v2
    [*] --> default: 启动（config.yaml / --mode）
    default --> acceptEdits: shift+tab
    acceptEdits --> plan: shift+tab 或 /plan
    plan --> bypassPermissions: shift+tab
    bypassPermissions --> default: shift+tab
    plan --> bypassPermissions: 计划审批选 YOLO
    plan --> default: 计划审批选 MANUAL（恢复到进入前模式）
    default --> plan: teammate plan_mode_required
    plan --> default: 队友计划被 lead 批准
```

**压缩熔断器**（`CompactCircuitBreaker`）：`closed`（`consecutive_failures < 3`）→ 失败累加；达到 3 次进入 `open`，软阈值区间内跳过自动压缩；一次成功即清零回到 `closed`。硬阈值区间不受熔断影响。

**后台任务**（`BackgroundTask.status`，`agents/task_manager.py`）：`running` → `completed` / `failed` / `cancelled`。`cancel()` 仅对 `running` 有效；结束状态经 `_notify_queue` 推给 `poll_completed()`，再由 `inject_task_notifications` 回注为 system-reminder。

**共享任务板**（`SharedTask.status`，`teams/shared_task.py`）：取值为 `pending` / `in_progress` / `completed` / `blocked`。存储层不校验，`TaskUpdate` 工具层用 `VALID_STATUSES` 校验枚举、非法值返回错误结果；**没有状态机约束**，任意合法状态之间可互相跳转（**待确认**是否需要约束）。

**队员进度**（`TeammateProgress.status`）：`running` / `idle` / `awaiting plan approval` / `completed` / `failed` / `stopped`。TUI 的 teammate 树每 0.5s 读取一次。

---

## 8. 断线重连与消息重放

### 8.1 三个不同层面的「重放」

| 层面 | 是否存在 | 说明 |
| --- | --- | --- |
| 会话恢复重放 | 有 | `/session resume <id>` 从 jsonl 重建历史 |
| 工具配对补位 | 有 | 发请求前 `ensure_tool_pairing` 修补悬空 `tool_use` |
| WebSocket 断线重放 | **没有** | 后端不保存每个连接的历史，重连不补发 |

### 8.2 会话恢复重放（TUI）

`SessionManager.resume(session_id)` 的行为（`memory/session.py`）：

1. 逐行读 `<id>.jsonl`，无法解析或缺少 `role` 的行跳过（兼容旧格式）；
2. 找到**最后一个** `compact_boundary` 记录，只从它开始重放；其之前的原始前缀保留在磁盘但不再重放；
3. boundary 展开为「一条 `user` 摘要消息（带"本次会话延续自之前的对话…"前缀）+ 原样保留的 keep 尾部」；
4. 没有 boundary 时全量重放；
5. 恢复后 `ConversationManager` 直接装载这些消息，`session.meta.message_count` 沿用旧值，jsonl 以追加方式重新打开。

与重放相关的注意点：

- **thinking 块不落盘**，恢复后历史里没有思考内容（其 signature 只在同一轮工具循环内需要）。
- 恢复出来的历史可能含中断留下的悬空 `tool_use`，代码注释明确交由 `ensure_tool_pairing` 处理，不在恢复时截断。
- TUI 的恢复渲染（`_render_restored_messages`）只画 `role` 为 user/assistant 且 `content` 非空的消息，**跳过**带 `tool_results` 的消息与空内容消息；工具调用块、结果、耗时不会重绘。
- jsonl 是**追加式**：`/rewind` 只回退内存里的 `conversation.history`（并可选恢复文件快照），不回写 jsonl；`/clear` 会新建 session 文件而不是截断旧文件。
- Remote 模式虽然创建了 `Session`，但**从不调用 `session.append`**，因此 remote 会话不落盘、也无法用 `/session resume` 恢复（`remote.py` 中无任何写入点）。**待确认**是否为有意设计。

### 8.3 Remote WebSocket 重连

前端（内嵌在 `web_content.py` 的脚本）行为：

- `connect()` 建立 `ws://<host>/ws`；`onopen` 后每 10 秒发一次 `ping`；
- `onclose` 显示 "Reconnecting..." 并在 3 秒后再次 `connect()`（无上限、无退避）；
- 支持 `replay_user` / `replay_assistant` 两种消息：分别按用户气泡、助手 Markdown 渲染。

后端行为（`remote.py`）：

- **连接即广播**：`_ws_handler` 把 `connected` 与 `commands` 通过 `_broadcast` 发给**所有**连接，因此已有客户端会重复收到一份；
- **不保存 per-connection 状态**：没有消息队列、序号、游标，也没有历史缓冲；
- **不发送 `replay_*`**：全仓库中 `replay_user` / `replay_assistant` 只出现在 `web_content.py` 的处理分支里，后端没有任何发送点。

结论（当前代码的实际表现）：

1. 断线重连后只能拿到 `connected` 与 `commands`，**之前的多轮对话不会补发**，页面保持空白直到用户重新发消息；
2. 若断线发生在流式输出中途，重连后只能收到**重连之后**广播的后续增量；断线期间的事件与已发送片段丢失；
3. 多个浏览器标签共享同一个 `conversation` 与同一个 `agent`，所有客户端收到同一份广播；任一客户端发消息都会推动同一个会话（Remote 只支持单会话）；
4. `cancel` 只置位 `_cancel_event`，若此时没有在跑的请求则该信号无效果，且下一次请求会重新创建事件对象；
5. 应用层心跳只用于保活，不携带序号，无法据此检测丢帧。

**待确认**：前端已实现的 `replay_*` 分支是否指向一个尚未完成的后端补发功能；若是，需要后端在连接建立时按 `conversation.history` 生成 `replay_user` / `replay_assistant` 序列。

### 8.4 中断后的历史一致性

- 悬空 `tool_use` 不写回历史，只在发请求前补位，因此多次中断不会让历史不断膨胀出伪造结果。
- 被拒绝的工具用 `REJECTED_TOOL_RESULT` 明确声明「未产生任何改动」；被中断的工具用 `INTERRUPTED_TOOL_RESULT` 明确声明「可能已执行也可能没有」，要求模型自行核实。两者措辞差异是有意的：一个可以断言无副作用，另一个不能。

---

## 9. 待确认清单

1. `partition_tool_calls` 未被生产路径使用，是否应改为按 `is_concurrency_safe` 分批执行。
2. `StreamingExecutor` 提交的工具任务在中断时未被取消，是否应随任务一起取消。
3. Remote 模式的 `cancel` 不取消 `agent.run()` 任务（与 TUI 不一致）。
4. Remote 前端 `replay_user` / `replay_assistant` 后端无发送点，是否为未完成功能。
5. Remote 模式不把消息写入 `Session`，导致无法恢复；是否有意。
6. `/session resume` 在 Remote 下会因 `ctx.config` 缺少 `set_session` / `set_conversation` / `render_restored` 回调而抛 `KeyError`（被捕获后显示 `Command error: ...`），是否需要支持。
7. `-p` 非交互模式未捕获 `LLMError`，异常会直接从 `asyncio.run` 抛出。
8. 同一工具在一轮内可能被 `check()` 两次（预判 + 执行前），是否需要缓存判定结果。
9. Remote 模式下 `/plan` 属于 `LOCAL_UI` 命令但仅处理 `clear` / `compact`，实际返回 "not fully supported"，即无法在浏览器里走计划审批流程。
10. `app.py` 中 `_subagent_task` 从未被赋值，Esc 分支里的 `adopt_running`（把子任务转后台）实际不可达。
