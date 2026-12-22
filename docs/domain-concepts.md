# 领域概念表

本文给 `session`、`task`、`team`、`trace`、`usage` 五个概念下定义，说明它们在系统里的数据来源、包含关系，以及如何映射到实际的数据结构。

依据当前仓库代码实读整理（基线 commit `abf0ac2`）。凡代码中未找到写入点、或同一名称对应多套结构的地方，均标注 **待确认**。

---

## 0. 总览：概念与包含关系

| 概念 | 本质 | 主要数据结构 | 存放位置 | 是否持久化 |
| --- | --- | --- | --- | --- |
| session | 一次对话生命周期的载体 | `Session` / `SessionMeta` / `SessionRecord` | `.cbwcode/sessions/` | 是（TUI） |
| task | 多个对象共用这个词（详见 §2） | `BackgroundTask` / `SharedTask` / 邮箱里的 prompt | 内存 / `<team_dir>/tasks.json` | 部分 |
| team | 多智能体协作单元 | `AgentTeam` / `TeammateInfo` / `Mailbox` / `MailboxMessage` | `~/.cbwcode/teams/<slug>/` | 是 |
| trace | agent 调用树的运行时节点 | `TraceNode` / `TraceManager` | 内存 | 否 |
| usage | LLM 用量，三种口径 | `StreamEnd` / `UsageAnchor` / 各类计数器字段 | 内存 + 少量落盘字段 | 部分 |

```mermaid
flowchart TB
    subgraph 持久层
        S[Session<br/>.cbwcode/sessions/&lt;id&gt;.jsonl]
        SM[SessionMeta<br/>.cbwcode/sessions/&lt;id&gt;.meta]
        TR[Team<br/>~/.cbwcode/teams/&lt;slug&gt;/config.json]
        ST[SharedTaskStore<br/>tasks.json]
        MB[Mailbox<br/>inboxes/&lt;agent_id&gt;.json]
        TP[transcripts/&lt;agent_id&gt;.json]
    end

    subgraph 运行态
        CONV[ConversationManager]
        AG[Agent]
        BG[BackgroundTask]
        TN[TraceNode]
        PRG[TeammateProgress]
        UA[UsageAnchor]
    end

    S -->|从最后一个 compact_boundary 重放| CONV
    SM -->|title/summary/message_count/total_tokens| S
    AG -->|持有| CONV
    AG -->|session_id 决定溢写目录| S
    AG -->|agent_id / trace_id| TN
    AG -->|team_name 关联团队| TR
    AG -->|运行轮次| UA
    TR -->|members 1..N| TI[TeammateInfo]
    TI -->|直连| PRG
    ST -->|1..N| TASK[SharedTask]
    MB -->|每 agent 一个收件箱| TI
    TN -->|按 trace_id 成树| AG
    BG -->|包装一个 Agent| AG
    TP -->|序列化 ConversationManager| CONV
```

---

## 1. session

### 1.1 定义

`session` 指**一次对话的生命周期载体**：它既是磁盘上的追加式记录文件，也是「当前会话 id」这个贯穿 agent 的标识。一个 session 对应一组消息记录，并在恢复时被还原成一个 `ConversationManager`。

代码位置：`cbwcode/memory/session.py`；session id 的消费方在 `cbwcode/agent.py`。

### 1.2 数据结构

| 结构 | 字段 | 说明 |
| --- | --- | --- |
| `Session` | `session_id`、`_file`（追加写文件句柄）、`meta`（`SessionMeta`）、`_sessions_dir` | 活跃会话句柄 |
| `SessionMeta` | `id`、`title`、`summary`、`message_count`、`total_tokens`、`created_at`、`last_active` | 索引信息，独立落盘 |
| `SessionRecord` | `role`、`content`、`timestamp`、`type`、`tool_uses`、`tool_results` | 单条落盘记录 |

落盘格式：

