# CBWCode 前端接收数据文档（Remote Web UI）

> 代码基线：`abf0ac2`
> 整理日期：2026-12-22
> 读者：维护 Remote Web UI 的前端开发者
> 数据来源：`ws://<host>:18888/ws`。接口清单与启动方式见 [backend-api.md](computer:///workspace/Claude-code-a9betk4z/docs/backend-api.md)。

本文只描述**后端下发给前端的数据**，以及这些数据出现的时机。所有结构以 `remote.py` 中实际 `json.dumps` 的内容为准；示例中的具体文本、ID、数值均为示意。

---

## 1. 数据通道与通用结构

### 1.1 连接

```js
const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
const ws = new WebSocket(proto + '//' + location.host + '/ws');
```

- 只使用文本帧，内容是单个 JSON 对象。
- 统一信封：

```json
{
  "type": "stream_text",
  "data": { "text": "..." }
}
```

- `data` 一定存在；无负载时为 `null`。
- 没有消息序号、没有时间戳、没有请求 ID；只有 `permission_request` 带业务 ID。
- 服务端会把同一条消息广播给所有连接，多标签页会同时收到。
- 连接建立后不会收到历史消息回放。

### 1.2 连接与重连时会发生什么

1. 连接建立，服务端把该连接加入连接池。
2. 服务端广播 `connected`。
3. 服务端广播 `commands`。
4. 之后进入事件流。

前端每 3 秒自动重连一次（[web_content.py](file:///workspace/Claude-code-a9betk4z/cbwcode/web_content.py#L267-L271)）。重连只恢复连接，不恢复对话，也不会重发之前的消息。

每当有新客户端接入，所有已有客户端都会再次收到 `connected` 和 `commands`；前端用 `connectedOnce` 只展示一次会话信息（[web_content.py](file:///workspace/Claude-code-a9betk4z/cbwcode/web_content.py#L281-L292)）。

---

## 2. 消息类型总表

| `type` | `data` | 一句话说明 |
| --- | --- | --- |
| `connected` | `{session, cwd}` | 连接建立，返回会话与工作目录 |
| `commands` | `[{name, description}]` | 可用的斜杠命令列表 |
| `stream_text` | `{text}` | 助手正文增量（流式） |
| `thinking_text` | `{text}` | 思考过程增量（流式） |
| `stream_end` | `{text}` | 当前这段助手文本结束，附带累计文本 |
| `tool_use` | `{toolId, toolName, args}` | 模型发起工具调用 |
| `tool_result` | `{toolId, toolName, output, isError, elapsed}` | 工具执行完成 |
| `permission_request` | `{id, toolName, description}` | 需要用户确认权限 |
| `turn_complete` | `{turn}` | 含工具调用的一轮结束 |
| `loop_complete` | `{totalTurns, elapsed}` | 整个任务结束 |
| `usage` | `{inputTokens, outputTokens}` | 累计 token 用量 |
| `system` | `{message}` | 系统/命令/Hook 提示 |
| `error` | `{message}` | 错误文本 |
| `compact` | `{message}` | 上下文压缩提示 |
| `retry` | `{reason, waitMs}` | 重试提示 |
| `clear` | `null` | 清空对话 |
| `command_done` | `null` | 斜杠命令处理结束 |
| `pong` | `null` | 对 `ping` 的响应 |

---

## 3. 逐条说明

### 3.1 `connected`

**时机**：每个 WebSocket 连接建立后立即广播（包括老连接也会再收到）。

**结构**：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `session` | string | 服务端进程启动时生成的会话 ID，格式形如 `session_20261222_174300_a1b2` |
| `cwd` | string | 服务端进程的工作目录（`os.getcwd()`），不是浏览器所在机器 |

```json
{
  "type": "connected",
  "data": {
    "session": "session_20261222_174300_a1b2",
    "cwd": "/home/user/project"
  }
}
```

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L169-L176)、[memory/session.py](file:///workspace/Claude-code-a9betk4z/cbwcode/memory/session.py#L390-L393)

### 3.2 `commands`

**时机**：连接建立后紧接 `connected` 广播。

**结构**：数组，每项：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `name` | string | 命令名，不含 `/`，如 `clear` |
| `description` | string | 命令描述，可能是中文 |

```json
{
  "type": "commands",
  "data": [
    { "name": "help", "description": "显示帮助信息" },
    { "name": "compact", "description": "压缩上下文" },
    { "name": "clear", "description": "清空当前对话" }
  ]
}
```

- 只包含未标记 `hidden` 的命令。
- 顺序是注册顺序，不是字母序；前端不要依赖排序。
- 代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L178-L182)、[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L733-L741)

### 3.3 `stream_text`

**时机**：模型流式输出正文时，每个文本增量一条。可能连续很多条，也可能一轮里完全没有。

**结构**：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `text` | string | 本次新增的文本片段，不是累计值 |

```json
{ "type": "stream_text", "data": { "text": "我先看一下" } }
```

前端应把同一段的所有 `text` 依次拼接。拼接结束的边界由 `stream_end` 或 `loop_complete` 标记；如果中途出错，可能只有 `error`，不会有 `stream_end`。

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L423-L428)、事件源 [agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L183-L195)

### 3.4 `thinking_text`

**时机**：模型开启 thinking 并输出思考内容时，按增量下发。与正文是两条独立通道。

**结构**：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `text` | string | 本次新增的思考片段，同样需要拼接 |

```json
{ "type": "thinking_text", "data": { "text": "用户想要我检查这个错误..." } }
```

前端已有实现把思考放进可折叠块，并在收到后续 `stream_text` 时把标题从「Thinking...」改为「Thought」（[web_content.py](file:///workspace/Claude-code-a9betk4z/cbwcode/web_content.py#L318-L346)）。

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L430-L434)

### 3.5 `stream_end`

**时机**：当前这段助手文本需要收尾时。具体触发点只有三个：

- 收到本轮的 `tool_result`；
- 收到 `turn_complete`；
- 收到 `loop_complete`。

并且**只有文本缓冲非空时才发送**。

**结构**：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `text` | string | 自上次 flush 以来累计的助手文本（不是增量） |

```json
{ "type": "stream_end", "data": { "text": "我先看一下这个文件。" } }
```

注意：

- `stream_end.text` 是累计文本，但前端现有实现用自己的 `currentStreamText` 重新渲染，并未使用这个字段（[web_content.py](file:///workspace/Claude-code-a9betk4z/cbwcode/web_content.py#L332-L338)）。
- 如果本轮只有思考、没有正文，不会发 `stream_end`。
- 当本轮工具全部需要人工确认时，`permission_request` 会先于 `stream_end` 到达（因为权限请求不触发 flush），见 4.3。

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L446-L453)、[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L478-L504)

### 3.6 `tool_use`

**时机**：模型输出完一个工具调用的完整参数时，在 LLM 流式响应过程中立即下发。它可能出现在正文片段之间。

**结构**：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `toolId` | string | 模型生成的工具调用 ID，用于和 `tool_result` 配对 |
| `toolName` | string | 工具名，如 `ReadFile`、`Bash`、`WriteFile`、`mcp_<server>_<tool>` |
| `args` | object | 模型给出的参数，键随工具而变 |

```json
{
  "type": "tool_use",
  "data": {
    "toolId": "toolu_01ABC",
    "toolName": "ReadFile",
    "args": { "file_path": "/home/user/project/app.py", "offset": 0, "limit": 2000 }
  }
}
```

参数示例（均来自工具定义）：

- `Bash`：`{"command": "ls -la", "timeout": 120}`
- `ReadFile`：`{"file_path": "...", "offset": 0, "limit": 2000}`
- `WriteFile`：`{"file_path": "...", "content": "..."}`
- `EditFile`：`{"file_path": "...", "old_string": "...", "new_string": "..."}`

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L436-L444)、事件源 [agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L200-L210)

