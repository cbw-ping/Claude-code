# CBWCode 后端接口文档（HTTP / WebSocket）

> 代码基线：`abf0ac2`（Initial commit: CBWCode terminal AI coding assistant）
> 整理日期：2026-12-22
> 说明：本文只记录代码中实际存在的接口。没有实现、只有前端占位的部分统一标注为「待确认」。

## 1. 范围与启动方式

### 1.1 哪些模式提供网络接口

- 只有 `--remote` 模式会启动 HTTP + WebSocket 服务，入口是 `RemoteServer.run()`。
- 默认交互式 TUI（不带 `--remote`）不监听任何端口。
- `-p` 非交互模式只往 stdout 输出文本或 NDJSON，不提供 HTTP/WebSocket 接口，不在本文范围内。
- 代码位置：[__main__.py](file:///workspace/Claude-code-a9betk4z/cbwcode/__main__.py#L79-L95)、[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L118-L137)

### 1.2 启动命令

```bash
cbwcode --remote
# 等价写法
python -m cbwcode --remote
```

- 命令行参数解析见 [__main__.py](file:///workspace/Claude-code-a9betk4z/cbwcode/__main__.py#L35-L60)。
- `-p` 的优先级高于 `--remote`：同时传入时只执行 `-p`，不会启动服务器（[__main__.py](file:///workspace/Claude-code-a9betk4z/cbwcode/__main__.py#L79-L95)）。
- 监听地址和端口写死在 `RemoteServer` 的构造默认值中：`0.0.0.0:18888`。CLI 没有提供修改 host/port 的参数（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L65-L83)）。
- 启动成功后终端只打印一行 `Remote UI: http://localhost:18888`（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L118-L137)）。

### 1.3 配置加载与启动期行为

`load_config()` 实际按以下位置查找并合并配置（[config.py](file:///workspace/Claude-code-a9betk4z/cbwcode/config.py#L246-L275)）：

1. `~/.cbwcode/config.yaml`
2. `<当前工作目录>/.cbwcode/config.yaml`
3. `<当前工作目录>/.cbwcode/config.local.yaml`

三者按顺序叠加：普通字段由后者覆盖，`mcp_servers` 按 `name` 合并，`hooks` 追加。合并规则见 [config.py](file:///workspace/Claude-code-a9betk4z/cbwcode/config.py#L211-L243)。若一个文件都不存在，直接报错退出。

> 注意：README 中写的「在项目根目录创建 `config.yaml`」与代码实际查找路径不一致，当前代码不会读取仓库根目录的 `config.yaml`。此差异已记录在 [第 7 节](#7-已知差异与待确认)。

启动期关键行为：

| 行为 | 实际表现 | 代码位置 |
| --- | --- | --- |
| Provider 选择 | 固定使用 `providers[0]`，不支持切换 | [remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L220-L224) |
| 权限模式 | 强制 `PermissionMode.DEFAULT`，`--mode` 和配置文件里的 `permission_mode` 在 remote 模式下不生效 | [remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L226-L236) |
| 工作目录 | `os.getcwd()`，同时作为路径沙箱根目录 | [remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L222-L235) |
| 会话 | 进程启动时创建一个 session，所有连接共享该 session | [remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L238-L243) |
| MCP | 若配置了 `mcp_servers`，启动时逐个连接并注册为 `mcp_<server>_<tool>` 工具（单下划线） | [remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L351-L384)、[mcp/tool_wrapper.py](file:///workspace/Claude-code-a9betk4z/cbwcode/mcp/tool_wrapper.py#L71-L86) |
| 工具集 | 默认文件/命令工具 + `ToolSearch` + `LoadSkill` + `Agent` + `TeamCreate` + `TeamDelete` + `TaskStop` + `SyntheticOutput`；注意 **没有注册 `AskUserQuestion`** | [remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L248-L324)、[tools/__init__.py](file:///workspace/Claude-code-a9betk4z/cbwcode/tools/__init__.py#L137-L154) |
| 配置错误 | `ConfigError` 输出到 stderr 并 `exit(1)` | [__main__.py](file:///workspace/Claude-code-a9betk4z/cbwcode/__main__.py#L62-L66) |
| Hook 配置错误 | 输出到 stderr 并 `exit(1)` | [__main__.py](file:///workspace/Claude-code-a9betk4z/cbwcode/__main__.py#L71-L77) |
| 端口被占用等启动异常 | 代码没有捕获，异常直接抛到 `asyncio.run()`，进程退出并打印 traceback | [remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L118-L137) |

### 1.4 鉴权与传输安全

- 没有鉴权、没有 Token、没有 Origin 校验。
- 默认监听 `0.0.0.0`，同一网络内可直接访问。
- 服务端本身只支持明文 `ws://`；`wss://` 需要自行在前面加反向代理。
- 路径沙箱只限制文件类工具的路径，不等于网络隔离。

因此不要直接暴露到公网。

---

## 2. HTTP 接口

服务端在 WebSocket 升级之前拦截普通 HTTP 请求，只有三个分支（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L143-L159)）：

| 方法与路径 | 返回 | 说明 |
| --- | --- | --- |
| 任意方法 `/` | `200 OK`，`Content-Type: text/html; charset=utf-8`，body 为内置单页 HTML | 代码只判断 path，不判断请求方法，也没有对 HEAD/OPTIONS 做特殊处理 |
| `GET /ws`（带 Upgrade） | `101 Switching Protocols` | WebSocket 端点，详见第 3 节 |
| 其他路径 | `404 Not Found`，body 为 `404 Not Found` | 包括 `/ws` 带查询串的情况，见下 |

补充说明：

- 代码只显式设置了 `/` 的 `Content-Type`，其余响应头由 `websockets` 库补充，代码未控制。
- 没有静态资源路由，HTML 引用的 `marked` 来自 CDN（`cdn.jsdelivr.net`），离线环境下 Markdown 渲染会退化为纯文本（[web_content.py](file:///workspace/Claude-code-a9betk4z/cbwcode/web_content.py#L213-L245)）。
- 路径匹配是精确比较 `request.path == "/ws"`，所以 `/ws?x=1` 会被判为 404（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L156-L159)）。
- 没有 CORS 头；浏览器从其他源直接调 HTTP 接口会受同源策略限制。

示例：

```bash
curl -i http://127.0.0.1:18888/
curl -i http://127.0.0.1:18888/not-exist
```

---

## 3. WebSocket 接口

### 3.1 地址与握手

- 地址：`ws://<host>:18888/ws`
- 前端根据页面协议自动选 `ws:` / `wss:`（[web_content.py](file:///workspace/Claude-code-a9betk4z/cbwcode/web_content.py#L251-L255)）。
- 入站消息大小上限：`4 * 1024 * 1024` 字节（4MB），由 `websockets.serve(max_size=...)` 设置（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L129-L135)）。该限制只作用于客户端发往服务端的消息。

### 3.2 帧格式与通用约定

- 只使用文本帧，内容为单个 JSON 对象。
- 统一信封：

```json
{ "type": "<消息类型>", "data": <对象或 null> }
```

- 服务端发出的消息一定包含 `data` 字段，没有负载时为 `null`。
- 客户端发来的消息 `data` 可省略，服务端默认按 `{}` 处理（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L185-L192)）。
- 没有请求 ID、没有序号、没有 ACK；服务端只对 `ping` 回 `pong`，其他入站消息没有直接回执，只能通过后续事件观察结果。
- 服务端向**所有**已连接客户端广播同一条消息，不做单播；多标签页会同时收到（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L743-L758)）。

### 3.3 连接建立后的首批消息

每个新连接加入连接池后，服务端立即广播两条消息（注意是广播，老客户端也会再收到一次）：

1. `connected`
2. `commands`

随后进入收消息循环。服务端**不回放历史对话**，刷新页面后前端只能拿到会话 ID 和命令列表，看不到之前的消息。

代码位置：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L165-L183)

### 3.4 客户端 → 服务端消息清单

| `type` | `data` 字段 | 必填 | 作用 |
| --- | --- | --- | --- |
| `user_message` | `content: string` | 是 | 发送用户输入；以 `/` 开头时走斜杠命令通道 |
| `permission_response` | `id: string`、`response: "allow" / "deny" / "allowAlways"` | `id` 是，`response` 否（缺省按 `deny`） | 回复权限请求 |
| `cancel` | 无 | 否 | 请求停止当前正在生成的任务 |
| `ping` | 无 | 否 | 应用层保活，服务端回 `pong` |
| `ask_user_response` | `id: string`、`answers: object` | - | 前端会发送，但服务端**没有处理分支**，当前被忽略（待确认） |
| 其他任意值 | - | - | 忽略 |

#### user_message

```json
{ "type": "user_message", "data": { "content": "帮我看看这个报错" } }
```

处理流程（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L390-L417)）：

1. `content` 先 `strip()`；空串直接忽略，不返回任何消息。
2. 如果服务端当前已有任务在跑（`_streaming == true`），直接 `return`，**静默丢弃**，不返回错误。
3. 以 `/` 开头 → 交给 `_handle_slash_command`（见第 4 节）。
4. 其他内容 → 写入会话，启动 Agent，按第 3.5 节的事件流广播。

#### permission_response

```json
{ "type": "permission_response", "data": { "id": "perm_1766389200123456789", "response": "allow" } }
```

- `id` 必须与之前 `permission_request` 下发的 `id` 一致。
- 字符串到枚举的映射（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L711-L727)）：

| `response` | 实际行为 |
| --- | --- |
| `allow` | 本次放行 |
| `deny` | 本次拒绝 |
| `allowAlways` | 放行，并把规则写入本地规则文件、加入会话级放行 |
| 缺省或其他字符串 | 一律按 `deny` 处理 |

- `id` 不存在、已处理过或 Future 已完成 → 静默忽略。
- 服务端不会回 ACK；结果通过随后的 `tool_result` 体现。
- `allowAlways` 会追加规则到 `<cwd>/.cbwcode/permissions.local.yaml`，并立即加入会话放行集合（[agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L964-L972)、[permissions/rules.py](file:///workspace/Claude-code-a9betk4z/cbwcode/permissions/rules.py#L104-L111)）。

#### cancel

```json
{ "type": "cancel", "data": {} }
```

- 只做一件事：把 `_cancel_event` 置位（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L203-L205)）。
- 事件循环在收到下一个 Agent 事件时检查到置位并 `break`（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L418-L422)）。
- 不会主动取消底层 LLM 请求，也不会给前端发送「已取消」消息。
- `except asyncio.CancelledError` 分支（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L545-L549)）只在任务被外部取消时才会进入，当前 remote 代码没有主动 `task.cancel()`，因此正常使用 `cancel` 消息时不会看到 `Operation cancelled`。
- 断连时也不会自动取消正在跑的任务。