- `<id>.jsonl`：一行一个 `SessionRecord`，键为 `role` / `content` / `ts`（epoch 秒），`type`、`tool_uses`、`tool_results` 为空时省略。
- `<id>.meta`：`SessionMeta` 的 JSON（缩进 2），每次追加消息后重写。
- `<id>/tool-results/<tool_use_id>.txt`：工具结果的溢写文件（`context/manager.py::spill_dir`）。

session id 格式：`session_<YYYYmmdd_HHMMSS>_<4 位随机小写字母数字>`（`_generate_session_id`）。

特殊记录：`type = "compact_boundary"` 时 `role` 为 `system`，`content` 是 `{"summary": ..., "keep": [...]}`，把压缩摘要与被原样保留的尾部消息内联在一条记录里。

### 1.3 数据来源与写入时机

| 触发 | 写入内容 | 代码 |
| --- | --- | --- |
| 启动 / `/clear` / `/session new` | `create()` 新 id + 空 meta 文件 | `SessionManager.create` |
| 用户发消息 | 一条 user 消息（TUI 在 `_send_message` 内直接 append） | `app.py::_send_message` |
| 每个 `TurnComplete` / `LoopComplete` | `conversation.history[history_cursor:]` 的全部新消息 | `app.py::_send_message` |
| 自动/手动压缩成功 | 一条 `compact_boundary`（用 `append_record`，不计入 `message_count`） | `_persist_compact_boundary` / `/compact` handler |
| 每条消息 append 后 | 重写 `<id>.meta`；首条 user 消息前 50 字符作为 `title` | `Session.append` |
| `LoopComplete` | `meta.total_tokens = input + output` 累计值 | `app.py::_send_message` |
| `LoopComplete` 之后异步 | 调 LLM 用最近 10 条消息生成一句话摘要写入 `meta.summary` | `generate_session_summary` |

`meta.total_tokens` 赋值后并不立即单独保存，而是在随后任一次 `session.append`（会重写 meta）或摘要生成（显式 `meta.save`）时落盘。

### 1.4 与运行态的关系

- `Agent.session_id` 只影响两个派生路径：溢写目录 `session_dir`，以及压缩摘要里提示模型「完整会话记录在 `<transcript_path>`」的那句路径（`Agent._transcript_path`）。
- `ConversationManager` 是内存态，`Session` 是磁盘态；两者的桥梁是 `SessionRecord.from_message` / `to_message`。
- **thinking 块不落盘**：`from_message` 只序列化 `content`、`tool_uses`、`tool_results`。
- 恢复时只从最后一个 `compact_boundary` 起重放，boundary 之前的前缀保留在磁盘但不参与重建。

### 1.5 边界与已知差异

- Remote 模式创建了 `Session` 但**从不写盘**，因此 remote 会话不可恢复。
- `/rewind` 只改内存 `conversation.history`，不回写 jsonl；`/clear` 新建文件而非截断。
- `SessionManager.cleanup()` 默认删除 `last_active` 超过 30 天的会话，在 TUI 启动时调用。
- `message_count` 是 append 次数，包含 system-reminder 形式的 user 消息（它们同样是 `Message`）。**待确认**统计口径是否应排除注入提示。

---

## 2. task

「task」在代码中对应**三个互不相干的对象**，理解时必须以「谁调度」为区分依据。

### 2.1 BackgroundTask（进程内后台任务）

代码位置：`cbwcode/agents/task_manager.py`。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | str | `uuid4().hex[:8]` |
| `name` | str | 展示名，缺省为 id |
| `agent` | `Agent` | 实际执行者（子 agent / fork / teammate） |
| `task` | str | 初始 prompt |
| `status` | str | `running` / `completed` / `failed` / `cancelled` |
| `result` | str | 最终文本（`adopt_running` 会拼接） |
| `start_time` / `end_time` | float | `time.monotonic()` |
| `cancel` | callable | 即 `asyncio.Task.cancel` |
| `progress` | `ProgressInfo` | `tool_call_count` / `input_tokens` / `output_tokens` / `last_activity`（其中 `tool_call_count` 与 `last_activity` 无写入点） |