### 3.7 `tool_result`

**时机**：

- 对于不需要人工确认的工具：**LLM 流式响应结束后**才统一下发，不是工具一执行完就发（[agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L693-L714)）。
- 对于需要人工确认的工具：在用户回复并执行完成后下发（[agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L716-L746)）。

**结构**：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `toolId` | string | 对应 `tool_use.toolId` |
| `toolName` | string | 工具名 |
| `output` | string | 工具原始输出，未做前端截断；可能很大 |
| `isError` | boolean | 是否失败 |
| `elapsed` | number | 从进入工具执行流程到结束的秒数；需要权限确认时包含等待用户回复的时间 |

```json
{
  "type": "tool_result",
  "data": {
    "toolId": "toolu_01ABC",
    "toolName": "ReadFile",
    "output": "1\timport os\n2\t...",
    "isError": false,
    "elapsed": 0.031
  }
}
```

错误时的 `output` 是错误文本，例如：

- 权限拒绝：`Permission denied: <reason>`
- 用户拒绝：`The user rejected this tool use. Nothing was changed ...`
- 参数错误：`Parameter validation error: ...`
- 执行异常：`Tool execution error: ...`

注意：并行工具的结果按提交顺序下发；内部异常兜底时可能出现 `toolId`、`toolName` 都是空字符串的 `tool_result`（[agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L270-L286)），前端需要容忍这种情况。

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L446-L463)