#### ping

```json
{ "type": "ping", "data": {} }
```

服务端向所有连接广播 `{ "type": "pong", "data": null }`（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L207-L209)）。前端每 10 秒发一次（[web_content.py](file:///workspace/Claude-code-a9betk4z/cbwcode/web_content.py#L257-L265)）。

### 3.5 服务端 → 客户端消息清单

| `type` | `data` 结构 | 下发时机 |
| --- | --- | --- |
| `connected` | `{ session: string, cwd: string }` | 每个新连接建立时广播 |
| `commands` | `[{ name: string, description: string }]` | 每个新连接建立时广播 |
| `stream_text` | `{ text: string }` | 模型输出文本增量 |
| `thinking_text` | `{ text: string }` | 模型输出思考增量 |
| `stream_end` | `{ text: string }` | 一段助手文本结束时（累计文本） |
| `tool_use` | `{ toolId, toolName, args }` | 模型完成一个工具调用参数时 |
| `tool_result` | `{ toolId, toolName, output, isError, elapsed }` | 工具执行完成时 |
| `permission_request` | `{ id, toolName, description }` | 工具需要人工确认时 |
| `turn_complete` | `{ turn: number }` | 含工具调用的一轮结束时 |
| `loop_complete` | `{ totalTurns: number, elapsed: number }` | 整个任务结束时 |
| `usage` | `{ inputTokens: number, outputTokens: number }` | 每轮 LLM 响应结束后 |
| `error` | `{ message: string }` | 运行异常、命令错误等 |
| `compact` | `{ message: string }` | 自动上下文压缩发生时 |
| `retry` | `{ reason: string, waitMs: number }` | max_tokens 升级/恢复重试时 |
| `system` | `{ message: string }` | 命令输出、Hook 通知等 |
| `clear` | `null` | 执行 `/clear` 后 |
| `command_done` | `null` | 斜杠命令处理结束 |
| `pong` | `null` | 收到 `ping` 后 |

各字段含义、时序和示例见配套文档 [frontend-data.md](computer:///workspace/Claude-code-a9betk4z/docs/frontend-data.md)。

#### 字段与代码位置速查

- `connected` / `commands`：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L165-L183)
- `stream_text`：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L423-L428)
- `thinking_text`：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L430-L434)
- `tool_use`：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L436-L444)
- `stream_end` + `tool_result`：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L446-L463)
- `permission_request`：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L465-L476)
- `turn_complete`：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L478-L488)
- `loop_complete`：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L490-L504)
- `usage`：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L506-L513)
- `error`：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L515-L519)、[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L550-L555)
- `compact`：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L521-L525)
- `retry`：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L527-L534)
- Hook 转成 `system`：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L536-L543)
- `clear` / `command_done`：[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L588-L618)