来源与流转：

- 由 `TaskManager.launch()` 创建：`Agent` 工具的 `run_in_background=true`、fork 子 agent（强制后台）、in-process teammate 启动。
- 执行体是 `_run_background`：调用 `agent.run_to_completion(...)`；结束后把 `agent.total_*` 写入 `progress`，`_notify_queue.put(task_id)`。
- `poll_completed()` 取走完成通知 → TUI 用 `inject_task_notifications` 以 `<task-notification>` 形式的 user 消息注入，并自动触发一次新的 `_send_message("", is_notification=True)`。
- `adopt_running()`：把已在跑的子任务收编为后台任务（可附部分结果）。`app.py::action_cancel` 里保留了这个分支，但 `_subagent_task` 从未被赋值，因此当前不会触发（**待确认**是否为未接通的功能）。
- 查询入口：`/tasks`、`/tasks info <id>`、`/tasks cancel <id>`。

### 2.2 SharedTask（团队共享任务板）

代码位置：`cbwcode/teams/shared_task.py`。

| 字段 | 说明 |
| --- | --- |
| `id` | 字符串自增序号（`next_id`） |
| `title` / `description` | 任务标题与描述 |
| `status` | `pending` / `in_progress` / `completed` / `blocked` |
| `assignee` | 指派的队员名（可为空） |
| `blocks` / `blocked_by` | 依赖关系（互相引用的 id 列表） |
| `created_by` | 创建者名字 |

存储：`<team_dir>/tasks.json`，结构为 `{"next_id": n, "tasks": [...]}`。写入即整体重写；`get` / `list_tasks` / `update` 前都会 `_load()` 重新读盘，以保证跨进程看到同一份表。

工具映射：`TaskCreate` / `TaskGet` / `TaskList` / `TaskUpdate`（teammate 工具集中注册，见 `__main__.py::_build_teammate_registry`）。`TaskUpdate` 会用 `VALID_STATUSES`（`pending` / `in_progress` / `completed` / `blocked`）校验状态枚举，非法值返回错误结果；但存储层与流程上没有状态机约束。

### 2.3 TaskStop 操作的不是 task

`TaskStop` 的参数是 `teammate: str`，执行的是 `TeamManager.stop_member(name)`：取消 in-process handle 或 kill tmux/iTerm2 窗格。也就是说，**名字里带 task，语义是「停一个队员」**。它刻意接 `TeamManager` 而非 `TaskManager`，因为队员可能不在本进程的任务表里。

### 2.4 teammate 主循环里的「任务」

teammate 没有独立的任务对象：它的「任务」就是**邮箱里的一条 prompt 文本**。按 backend 分两种驱动方式：

- tmux / iTerm2 窗格：独立进程走 `__main__._run_teammate`，由 `spawn_inprocess.py::_wait_for_next_prompt_or_shutdown` 把未读消息拼成下一轮 prompt，执行完发 `[idle]` 通知，空转时 0.5s 轮询；
- `in-process`：由 lead 进程的 `TaskManager.launch` 驱动（`_run_background`），一轮结束后同样发 `[idle]`，随后在最多 60 次、每次 1 秒的窗口内轮询自己的邮箱，超时即自然结束。

原本的 `p.prompt` 在 spawn 前被写入队友邮箱作为首个任务（窗格后端），或直接作为 `launch(task=...)` 的初始 prompt（in-process）。

### 2.5 各形态对照