### 3.8 `permission_request`

**时机**：工具权限检查结果为 `ask` 时。remote 模式固定 `DEFAULT` 权限模式，读类工具默认放行；写文件和命令类工具在未命中放行规则时通常会触发（[permissions/modes.py](file:///workspace/Claude-code-a9betk4z/cbwcode/permissions/modes.py#L20-L25)）。

**结构**：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `id` | string | 权限请求 ID，格式 `perm_<纳秒时间戳>`，回复时必须带回 |
| `toolName` | string | 待执行工具名 |
| `description` | string | 人类可读描述；通常为命令文本或文件路径，取不到标准字段时为参数摘要 |

```json
{
  "type": "permission_request",
  "data": {
    "id": "perm_1766389200123456789",
    "toolName": "Bash",
    "description": "rm -rf build"
  }
}
```

**前端必须回复**：

```json
{ "type": "permission_response", "data": { "id": "perm_1766389200123456789", "response": "allow" } }
```

`response` 取值：`allow`、`deny`、`allowAlways`。

重要限制：

- 服务端没有超时，`Agent` 会一直等这个 Future（[agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L943-L953)）。
- 页面关闭或忘记回复，本次任务会永久卡住，后续消息全部被丢弃，只能重启服务。
- 回复未知 `id` 会被静默忽略，不会报错。

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L465-L476)、[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L711-L727)

### 3.9 `turn_complete`

**时机**：一轮中包含工具调用，且该轮工具结果全部下发后。**纯文本回答不会发 `turn_complete`**，直接进入 `loop_complete`。

**结构**：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `turn` | number | 当前任务内的轮次，从 1 开始；每个新的用户消息重新从 1 计数 |

```json
{ "type": "turn_complete", "data": { "turn": 1 } }
```

前端现有实现收到它时不做任何事（[web_content.py](file:///workspace/Claude-code-a9betk4z/cbwcode/web_content.py#L370-L371)），结束状态以 `loop_complete` 为准。

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L478-L488)、[agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L767-L777)

### 3.10 `loop_complete`

**时机**：整个任务结束。正常情况下是模型给出最终回答；`agent.py` 还有一条「本轮调用 `ExitPlanMode` 则提前结束」的分支，但 remote 模式没有注册 `ExitPlanMode` 工具，实际不会走到。

