# CBWCode

一个基于 Python 的终端 AI 编程助手，支持多模型接入、MCP 工具协议、权限沙箱与多智能体协作，在终端里完成对话、编码、执行工具等完整工作流。

## 功能特性

- **终端 TUI 交互**：基于 [Textual](https://github.com/Textualize/textual) 构建的交互式界面，支持 Markdown 渲染、流式输出、思维链展示
- **多模型接入**：兼容 Anthropic 官方 API 与 OpenAI 协议（含各类中转/私有化部署），支持 thinking 模式
- **MCP 工具协议**：内置 MCP（Model Context Protocol）客户端，可挂载外部工具服务器扩展 Agent 能力
- **权限与沙箱**：多级权限模式（默认 / 自动等）、危险命令检测、路径沙箱，防止误操作
- **Hooks 机制**：支持在工具执行前后注入自定义钩子逻辑
- **会话与记忆**：会话持久化、上下文压缩、跨会话记忆检索
- **子智能体协作**：支持 teammates 多智能体模式与任务分派，可并行处理子任务
- **非交互模式**：`-p` 参数一行命令直接执行提示词，支持 `text` / `stream-json` 输出，方便集成到脚本和 CI

## 环境要求

- Python >= 3.11
- 推荐使用 [uv](https://github.com/astral-sh/uv) 管理依赖

## 快速开始

### 1. 安装依赖

```bash
# 使用 uv（推荐）
uv sync

# 或使用 pip
pip install -e .
```

### 2. 配置模型

在项目根目录创建 `config.yaml`（完整可用的配置模板见 [config.yaml.example](config.yaml.example)）：

```yaml
providers:
  - name: anthropic-official
    protocol: anthropic          # anthropic 或 openai
    base_url: https://api.anthropic.com
    api_key: "your-api-key-here"
    model: claude-sonnet-4-20250514
    thinking: true

permission_mode: default        # 权限模式
enable_fork: true               # 会话分支
enable_verification_agent: true # 验证子智能体

# 可选：挂载 MCP 工具服务器
mcp_servers:
  - name: context7
    command: npx
    args: ["-y", "@upstash/context7-mcp"]
```

### 3. 启动

```bash
# 进入交互式 TUI
cbwcode

# 非交互模式：直接执行提示词并输出结果
cbwcode -p "帮我写一个快速排序"

# 以 stream-json 格式输出（适合程序化集成）
cbwcode -p "..." --output-format stream-json
```

## 项目结构

```
cbwcode/
├── __main__.py        # 入口：CLI 参数解析、teammate worker 模式
├── app.py             # Textual TUI 主应用
├── agent.py           # Agent 主循环（流式响应、工具调用、重试）
├── runtime.py         # TUI / 桌面端共享的 Agent 运行时装配
├── client.py          # LLM 客户端（Anthropic / OpenAI 协议适配）
├── config.py          # 配置加载与校验
├── conversation.py    # 会话与消息管理
├── permissions/       # 权限模式、规则引擎、路径沙箱、危险命令检测
├── mcp/               # MCP 客户端管理
├── tools/             # 内置工具集
├── commands/          # 斜杠命令系统
├── agents/            # 子智能体加载、任务管理、Trace
├── teams/             # 多智能体协作（teammates）
├── hooks/             # Hook 引擎
├── memory/            # 会话持久化、记忆检索、上下文压缩
├── skills/            # 技能系统
├── sandbox/           # 沙箱执行
└── worktree/          # 工作树管理
```

## 运行测试

```bash
uv run pytest
```

## 代码规范

- commit message 使用中文，清晰说明变更内容与目的
- 变量命名使用 snake_case