| 维度 | BackgroundTask | SharedTask | TaskStop 的对象 | teammate 的「任务」 |
| --- | --- | --- | --- | --- |
| 调度者 | `TaskManager` | 团队任务板 | `TeamManager` | 窗格：worker 邮箱轮询；in-process：`TaskManager` |
| 生命周期 | 一次 `run_to_completion` | 跨多轮、长期存在 | 队员运行期间 | 一轮对话 |
| 持久化 | 否（内存） | 是（`tasks.json`） | 否 | 否（邮箱消息本身落盘） |
| 状态来源 | 代码写入 | 工具写入 | `is_active` 字段 | 无状态字段 |
| 可否被查询 | `/tasks` | `TaskList` | 队员名单 | 无 |

---

## 3. team

### 3.1 定义

`team` 是一个多智能体协作单元：一个 lead（主 agent）+ N 个 teammate，共享一张任务板，通过邮箱收发消息。团队是**跨进程**概念，因此配置放在用户主目录而不是项目目录。

代码位置：`cbwcode/teams/`。

### 3.2 数据结构

| 结构 | 字段 | 落盘 |
| --- | --- | --- |
| `AgentTeam` | `name`（slug）、`lead_agent_id`、`members: list[TeammateInfo]`、`description`、`created_at`、`config_path`（运行时推导，不写入 JSON） | `config.json` |
| `TeammateInfo` | `name`、`agent_id`、`agent_type`、`model`、`worktree_path`、`backend_type`、`is_active`、`joined_at`、`progress`（运行时，不落盘） | 内嵌于 `config.json`（驼峰键） |
| `Mailbox` | 目录级对象，每个 agent 一个 `<agent_id>.json` 收件箱 + `.lock` | 是 |
| `MailboxMessage` | `from_agent`（JSON 键为 `from`）、`text`、`timestamp`、`read`、`type`、`request_id`、`approve` | 是 |
| `SharedTaskStore` | `next_id` + `tasks` | `tasks.json` |
| `TeammateProgress` | `name`、`team_name`、`status`、`tool_use_count`、`token_count`、`last_activity`、`recent_activities`（最多 5 条）、`spinner_verb`、`start_time`、`last_message`、内部锁 | 否 |

目录布局：

```
~/.cbwcode/teams/<slug>/
├── config.json              # AgentTeam（含 members）
├── tasks.json               # SharedTaskStore
├── inboxes/<agent_id>.json  # 收件箱；同名 .json.lock 为文件锁
└── transcripts/<agent_id>.json  # 预留：transcript.py 的 save/load 当前仅测试调用
```

`slug` 由 `_sanitize_name` 生成（小写、非字母数字转 `-`、压缩连续 `-`、去首尾 `-`，空则 `team`）；重名时 `unique_team_name` 追加 `-2`、`-3`。

### 3.3 数据来源

- `TeamManager.create_team()`：建目录、写 `config.json`、`tasks.json.init_empty()`、建 `inboxes/`，并缓存到 `_teams` / `_task_stores` / `_mailboxes`。
- `register_member()`：追加 `TeammateInfo` 到 `config.json`，同时登记 `AgentNameRegistry`（名字 → agent_id）与 `_teammate_team_map`。
- 工作树：teammate 创建时 `WorktreeManager.create("team-<team>/<name>")`，路径写入 `TeammateInfo.worktree_path`；删团队时 `git worktree remove --force`。
- 后端类型（`BackendType`）：`tmux`、`iterm2`、`in-process`。判定顺序（`detect_backend`）：显式要求 `in-process` 或非交互模式（如 `-p`、Remote）→ 进程内；Windows → 进程内；否则看环境变量 `TMUX` / `ITERM_SESSION_ID`，都没有则进程内。in-process 的句柄存 `_inprocess_handles`，窗格类存 `_pane_ids`。

### 3.4 成员状态

- `is_active = True` 表示在跑；`False` 表示空闲/已停；`None` 表示未设置（`active_members()` 把 `None` 视为活跃）。
- `set_member_idle()` 置 `False` 并向 lead 邮箱写一条 idle 通知。
- `delete_team()` 要求所有成员都不是活跃状态，否则抛 `TeamError`。