**结构**：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `totalTurns` | number | 本次任务总共执行的轮数 |
| `elapsed` | number | 从服务端开始处理这条用户消息到现在的秒数，包含等待权限确认的时间 |

```json
{ "type": "loop_complete", "data": { "totalTurns": 2, "elapsed": 4.82 } }
```

前端现有实现用它添加「Done in X s」并解除输入禁用（[web_content.py](file:///workspace/Claude-code-a9betk4z/cbwcode/web_content.py#L373-L388)）。

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L490-L504)

### 3.11 `usage`

**时机**：每轮 LLM 响应结束后、工具结果下发之前。

**结构**：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `inputTokens` | number | Agent 累计输入 token |
| `outputTokens` | number | Agent 累计输出 token |

```json
{ "type": "usage", "data": { "inputTokens": 18432, "outputTokens": 512 } }
```

注意：

- 这是 **Agent 实例的累计值**，不是单轮值，也不是当前上下文占用。
- `/clear` 不会重置 Agent，累计值继续增长；只有重启服务才归零。
- 每轮都会发，值可能不变或增加。

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L506-L513)、[agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L595-L600)

### 3.12 `system`

**时机**：以下情况：

- 斜杠命令的文本输出（`/help`、`/status`、`/permission` 等）；
- 命令缺少参数时的提示；
- 不支持的 UI 命令提示；
- Hook 执行通知。

**结构**：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `message` | string | 文本，可能包含换行 |

```json
{ "type": "system", "data": { "message": "可用命令：\n  /help ..." } }
```

Hook 通知的固定格式为：

```text
Hook [<hook_id>] ok: <output>
Hook [<hook_id>] error: <output>
```

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L536-L543)、[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L579-L618)

### 3.13 `error`

**时机**：Agent 运行异常、斜杠命令异常、压缩失败等。

**结构**：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `message` | string | 自由文本错误信息，没有错误码 |

```json
{ "type": "error", "data": { "message": "Unknown command: /foo — type /help to see available commands" } }
```

注意：工具执行失败**不会**产生 `error`，而是 `tool_result.isError = true`。另外 `error` 不一定是终止信号：自动压缩失败时会先发 `error`，然后本轮继续向模型发请求（[agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L553-L570)）。前端现有实现收到 `error` 就解除「发送中」，这种情况下可能过早解锁输入框。

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L515-L519)、[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L550-L555)

### 3.14 `compact`

**时机**：一轮开始前触发自动上下文压缩时，先于该轮的 `stream_text`。

**结构**：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `message` | string | 压缩结果提示，当前实现为中文，如 `上下文已压缩（压缩前 123,456 tokens）` |

```json
{ "type": "compact", "data": { "message": "上下文已压缩（压缩前 123,456 tokens）" } }
```

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L521-L525)、[agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L542-L558)

### 3.15 `retry`

**时机**：模型因 `max_tokens` 触发输出上限升级或恢复重试。

**结构**：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `reason` | string | 例如 `max_tokens escalation`、`max_tokens recovery 1/3` |
| `waitMs` | number | 等待毫秒数；当前构造 `RetryEvent` 时未传 `wait`，恒为 `0` |

```json
{ "type": "retry", "data": { "reason": "max_tokens escalation", "waitMs": 0 } }
```

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L527-L534)、[agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L607-L633)

### 3.16 `clear`

**时机**：执行 `/clear` 后。

**结构**：`data` 为 `null`。

```json
{ "type": "clear", "data": null }
```

前端收到后应清空消息区。注意服务端只重建了对话对象并清理了激活的 Skill，`session` ID 不变，token 累计值也不重置。

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L600-L618)

### 3.17 `command_done`

**时机**：斜杠命令处理结束（未知命令、缺参数、LOCAL 命令、LOCAL_UI 命令）。

**结构**：`data` 为 `null`。

```json
{ "type": "command_done", "data": null }
```