事件源头是 `Agent.run()` 产出的 dataclass，定义见 [agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L62-L158)。

### 3.6 消息顺序概览

纯文本回答：

```text
stream_text* → usage → stream_end → loop_complete
```

含工具调用的一轮：

```text
stream_text* → tool_use* → usage → stream_end? → tool_result* → turn_complete
```

（`stream_end?` 表示仅当本轮有文本缓冲时才发送；之后可能继续下一轮 `stream_text`，直到最终 `loop_complete`。）

需要人工确认时，`permission_request` 出现在该工具执行前；在收到 `permission_response` 之前不会产生它的 `tool_result`。完整时序与示例见 [frontend-data.md](computer:///workspace/Claude-code-a9betk4z/docs/frontend-data.md)。

---

## 4. 斜杠命令通道

`user_message` 的 `content` 以 `/` 开头时不会发给模型，而是进入命令通道（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L395-L398)、[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L564-L630)）。

### 4.1 解析规则

[parser.py](file:///workspace/Claude-code-a9betk4z/cbwcode/commands/parser.py#L7-L17)：

- 去掉首尾空白，必须以 `/` 开头。
- 第一个空格前是命令名，统一转小写；其余部分是 `args`（保留原大小写）。
- 只有 `/`（命令名为空）时，函数返回 `("", "", True)`，远端处理函数直接 `return`，**不会发送 `command_done`**，前端会一直停留在「发送中」状态（见第 7 节）。

### 4.2 分发结果

| 情况 | 服务端下发 |
| --- | --- |
| 命令不存在 | `error`（`Unknown command: /<name> — type /help to see available commands`）+ `command_done` |
| 命令需要参数但未提供（`arg_prompt` 非空） | `system`（`arg_prompt` 文本）+ `command_done` |
| `LOCAL` 命令 | 执行 handler；handler 通过 `add_system_message` 产生的 `system` 消息 + `command_done` |
| `LOCAL_UI` 且命令名 `clear` | 重建会话、清理激活的 Skill、广播 `clear` + `command_done` |
| `LOCAL_UI` 且命令名 `compact` | 该分支在 remote 中存在，但内置 `/compact` 注册类型是 `LOCAL`，实际不会走到这里（待确认是否为预留） |
| 其他 `LOCAL_UI` 命令 | `system`（`/<name> is not fully supported in remote mode.`）+ `command_done` |
| `PROMPT` 命令 | 执行 handler 注入 prompt；成功时**没有** `command_done`，异常时 `error` + `command_done` |
| handler 抛异常 | `error`（`Command error: <exc>`）+ `command_done` |

`LOCAL` handler 的 `system` 消息通过 `asyncio.ensure_future` 异步广播，代码没有在 handler 内 `await`，因此 `system` 与 `command_done` 的先后顺序不保证（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L680-L685)）。