### 3.5 消息与协议

消息类型（`teams/protocol.py`）：`text`、`shutdown_request`、`shutdown_response`、`plan_approval_request`、`plan_approval_response`。后四种必须带 `request_id` 才能把应答对上请求；`shutdown_request` 额外用文本前缀 `[shutdown]` 兼容旧版窗格进程。

投递路径：

- lead 侧每轮开头 `drain_lead_mailbox()` 把未读消息拼成 `<team-notification team="...">...</team-notification>` 注入为 system-reminder（`RemoteServer` 也是同一函数）。
- 窗格 worker 侧每轮开头 `_inject_pending_messages()` 把未读消息拼成 "You have new messages" 注进对话；in-process 队友则由 `_run_background` 把邮箱消息拼成下一次 `run_to_completion` 的 prompt。
- 广播（`to="*"`）逐个写入成员与 lead 的收件箱并唤醒窗格。

### 3.6 与其它概念的交叉

- team **不属于** session：团队成员与配置在主目录，生命周期可以跨越 lead 的会话（`/clear` 只换 session，不删团队；只有 `TeamDelete` 或 TUI 退出清理才会删）。
- team 与 trace：删团队时会 `trace_manager.remove(member.agent_id)`，即 trace 节点随团队回收。
- team 与 usage：`TeammateProgress.token_count` 是唯一按队员聚合的用量字段。

---

## 4. trace

### 4.1 定义

`trace` 是**运行时**的 agent 调用树，用来回答「这个任务一共起了哪些 agent、谁是谁的子节点、各自花了多少 token」。它不做持久化，进程退出即消失。

代码位置：`cbwcode/agents/trace.py`。

### 4.2 数据结构

`TraceNode`：

| 字段 | 说明 |
| --- | --- |
| `agent_id` | 12 位 hex；创建后会被写回子 agent 的 `agent_id` |
| `parent_id` | 父 agent 的 `agent_id`，根节点为 `None` |
| `trace_id` | 同一次任务链共享的标识 |
| `agent_type` | 来自 agent 定义：内置 `Explore` / `Plan` / `general-purpose` / `Verification`，或代码合成的 `fork` / `teammate` / `worktree-agent` |
| `input_tokens` / `output_tokens` | 子 agent 结束时写入 |
| `tool_call_count` | 字段存在，但**代码中没有写入点**（**待确认**是否为未完成功能） |
| `start_time` / `end_time` | `time.monotonic()` |
| `status` | `running` / `completed` / `failed` |

`TraceManager`：`_nodes: dict[agent_id, TraceNode]`，方法 `create` / `update` / `complete` / `get` / `get_tree(trace_id)` / `remove` / `complete_all_running` / `get_total_tokens(trace_id)`。

### 4.3 trace_id 的继承规则

- 根 agent 创建子节点时：`trace_id = parent.trace_id or parent.agent_id`。即第一个子 agent 会把父的 `agent_id` 作为整棵树的 trace_id。
- 显式传 `trace_id` 时使用传入值。
- 由此得到的性质：同一棵树的节点 `trace_id` 相同，但根节点自身可能还没被登记进 `_nodes`（lead 的 `agent_id` 由 `Agent.__init__` 生成，`TraceManager.create` 只为子节点建节点）。

### 4.4 写入点

全部集中在 `tools/agent_tool.py` 的三条路径：

| 路径 | create | update(tokens) | complete |
| --- | --- | --- | --- |
| 普通子 agent（同步） | 有 | 有 | 有（`completed` / 失败时 `failed`） |
| worktree 隔离子 agent | 有 | 有 | 有 |
| 团队 teammate（含 in-process 与窗格） | 有 | **无** | **无** |
| fork 子 agent（后台） | 有（走普通路径） | 无（后台由 `TaskManager` 跑，不回写） | 无 |