这是前端解除「发送中」状态的主要信号。以下情况**不会**发送：

- 命令名为空（只输入 `/`）；
- `PROMPT` 类型命令成功执行。

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L564-L630)

### 3.18 `pong`

**时机**：收到客户端 `ping` 后，广播给所有连接。

**结构**：`data` 为 `null`。

代码：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L207-L209)

---

## 4. 时序与流式事件

### 4.1 纯文本回答

```text
stream_text
stream_text
...
usage
stream_end
loop_complete
```

说明：

- 没有 `turn_complete`。
- `loop_complete` 是唯一的结束信号。
- `stream_end` 在 `loop_complete` 之前发出，前提是这段有文本。

### 4.2 含工具调用的一轮

```text
stream_text*        （可选的说明文字）
tool_use
usage
stream_end          （如果前面有文本）
tool_result
turn_complete
stream_text*        （下一轮）
...
loop_complete
```

说明：

- `tool_use` 在 LLM 还在流式输出时就可能到达。
- `tool_result` 要等整个 LLM 流结束后才统一发出。
- 一轮有多个并行工具时，会连续多条 `tool_result`，然后才 `turn_complete`。

### 4.3 需要权限确认

仅有需要确认的工具时：

```text
stream_text*
tool_use
usage
permission_request
    （等待前端 permission_response）
tool_result
stream_end
turn_complete
...
loop_complete
```

注意此时 `stream_end` 在 `permission_request` 之后，因为权限请求不触发文本 flush。前端会让上一段文本保持「流式中」的闪烁光标，直到 `stream_end` 到达。

如果同一轮里既有自动执行的工具、又有需要确认的工具：

```text
stream_text*
tool_use*
usage
stream_end
tool_result*        （自动执行的工具）
permission_request
    （等待回复）
tool_result         （需确认的工具）
turn_complete
```

### 4.4 压缩与重试

- 压缩发生在轮次开始：`compact` → `stream_text*` → ...
- 重试发生在该轮响应结束后：`stream_text*` → `usage` → `retry` → 下一轮 `stream_text*`。
- 这两种情况都不会 flush 文本缓冲，也不会发送 `stream_end` 来分隔；重试前后的正文会拼进同一个文本块，直到最终 `stream_end` / `loop_complete`。

### 4.5 完整示例（NDJSON）

纯文本任务：

```json
{"type":"connected","data":{"session":"session_20261222_174300_a1b2","cwd":"/home/user/project"}}
{"type":"commands","data":[{"name":"help","description":"显示帮助信息"},{"name":"clear","description":"清空当前对话"}]}
{"type":"stream_text","data":{"text":"这个报错是因为"}}
{"type":"stream_text","data":{"text":"依赖版本不匹配。"}}
{"type":"usage","data":{"inputTokens":1200,"outputTokens":48}}
{"type":"stream_end","data":{"text":"这个报错是因为依赖版本不匹配。"}}
{"type":"loop_complete","data":{"totalTurns":1,"elapsed":2.31}}
```

带工具与权限确认：

