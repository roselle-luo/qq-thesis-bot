# qq-thesis-bot

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-green.svg)](https://www.python.org/)
[![CI](https://github.com/roselle-luo/qq-thesis-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/roselle-luo/qq-thesis-bot/actions/workflows/ci.yml)

基于 **OneBot v11 (NapCatQQ)** 与 **可插拔 AI CLI 引擎（`agy` / `codex` / `opencode` / `custom`）** 的毕业设计群聊助手：  
使用 **QQ 小号** 24×7 监听毕设群中指导老师的消息，自动合并连续发言并判定是否需要处理；如需反馈，则调用你指定的 AI 工具结合毕设仓库与任务书生成回复草稿，**仅私信发送给你的大号 QQ**，支持大号私信多轮修订，满意后由你亲自转发给老师。

---

## 工作流程

```mermaid
flowchart LR
    A["毕设 QQ 群\n(老师发言)"] -->|小号监听| B["NapCatQQ\n(OneBot v11 WS)"]
    B --> C["白名单过滤 + 防抖聚合\n(群号 + 老师QQ)"]
    C --> D["Triage 意图判定\n(agy / codex / opencode / custom)"]
    D -->|无需反馈 / 非本人任务| E["记录并忽略"]
    D -->|新要求且需反馈| F["SQLite 串行队列"]
    F --> G["git pull + AI CLI 处理"]
    G --> H["小号私信大号\n(任务摘要 + 纯净可复制草稿)"]
    H --> I{"大号审核"}
    I -->|满意| J["大号直接转发给老师"]
    I -->|不满意: 私信提意见| K["多轮修订\n(--resume / --session / 上下文回退)"]
    K --> H
```

---

## 支持的 AI 执行引擎

支持全局默认（`.env` 中 `AGENT_PROVIDER`）与**按毕设项目单独覆盖**（`projects.yaml` 中 `agent_provider`）：

| 引擎 (`agent_provider`) | 底层 CLI 命令 | 只读安全模式 (`plan`) | 多轮修订方式 | 适用场景 |
| --- | --- | --- | --- | --- |
| `agy`（默认） | `agy -p ... --output-format json` | `--mode plan` | `--resume <conversation_id>`（失败自动回退全上下文） | Antigravity 用户，原生支持结构化输出与会话续聊 |
| `codex` | `codex exec --output-schema ...` | `--sandbox read-only` | 全上下文拼接修订 | OpenAI Codex CLI 用户，强沙箱隔离 |
| `opencode` | `opencode run --format json` | 由模型/提示词约束 | `--session <session_id>`（失败自动回退全上下文） | OpenCode 用户，支持多模型路由 |
| `custom` | `custom_command` 自定义模板 | 由自定义命令控制 | 全上下文拼接修订 | 任意自定义脚本、本地模型包装器或内部 CLI |

---

## 快速开始

```bash
git clone https://github.com/roselle-luo/qq-thesis-bot.git
cd qq-thesis-bot
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux: source .venv/bin/activate
pip install -e .
cp .env.example .env
cp projects.example.yaml projects.yaml
```

编辑 `.env` 与 `projects.yaml` 后启动：

```bash
qq-thesis-bot
```

---

## 详细配置参考

### 1. 全局环境变量（`.env`）

| 参数名 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `ONEBOT_WS_URL` | string | 是 | `ws://127.0.0.1:3001` | NapCatQQ 暴露的 OneBot v11 WebSocket 地址 |
| `ONEBOT_ACCESS_TOKEN` | string | 否 | `""` | OneBot WebSocket 鉴权 Token，需与 NapCatQQ 侧配置一致 |
| `PROJECTS_CONFIG_PATH` | path | 否 | `projects.yaml` | 多项目配置文件路径 |
| `DB_PATH` | path | 否 | `data/bot.db` | SQLite 数据库路径（存储消息去重、任务队列与多轮修订记录） |
| `AGENT_PROVIDER` | enum | 否 | `agy` | 全局默认 AI 引擎：`agy` \| `codex` \| `opencode` \| `custom` |
| `AGENT_BIN` | string | 否 | `""` | 可执行文件路径覆盖（留空则按引擎自动使用 `agy` / `codex` / `opencode`；兼容旧 `AGY_BIN`） |
| `AGENT_TIMEOUT_SECONDS` | int | 否 | `300` | 单次 AI CLI 调用超时时间（秒，最小 `10`；兼容旧 `AGY_TIMEOUT_SECONDS`） |
| `LOG_LEVEL` | enum | 否 | `INFO` | 日志级别：`DEBUG` \| `INFO` \| `WARNING` \| `ERROR` |

### 2. 多项目配置（`projects.yaml`）

`projects.yaml` 顶层为 `projects:` 列表，每个条目代表一个独立的毕设项目：

| 参数名 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `id` | string | 是 | — | 项目唯一标识（不可重复，如 `thesis-main`） |
| `name` | string | 是 | — | 项目显示名称（会出现在发给大号的任务摘要中） |
| `workspace_dir` | path | 是 | — | 毕设代码/文档所在目录（AI CLI 将在此目录下执行） |
| `group_ids` | list[int] | 是 | — | 监听的毕设 QQ 群号列表 |
| `teacher_qq_ids` | list[int] | 是 | — | 指导老师 QQ 号列表（仅处理这些账号在群内的发言） |
| `main_qq_id` | int | 是 | — | **你的大号 QQ**：Bot 仅向此号发草稿，也仅接收此号的私信修订 |
| `student_name` | string | 是 | — | 学生姓名，用于 Triage 判定老师是否在点名或回复你 |
| `student_aliases` | list[str] | 否 | `[]` | 常见称呼/别名（如 `["小张"]`），辅助 Triage 识别 |
| `reference_docs` | list[str] | 否 | `[]` | 相对于 `workspace_dir` 的重点参考文档路径（如任务书、开题报告） |
| `git_auto_pull` | bool | 否 | `true` | 每次生成首轮回复前是否自动执行 `git pull --ff-only` |
| `agent_provider` | enum/null | 否 | `null` | 覆盖全局 `AGENT_PROVIDER`：`agy` \| `codex` \| `opencode` \| `custom` |
| `agent_bin` | string | 否 | `""` | 覆盖该项目的 AI CLI 可执行文件路径 |
| `agent_exec_mode` | enum | 否 | `plan` | `plan`（只读分析，推荐）或 `accept-edits`（允许修改工作区文件；兼容旧 `agy_exec_mode`） |
| `agent_model` | string | 否 | `""` | 指定模型名称（如 `openai/gpt-5`、`google/gemini-2.5-pro`；兼容旧 `agy_model`） |
| `agent_extra_args` | list[str] | 否 | `[]` | 透传给 AI CLI 的额外命令行参数 |
| `custom_command` | list[str] | 条件 | `[]` | 当 `agent_provider` 为 `custom` 时必填；支持 `{prompt}` 与 `{schema_file}` 占位符 |
| `debounce_seconds` | int | 否 | `20` | 连续发言防抖窗口（秒）：合并老师短时间内连发的多条消息 |
| `triage_prompt_file` | path | 否 | `prompts/default_triage.md` | 自定义意图判定提示词模板路径 |
| `reply_prompt_file` | path | 否 | `prompts/default_reply.md` | 自定义回复生成提示词模板路径 |

### 3. 多项目与多 AI 工具混用示例

```yaml
projects:
  - id: thesis-backend
    name: "后端毕设项目"
    workspace_dir: "/srv/projects/thesis-backend"
    group_ids: [123456789]
    teacher_qq_ids: [987654321]
    main_qq_id: 111222333
    student_name: "张三"
    agent_provider: agy
    agent_exec_mode: plan

  - id: thesis-nlp
    name: "NLP 实验项目"
    workspace_dir: "/srv/projects/thesis-nlp"
    group_ids: [223344556]
    teacher_qq_ids: [665544332]
    main_qq_id: 111222333
    student_name: "张三"
    agent_provider: codex
    agent_model: "gpt-5"
    agent_exec_mode: plan
```

### 4. 自定义提示词模板变量

- **`triage_prompt_file`** 支持变量：`{project_name}`、`{student_name}`、`{student_aliases}`、`{teacher_message}`
- **`reply_prompt_file`** 支持变量：`{student_name}`、`{project_name}`、`{reference_docs}`、`{teacher_message}`、`{task_summary}`

---

## 大号私信指令

| 指令 | 说明 |
| --- | --- |
| 直接发文字 | 修改最近一条未完成任务的回复草稿 |
| `#<编号> <修改意见>` | 修改指定编号的历史任务（如 `#3 语气再委婉点`） |
| `/list` | 查看最近 5 条任务及状态 |
| `/show <编号>` | 重新发送纯净版回复正文（方便长按复制） |
| `/done [编号]` | 标记任务已完成 |
| `/help` | 查看指令帮助 |

---

## 海外 Linux 服务器部署

完整步骤（Docker NapCatQQ + SSH 隧道扫码 + `systemd` 常驻）见 [docs/deployment-overseas-linux.md](docs/deployment-overseas-linux.md)。

## 风险与免责声明

- 本项目通过非官方 OneBot v11 协议端接入 QQ，存在一定账号风控或冻结风险，强烈建议使用 **独立小号** 运行。
- 本项目仅作个人学习与毕设效率辅助，请勿用于任何违反平台规范或商业用途。

## 开源协议

本项目采用 **[MIT + NO CLAUDE License (MITNC-1.0)](LICENSE)**（SPDX: `LicenseRef-MITNC-1.0`）协议开源。