由此产生的实际表现：teammate 与 fork 的节点会一直停留在 `running`、tokens 为 0，直到团队被删除或进程退出。

### 4.5 读取点

- `/trace`（别名 `/tree`）命令：`commands/handlers/trace.py`，只在 TUI 中注册（`app.py::_select_provider` 里 `create_trace_command(self.trace_manager, self.agent.agent_id)`）。
- 渲染规则：按 `parent_id` 建树；`parent_id` 不在 `_nodes` 中的节点视为根；每行显示状态图标、`agent_id` 前 8 位、`agent_type`、状态、耗时、`↑input ↓output`；末尾汇总节点数与总量。
- Remote 模式没有注册 `/trace`。

### 4.6 与 team / session 的关系

- 与 team：teammate 的节点在 lead 进程里创建，因此只在 lead 的 `/trace` 可见；被删团队时对应节点一并移除。
- 与 session：无结构关联。trace 不写入 jsonl，恢复会话不会恢复 trace。
- 与 usage：`TraceNode.input_tokens` / `output_tokens` 是子 agent 的**累计**值快照，只在子 agent 结束那一刻写入一次。

---

## 5. usage

### 5.1 三种口径

「usage」在代码里不是一个类，而是三层不同粒度的计数：

| 层 | 载体 | 语义 | 来源 |
| --- | --- | --- | --- |
| 单次 API 用量 | `StreamEnd(input_tokens, output_tokens, cache_read, cache_creation)` | 这一次请求的实际计费量 | `client.py` 三个实现的流末尾 |
| 会话累计 | `Agent.total_input_tokens` / `total_output_tokens` | 本 agent 至今所有请求的累加 | `Agent.run` 每轮 `+=` |
| 上下文锚点 | `ConversationManager.baseline_tokens` / `anchor_count` | 上一次真实 prompt 大小 + 当时的消息数 | `record_usage_anchor` |

### 5.2 单次用量的来源细节

- Anthropic：`final.usage.input_tokens` / `output_tokens` / `cache_read_input_tokens` / `cache_creation_input_tokens`。对 MiniMax 等兼容 provider 的 `message_delta.usage` 做降级读取（`message_start` 报 0 时用 delta 值）。
- OpenAI Responses：`input_tokens` **包含**缓存 token，因此代码返回 `max(input_tokens - cache_read, 0)`，并固定 `cache_creation = 0`。
- OpenAI 兼容（Chat Completions）：`prompt_tokens - cached_tokens`，`cache_creation = 0`；多数 provider 不上报 `cached_tokens`，此时 `cache_read` 为 0。

即三种实现都保证 `input + cache_read` 可加，便于统一估算。

### 5.3 上下文锚点

`record_usage_anchor(input, output, cache_read, cache_creation)`：

```
baseline_tokens = input + cache_read + cache_creation + output
anchor_count    = len(history)
```

`current_tokens()` = 有锚点时 `baseline_tokens + 估算(history[anchor_count:])`，无锚点时对全量历史估算（字符数 / 3.5）。压缩成功（`replace_history`）会把锚点清零。

这个值**只**用于压缩阈值判断，不对外展示。

### 5.4 归集到各实体的展示口径

| 实体字段 | 写入时机 | 口径 |
| --- | --- | --- |
| `SessionMeta.total_tokens` | TUI 每个 `LoopComplete` | `agent.total_input + total_output`（累计） |
| `BackgroundTask.progress.input_tokens/output_tokens` | 后台任务结束的 `finally` | `agent.total_*`（累计） |
| `TraceNode.input_tokens/output_tokens` | 子 agent 结束时 | `sub_agent.total_*`（累计） |
| `TeammateProgress.token_count` | 每次 `usage` 事件回调 | `input + output`（累计，覆盖写） |
| `TeammateTree.leader_tokens` | TUI 每 0.5s 轮询 | lead 的 `total_input + total_output` |
| `UsageEvent`（AgentEvent） | 每轮响应后 | **累计值**，不是本轮增量 |
| `-p` 的 `stream-json` `usage` 行 | 每次 `UsageEvent` | 累计值 |
| Remote `usage` 消息 | 每次 `UsageEvent` | 累计值 |