### 4.3 内置命令类型

当前 `register_all_commands` 注册的命令（[handlers/\_\_init\_\_.py](file:///workspace/Claude-code-a9betk4z/cbwcode/commands/handlers/__init__.py#L18-L46)）：

| 命令 | 类型 | 在 remote 中的处理 |
| --- | --- | --- |
| `/help` | LOCAL | 正常，输出 `system` |
| `/compact` | LOCAL | 正常，但要求累计 input token ≥ 5000，否则返回「无需压缩」 |
| `/clear` | LOCAL_UI | 特殊处理，广播 `clear` |
| `/plan` | LOCAL_UI | 不支持，返回提示 |
| `/session` | LOCAL | 正常 |
| `/mcp` | LOCAL | 正常 |
| `/memory` | LOCAL | 正常 |
| `/permission` | LOCAL | 正常 |
| `/sandbox` | LOCAL | 正常 |
| `/rewind` | LOCAL | 正常 |
| `/status` | LOCAL | 正常 |
| `/skill` | LOCAL | 正常 |

`/compact` 的 5000 token 阈值实现在 [compact.py](file:///workspace/Claude-code-a9betk4z/cbwcode/commands/handlers/compact.py#L7-L34)，token 数取 `agent.total_input_tokens`（累计值），不是当前上下文剩余量。

---

## 5. 错误处理与异常

### 5.1 没有数字错误码

应用层**没有定义错误码**。所有业务错误统一是 `type: "error"`，`data.message` 为自由文本；前端的处理是按文本直接展示。因此调用方不能依赖稳定的错误码，只能做字符串匹配或展示。

### 5.2 常见错误场景

| 场景 | 消息类型 | `message` 内容 | 代码位置 |
| --- | --- | --- | --- |
| 未知斜杠命令 | `error` + `command_done` | `Unknown command: /<name> — type /help to see available commands` | [remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L570-L577) |
| 命令缺少参数 | `system` + `command_done` | 命令自身的 `arg_prompt` | [remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L579-L586) |
| 命令 handler 异常 | `error` + `command_done` | `Command error: <异常文本>` | [remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L588-L598) |
| 不支持的 UI 命令 | `system` + `command_done` | `/<name> is not fully supported in remote mode.` | [remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L600-L618) |
| Agent 运行异常 | `error` | `str(exc)`，同时 `log.exception` 写入日志 | [remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L550-L555) |
| 任务取消（外部取消时） | `error` | `Operation cancelled` | [remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L545-L549) |
| 上下文压缩失败 | `error` | 压缩模块返回的错误文本 | [agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L564-L565) |
| 达到最大迭代次数 | `error` | `Agent reached maximum iterations (<N>)` | [agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L471-L475) |
| 工具被权限拒绝 | `tool_result`（`isError: true`） | `Permission denied: <reason>` 或用户拒绝文案 | [agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L934-L962) |
| Hook 拒绝工具 | `tool_result`（`isError: true`） | `Hook rejected: <reason>` | [agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L920-L928) |
| 工具参数校验失败 | `tool_result`（`isError: true`） | `Parameter validation error: <...>` | [agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L974-L984) |
| 工具执行抛异常 | `tool_result`（`isError: true`） | `Tool execution error: <...>` | [agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L981-L984) |
| 未知工具名 | `tool_result`（`isError: true`） | `Error: unknown tool '<name>'` | [agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L894-L901) |

注意：remote 模式没有设置 `max_iterations`（默认 0 = 不限制），所以「最大迭代次数」错误实际不会出现。

### 5.3 HTTP 错误

| 状态码 | 触发条件 |
| --- | --- |
| `200` | 路径为 `/` |
| `404` | 路径不是 `/`、也不是 `/ws`；或 `/ws` 带查询串 |
| `101` | `/ws` 正常升级 |

没有 4xx JSON 错误体、没有 5xx 业务错误。

### 5.4 WebSocket 断开与关闭码

- 代码只捕获 `websockets.ConnectionClosed`，不做自定义关闭码或错误帧（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L211-L214)）。
- 入站消息超过 4MB 时由 `websockets` 库按协议处理，代码没有自定义提示；具体关闭码/异常类型以安装的 `websockets` 版本为准（**待确认**）。
- 入站 JSON 解析失败：静默 `continue`，连接保持（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L185-L189)）。
- 入站 JSON 是合法 JSON 但不是对象（如 `[]`、`"x"`），或 `data`/`content` 类型不符合预期时，`.get()` / `.strip()` 会抛 `AttributeError`。该异常不在内层捕获范围内，会从连接处理函数抛出；实际断开行为由 `websockets` 库决定（**待确认**）。

