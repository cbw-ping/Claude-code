# CBWCode

基于 Python 的终端 AI 编程助手：在 TUI 中完成对话、代码编辑、工具执行、多智能体协作的完整工作流。支持 Anthropic / OpenAI 双协议接入与 MCP 工具生态。

## 架构总览

整体分为四层，自上而下单向依赖：

```
┌─────────────────────────────────────────────┐
│  入口层  __main__.py                        │
│  CLI 参数解析 / -p 非交互模式 / teammate worker │
├─────────────────────────────────────────────┤
│  界面层  app.py (Textual TUI)               │
│  流式渲染 / 权限弹窗 / 会话与计划对话框 / 斜杠命令补全 │
├─────────────────────────────────────────────┤
│  核心层  agent.py (Agent 主循环)             │
│  流式响应解析 → 工具调用 → 权限检查 → 执行 → 回注结果 │
├─────────────────────────────────────────────┤
│  能力层（可插拔组件）                         │
│  client / tools / mcp / permissions / hooks │
│  memory / agents / teams / worktree / sandbox │
└─────────────────────────────────────────────┘
```

一次用户请求的主循环流程：

1. 用户输入（或斜杠命令）进入 Agent 循环
2. `client.py` 将会话消息适配为对应协议请求，流式返回增量事件
3. `agent.py` 解析流式事件：文本 / 思维链 / 工具调用请求
4. 工具调用前经 `permissions/` 校验（模式 → 规则 → 危险命令检测 → 路径沙箱），必要时弹窗询问用户
5. `tools/` 执行（内置工具）或经 `mcp/` 转发到外部 MCP 服务器
6. 工具结果回注会话，进入下一轮循环，直到本轮无工具调用为止

## 核心模块职责

| 模块 | 职责 |
|------|------|
| `agent.py` | Agent 主循环：流式事件分发、工具调用编排、重试与错误事件 |
| `runtime.py` | TUI / 桌面端共享运行时装配：工具、命令、Skill、Worktree、FileHistory、沙箱与记忆召回 |
| `client.py` | LLM 客户端抽象，Anthropic / OpenAI 协议适配与上下文窗口解析 |
| `conversation.py` | 会话消息模型与工具调用块配对（`conversation_pairing.py`） |
| `context/` | 上下文窗口预算管理：各消息段配额分配与超限裁剪 |
| `commands/` | 斜杠命令系统：注册表、解析、补全弹窗、各 handler |
| `tools/` | 内置工具集：文件读写编辑、bash、glob/grep、diff、任务与团队管理工具 |
| `mcp/` | MCP 客户端：stdio / HTTP 传输、工具动态包装挂载 |
| `permissions/` | 权限体系：多级模式、规则引擎、危险命令检测、路径沙箱 |
| `sandbox/` | 命令级沙箱：macOS seatbelt 与 Linux bubblewrap 双实现 |
| `hooks/` | Hook 引擎：声明式配置，按条件在工具执行前后注入逻辑 |
| `memory/` | 会话持久化、跨会话记忆召回与整合、上下文压缩边界 |
| `agents/` | 子智能体：markdown 定义加载、任务管理、trace、fork、工具过滤 |
| `teams/` | 多智能体协作：协调者、邮箱消息传递、tmux/iTerm2/进程内三种拉起方式 |
| `worktree/` | git worktree 隔离执行：任务在独立工作树中进行，完成后合并回主树 |
| `filehistory/` | 文件修改历史快照，支持 `/rewind` 回滚 |

## 关键设计决策

### 双协议适配层，而非绑定官方 SDK

`client.py` 在 `anthropic` / `openai` 两个 SDK 之上做了统一抽象，按 `config.yaml` 中 `protocol` 字段选择实现。好处是换模型供应商只改配置；代价是要自己抹平两边的流式事件、工具调用格式、思维链字段差异，复杂度集中在适配层而不是散落各处。

### 权限检查链：模式 → 规则 → 危险检测 → 沙箱

权限不是单一开关，而是分层过滤链：先按 `permission_mode` 确定基线，再走用户规则引擎，然后对 bash 命令做危险模式检测（如 `rm -rf`、`git push --force`），最后路径沙箱限制可访问范围。任何一层拦截都会产生权限弹窗，由用户决定放行。宁可多问一次，不可误放一次。

### 子智能体用 markdown frontmatter 定义

`agents/builtins/*.md` 用 YAML frontmatter 声明 `name / description / disallowedTools`，正文是 system prompt。选择 markdown 而不是 Python 类，是为了让定义可由用户直接编写、热加载，无需懂代码；加载器在启动时解析并注册，工具过滤在 spawn 时静态裁剪，避免子智能体拿到不该有的工具。

### teams 采用消息传递而非共享状态

多智能体之间通过 `mailbox.py` 的邮箱模型收发消息，而不是共享可变上下文。原因是子智能体各自持有独立会话，共享状态在异步并发下容易出现读写竞争；消息传递让每个 agent 的状态边界清晰，trace 与重放也更容易。代价是消息协议（`protocol.py`）需要维护版本兼容。

### worktree 隔离有破坏性的任务

修改范围大或有风险的任务（如大规模重构）通过 git worktree 在独立工作树中执行，主仓库不受影响，任务完成后再走 `integration.py` 合并回去。配合 `filehistory/` 的快照能力，可以放心让 Agent 试错。

### 上下文压缩做在会话层

`memory/` 中按 token 预算对历史消息做压缩边界（compact boundary），压缩由 LLM 生成摘要替代原始消息，而非简单截断——截断会丢工具调用与结果的配对关系，导致模型"失忆"；摘要能保留关键结论。`conversation_pairing.py` 专门维护工具调用块与结果的配对，防止压缩后协议校验失败。

## 代码规范

- commit message 使用中文，清晰说明变更内容与目的
- 变量命名使用 snake_case
- 模块内部中文注释，解释"为什么"而不是"是什么"
- 新工具必须实现 `tools/base.py` 的 Tool 协议并注册到 ToolRegistry
- 权限相关的改动必须补充对应模式的测试用例

## 开发与调试

```bash
uv sync                 # 安装依赖
uv run pytest           # 运行测试
uv run cbwcode          # 启动 TUI
```

- 运行日志写入 `.cbwcode/debug.log`（每次启动覆盖），排查 TUI 内的问题先看这里
- `tests/verify_subagent.py` 是不依赖 LLM 的端到端组件验证脚本，用于快速验证子智能体系统
- 非交互模式 `cbwcode -p "..."` 适合在开发中快速验证主循环
