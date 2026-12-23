# Changelog

## v0.2.0 (2026-12-23)

### Features
- Pluggable multi-agent CLI runner (`agent_runner.py`) supporting `agy`, `codex`, `opencode`, and `custom` CLI backends, configurable globally via `AGENT_PROVIDER` or per project via `agent_provider`.
- Expanded `README.md` with full `.env` and `projects.yaml` configuration parameter tables, multi-agent comparison, and prompt template variables.

### License
- Switched `LICENSE` to **MIT + NO CLAUDE License (MITNC-1.0)** (`LicenseRef-MITNC-1.0`).

## v0.1.0 (2026-12-23)

### Features
- Multi-project configuration loader (`projects.yaml`) and SQLite persistence (`processed_messages`, `tasks`, `task_revisions`).
- OneBot v11 WebSocket client with auto-reconnect, array/CQ message parsing, and private-DM-only outgoing messaging.
- Configurable advisor message debouncing and structured `agy` intent triage.
- Serial `agy` CLI runner with `git pull --ff-only`, `--resume` multi-round revisions, full-context fallback, and path/secret sanitization.
- Main-account DM revision handler (`/list`, `/show`, `/done`, `#id <feedback>`, `/help`).
- Overseas Linux deployment manifests (`deploy/docker-compose.napcat.yml`, `deploy/qq-thesis-bot.service`).