### 5.5 已知会「卡住」的场景

1. **权限请求无人应答**：`Agent` 在 `await future` 上无限等待，没有超时（[agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L943-L953)）。若前端在弹窗出现后关闭页面，没有代码清理 `_pending_perms` 或 Future，`_streaming` 会一直为 `true`，后续 `user_message` 全部被静默丢弃。只能重启服务。
2. **只发送 `/`**：命令名为空，服务端直接返回，不发送 `command_done`（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L564-L568)），前端会一直禁用输入框。
3. **`PROMPT` 命令成功执行**：没有 `command_done`（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L620-L630)），前端同样会停留在发送中。当前内置命令里没有 `PROMPT` 类型，暂不会触发。

---

## 6. 并发、状态与限制

| 项目 | 实际行为 |
| --- | --- |
| 会话数量 | 进程内一个 session、一个 Agent、一个 ConversationManager，所有客户端共享 |
| 并行请求 | 同一时刻只处理一个 `user_message`；期间的新消息静默丢弃 |
| 广播 | 所有出站消息发给全部连接，不区分来源 |
| 历史回放 | 不支持，新连接只能收到 `connected` 和 `commands` |
| 会话切换 | 无接口；`/clear` 只是重建会话对象，`session_id` 不变 |
| 会话持久化 | remote 模式创建了 `Session` 对象，但构造 `Agent` / `ConversationManager` 时没有传入 session，未看到把对话追加到 session 文件的逻辑（**待确认**） |
| 断线重连 | 前端每 3 秒自动重连，但服务端不做状态恢复 |
| 出站大小 | 代码未限制；`tool_result.output` 是工具的原始输出，可能很大（前端展示时截断到 5000 字符） |
| 监听范围 | 固定 `0.0.0.0:18888`，无 CLI 覆盖 |

