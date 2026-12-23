# Changelog

## v0.1.0 (2026-12-23)

### Features
- Multi-project configuration loader (`projects.yaml`) and SQLite persistence (`processed_messages`, `tasks`, `task_revisions`).
- OneBot v11 WebSocket client with auto-reconnect, array/CQ message parsing, and private-DM-only outgoing messaging.
- Configurable advisor message debouncing and structured `agy` intent triage.
- Serial `agy` CLI runner with `git pull --ff-only`, `--resume` multi-round revisions, full-context fallback, and path/secret sanitization.
- Main-account DM revision handler (`/list`, `/show`, `/done`, `#id <feedback>`, `/help`).
- Overseas Linux deployment manifests (`deploy/docker-compose.napcat.yml`, `deploy/qq-thesis-bot.service`).