清零时机：`/clear` 显式把 `agent.total_input_tokens` / `total_output_tokens` 置 0 并新建会话；`replace_history` 只清锚点，不清累计。

### 5.5 展示口径的两个注意点

1. `/status` 的 `Token: X / context_window (pct%)` 用的是**累计 input tokens**除以 context window（`commands/handlers/status.py`），不是「当前上下文占用」。长会话里这个百分比会超过 100%，不能当作剩余空间。
2. `/compact` 的「少于 5000 无需压缩」判断同样基于累计 input（`commands/handlers/compact.py`）。

### 5.6 不落盘的用量

`cache_read` / `cache_creation` 只在 `StreamEnd` → `record_usage_anchor` 之间使用，不写入 session、不写入 trace，因此**没有可用于事后计费审计的持久化用量记录**。如需账单级统计，需要另加写入点（**待确认**是否为规划内需求）。

---

## 6. 概念 → 结构 映射速查

| 概念 | 结构 | 定义位置 | 主键 | 生命周期 |
| --- | --- | --- | --- | --- |
| session | `Session` / `SessionMeta` / `SessionRecord` | `memory/session.py` | `session_id` | 30 天（`cleanup`） |
| session（运行态） | `ConversationManager` / `Message` | `conversation.py` | 无 | 进程内 |
| task（后台） | `BackgroundTask` | `agents/task_manager.py` | 8 位 hex id | 进程内 |
| task（团队板） | `SharedTask` | `teams/shared_task.py` | 自增字符串 | 团队存续期 |
| team | `AgentTeam` | `teams/models.py` | slug 名 | 直到 `TeamDelete` |
| team 成员 | `TeammateInfo` | `teams/models.py` | `agent_id` | 随团队 |
| team 消息 | `MailboxMessage` | `teams/mailbox.py` | `request_id`（结构化消息） | 被 consume 后置 read |
| trace | `TraceNode` | `agents/trace.py` | `agent_id`，按 `trace_id` 分组 | 进程内 |
| usage（单次） | `StreamEnd` | `tools/base.py` | 无 | 一次性事件 |
| usage（累计） | `Agent.total_*` | `agent.py` | `Agent` 实例 | 进程内，`/clear` 归零 |
| usage（锚点） | `baseline_tokens` / `anchor_count` | `conversation.py` | 无 | 压缩后清零 |

---

## 7. 待确认清单

1. `TraceNode.tool_call_count` 无任何写入点，是否为未完成功能。
2. teammate 与 fork 的 trace 节点不写 tokens、不置 `completed`，是否有意（当前 `/trace` 会长期显示 running）。
3. `TaskStop` 操作 teammate 而非 task，命名与语义不一致，是否计划拆分。
4. `SessionMeta.message_count` 是否应排除 system-reminder 类注入消息。
5. `/status` 与 `/compact` 使用累计 input tokens 作为「上下文占用」，口径是否有意为之。
6. `SharedTask.status` 只有工具层枚举校验，没有状态流转约束（如 `completed` 可直接改回 `pending`），是否需要收紧。
7. `usage` 的 cache 维度不落盘，是否需要持久化用于审计。
8. `TraceManager.get_total_tokens(trace_id)` 与 `complete_all_running(parent_id)` 在生产代码中未被调用（前者只有测试引用），是否为预留接口。
9. `ProgressInfo.tool_call_count` 与 `TraceNode.tool_call_count` 同名且同样没有写入点，是否应统一由工具执行路径累加。
10. `teams/transcript.py` 的 `save_transcript` / `load_transcript` 在生产代码中无调用点，队友会话快照能力是否尚未接入。