---

## 7. 已知差异与待确认

以下均为代码与前端/README 不一致、或当前实现不完整的地方，使用前请确认：

1. **`ask_user` / `ask_user_response` 未打通（待确认）**
   前端处理 `ask_user` 并会发送 `ask_user_response`（[web_content.py](file:///workspace/Claude-code-a9betk4z/cbwcode/web_content.py#L362-L368)、[web_content.py](file:///workspace/Claude-code-a9betk4z/cbwcode/web_content.py#L647-L668)），但 `remote.py` 既不下发 `ask_user`，也没有处理 `ask_user_response` 的分支；同时 remote 模式没有注册 `AskUserQuestion` 工具。因此该交互目前不可用。

2. **`replay_user` / `replay_assistant` 未实现（待确认）**
   前端有对应渲染分支（[web_content.py](file:///workspace/Claude-code-a9betk4z/cbwcode/web_content.py#L308-L316)），但后端没有任何地方发送这两种消息，也没有历史回放接口。

3. **`cancel` 不是真正的取消**
   只置位标志并在下一个事件到达时退出转发循环，底层 LLM 请求与工具任务不会被取消，也不会回执。

4. **权限等待没有超时**
   前端断开后权限 Future 永远不完成，服务会卡在 `_streaming`，见 5.5。

5. **`retry.waitMs` 恒为 0**
   `RetryEvent.wait` 默认 `0.0`，`agent.py` 两处构造都没有传 `wait`（[agent.py](file:///workspace/Claude-code-a9betk4z/cbwcode/agent.py#L619-L632)），所以 `waitMs` 目前始终是 `0`。

6. **`/compact` 的 `LOCAL_UI` 分支不可达**
   内置 `/compact` 注册为 `LOCAL`，走 handler；`_handle_compact()` 只会在命令类型为 `LOCAL_UI` 时调用，当前注册表不会触发（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L600-L618)）。

7. **监听地址/端口不可配置**
   `RemoteServer` 支持 `addr`/`port` 参数，但 `__main__.py` 构造时没有传入，也没有对应 CLI 参数（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L65-L83)、[__main__.py](file:///workspace/Claude-code-a9betk4z/cbwcode/__main__.py#L84-L94)）。

8. **README 的配置文件位置与代码不一致**
   README 要求在项目根目录创建 `config.yaml`；代码只读取 `~/.cbwcode/config.yaml`、`<cwd>/.cbwcode/config.yaml`、`<cwd>/.cbwcode/config.local.yaml`。以代码为准。

9. **remote 模式忽略权限模式配置**
   固定 `DEFAULT`，`--mode`、`permission_mode` 均不生效；也没有启用 OS 沙箱（构造 `PermissionChecker` 时未设置 `sandbox_enabled`）。

10. **`system` 与 `command_done` 的顺序不保证**
    命令 handler 的 `add_system_message` 是异步调度，详见 4.2。

11. **MCP 工具名前缀不一致（待确认）**
    实际注册名是 `mcp_<server>_<tool>`（单下划线，[mcp/tool_wrapper.py](file:///workspace/Claude-code-a9betk4z/cbwcode/mcp/tool_wrapper.py#L81-L81)）；而 `_init_mcp` 构建指令时按 `mcp__<server>__`（双下划线）筛选工具名（[remote.py](file:///workspace/Claude-code-a9betk4z/cbwcode/remote.py#L370-L378)）。两者不一致，结果是当 MCP 服务器没有提供 instructions 时，自动生成的工具清单为空。是否属于缺陷待确认。
