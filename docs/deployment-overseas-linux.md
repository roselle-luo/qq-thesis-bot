# 海外 Linux 服务器部署指南

本指南介绍如何在海外 Linux VPS 上 24×7 部署 `qq-thesis-bot`（NapCatQQ 跑在 Docker 中，Bot 与 `agy` 跑在宿主机 `systemd` 下）。

## 1. 启动 NapCatQQ（Docker）

```bash
cd /opt/qq-thesis-bot/deploy
docker compose -f docker-compose.napcat.yml up -d
```

> 安全说明：`docker-compose.napcat.yml` 仅将 `3001`（OneBot WS）与 `6099`（WebUI）绑定到 `127.0.0.1`，不会暴露到公网。

## 2. 通过 SSH 隧道扫码登录 QQ 小号

在本地电脑执行端口转发：

```bash
ssh -L 6099:127.0.0.1:6099 your_user@your_server_ip
```

然后在本地浏览器打开 `http://127.0.0.1:6099`：
1. 使用 **专门的 QQ 小号** 扫码登录（避免主号风控风险）；
2. 在 NapCatQQ 网络配置中新增 **OneBot v11 WebSocket Server**，端口 `3001`，并设置 `Access Token`（与 `.env` 中的 `ONEBOT_ACCESS_TOKEN` 一致）。

## 3. 在宿主机安装 AI CLI 与项目依赖

1. 根据你在 `.env` / `projects.yaml` 中选择的 `agent_provider`，安装并登录对应 CLI 工具：
   - **`agy`**（默认）：安装 Antigravity CLI 并执行 `agy login`
   - **`codex`**：安装 OpenAI Codex CLI 并配置好凭据
   - **`opencode`**：安装 OpenCode CLI 并配置好模型 Provider
2. 克隆你的毕设仓库（如 `/srv/projects/my-thesis`），确保 `git pull --ff-only` 可无交互运行。
3. 安装 `qq-thesis-bot`：
   ```bash
   cd /opt/qq-thesis-bot
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -e .
   cp .env.example .env
   cp projects.example.yaml projects.yaml
   ```
4. 编辑 `.env` 与 `projects.yaml`，填入群号、老师 QQ、你的大号 QQ（`main_qq_id`）及毕设仓库路径。

## 4. 配置 `systemd` 常驻守护

```bash
sudo cp deploy/qq-thesis-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now qq-thesis-bot
sudo journalctl -u qq-thesis-bot -f
```