```json
{"type":"stream_text","data":{"text":"我先读取配置文件。"}}
{"type":"tool_use","data":{"toolId":"toolu_01A","toolName":"ReadFile","args":{"file_path":"/home/user/project/config.yaml","offset":0,"limit":2000}}}
{"type":"usage","data":{"inputTokens":1500,"outputTokens":72}}
{"type":"stream_end","data":{"text":"我先读取配置文件。"}}
{"type":"tool_result","data":{"toolId":"toolu_01A","toolName":"ReadFile","output":"1\tproviders:\n2\t  - name: ...","isError":false,"elapsed":0.012}}
{"type":"turn_complete","data":{"turn":1}}
{"type":"stream_text","data":{"text":"配置里缺少 api_key，我来补上。"}}
{"type":"tool_use","data":{"toolId":"toolu_01B","toolName":"WriteFile","args":{"file_path":"/home/user/project/config.yaml","content":"providers:\n  - name: ..."}}}
{"type":"usage","data":{"inputTokens":2100,"outputTokens":120}}
{"type":"permission_request","data":{"id":"perm_1766389200123456789","toolName":"WriteFile","description":"/home/user/project/config.yaml"}}
{"type":"tool_result","data":{"toolId":"toolu_01B","toolName":"WriteFile","output":"Successfully wrote to /home/user/project/config.yaml","isError":false,"elapsed":0.004}}
{"type":"stream_end","data":{"text":"配置里缺少 api_key，我来补上。"}}
{"type":"turn_complete","data":{"turn":2}}
{"type":"stream_text","data":{"text":"已经补好了。"}}
{"type":"usage","data":{"inputTokens":2300,"outputTokens":160}}
{"type":"stream_end","data":{"text":"已经补好了。"}}
{"type":"loop_complete","data":{"totalTurns":3,"elapsed":9.74}}
```

> 上面的 `tool_result.output`、`elapsed` 等只是示意值，实际内容由工具返回。

---

## 5. 字段语义与单位

| 字段 | 单位/语义 | 注意事项 |
| --- | --- | --- |
| `loop_complete.elapsed` | 秒（浮点） | 从服务端处理该用户消息开始计时，含权限等待 |
| `tool_result.elapsed` | 秒（浮点） | 单个工具从进入执行流程到结束；需要权限确认时含等待用户回复的时间 |
| `retry.waitMs` | 毫秒（整数） | 当前恒为 0 |
| `usage.inputTokens` / `outputTokens` | token 数 | Agent 进程内累计值，`/clear` 不重置 |
| `turn_complete.turn` | 轮次 | 每条用户消息从 1 开始 |
| `loop_complete.totalTurns` | 轮次总数 | 等于该任务实际执行的迭代次数 |
| `tool_result.output` | 字符串 | 原始输出，未按前端展示长度截断 |
| `permission_request.id` | 字符串 | 仅用于回复，不是全局消息序号 |

---

## 6. 前端已实现、后端未下发的类型

以下类型在前端 `handleMessage` 中有分支，但当前后端**不会发送**，属于前端预留或历史遗留：

| 类型 | 前端行为 | 后端情况 |
| --- | --- | --- |
| `ask_user` | 渲染选择题弹窗 | `remote.py` 没有发送逻辑；remote 模式也未注册 `AskUserQuestion` 工具 |
| `replay_user` | 渲染用户历史消息 | 没有发送逻辑，也没有历史回放接口 |
| `replay_assistant` | 渲染助手历史消息 | 同上 |

同时，前端发送的 `ask_user_response` 在服务端没有任何处理分支，会被忽略（[web_content.py](file:///workspace/Claude-code-a9betk4z/cbwcode/web_content.py#L647-L668)、[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L185-L209)）。

这些是否属于未完成功能，**待确认**。

---

## 7. 待确认清单

1. `ask_user` / `ask_user_response` / `replay_user` / `replay_assistant` 的完整交互是否会实现，当前后端未打通。
2. `stream_end` 在「仅需确认工具」场景下晚于 `permission_request`，是否符合前端预期。
3. `usage` 为进程级累计值，`/clear` 不重置是否符合产品预期。
4. `tool_result` 在内部异常兜底时可能出现空 `toolId` / `toolName`，前端目前按 `_` 作为 key，需要确认是否要特殊处理。
5. `system` 与 `command_done` 的先后顺序不保证（`add_system_message` 走异步任务），前端不应依赖严格顺序。
6. `retry.waitMs` 恒为 0，是否需要后续补齐真实等待时间。
7. `error` 可能不是终止信号（自动压缩失败后本轮仍继续），前端收到 `error` 即解除发送中是否要调整。
8. 多客户端同时连接时，所有消息广播给所有人，且共享同一会话；是否需要按客户端隔离属于产品决策，当前代码未做。
