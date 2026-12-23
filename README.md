# qq-thesis-bot

[![License: MIT-NC](https://img.shields.io/badge/License-MIT--NC-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-green.svg)](https://www.python.org/)
[![CI](https://github.com/roselle-luo/qq-thesis-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/roselle-luo/qq-thesis-bot/actions/workflows/ci.yml)

基于 **OneBot v11 (NapCatQQ)** 与 **Antigravity (`agy`)** 的毕业设计群聊助手：  
使用 **QQ 小号** 24×7 监听毕设群中指导老师的消息，自动合并连续发言并判定是否需要处理；如需反馈，则调用 `agy` 结合毕设仓库与任务书生成回复草稿，**仅私信发送给你的大号 QQ**，支持大号私信多轮修订，满意后由你亲自转发给老师。

---

## 工作流程

```mermaid
flowchart LR
    A["毕设 QQ 群\n(老师发言)"] -->|小号监听| B["NapCatQQ\n(OneBot v11 WS)"]
    B --> C["白名单过滤 + 防抖聚合\n(群号 + 老师QQ)"]
    C --> D["Triage 意图判定\nagy -p --mode plan"]
    D -->|无需反馈 / 非本人任务| E["记录并忽略"]
    D -->|新要求且需反馈| F["SQLite 串行队列"]
    F --> G["git pull + agy 处理"]
    G --> H["小号私信大号\n(任务摘要 + 纯净可复制草稿)"]
    H --> I{"大号审核"}
    I -->|满意| J["大号直接转发给老师"]
    I -->|不满意: 私信提意见| K["agy --resume 多轮修订"]
    K --> H
```

## 核心特性

- **小号监听 + 大号审核，零误发风险**：Bot 永远不直接私信或群聊回复老师，所有草稿只发给 `main_qq_id`。
- **多毕设项目开箱扩展**：通过 `projects.yaml` 支持同时托管多个群聊/多个毕设项目，各自独立工作区、参考文档、防抖窗口与提示词模板。
- **连续发言防抖聚合**：老师连发多条短消息布置一个任务时，自动合并为一个完整上下文再判定。
- **多轮私信修订**：大号直接私信发修改意见即可基于 `agy --resume`（失败自动回退全上下文）迭代 `v2 / v3`。
- **安全脱敏**：自动过滤本地路径、API Key / Token 等敏感信息，避免泄露到老师回复中。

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

## 扩展到不同毕设项目

只需在 `projects.yaml` 中新增一个项目条目即可，无需修改任何代码：

```yaml
projects:
  - id: thesis-nlp
    name: "NLP 方向毕业设计"
    workspace_dir: "/srv/projects/nlp-thesis"
    group_ids: [123456789]
    teacher_qq_ids: [987654321]
    main_qq_id: 111222333
    student_name: "李四"
    reference_docs: ["docs/proposal.docx", "README.md"]
```

## 大号私信指令

| 指令 | 说明 |
| --- | --- |
| 直接发文字 | 修改最近一条未完成任务的回复草稿 |
| `#<编号> <修改意见>` | 修改指定编号的历史任务（如 `#3 语气再委婉点`） |
| `/list` | 查看最近 5 条任务及状态 |
| `/show <编号>` | 重新发送纯净版回复正文（方便长按复制） |
| `/done [编号]` | 标记任务已完成 |
| `/help` | 查看指令帮助 |

## 海外 Linux 服务器部署

完整步骤（Docker NapCatQQ + SSH 隧道扫码 + `systemd` 常驻）见 [docs/deployment-overseas-linux.md](docs/deployment-overseas-linux.md)。

## 风险与免责声明

- 本项目通过非官方 OneBot v11 协议端接入 QQ，存在一定账号风控或冻结风险，强烈建议使用 **独立小号** 运行。
- 本项目仅作个人学习与毕设效率辅助，请勿用于任何违反平台规范或商业用途。

## 开源协议

本项目采用 **[MIT-NC (MIT Non-Commercial License)](LICENSE)** 协议开源：允许非商业用途的自由使用、修改与分发，禁止未经授权的商业使用。
