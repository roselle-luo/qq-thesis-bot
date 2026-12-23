"""Multi-project and multi-agent configuration loader for qq-thesis-bot."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator, model_validator

AgentProvider = Literal["agy", "codex", "opencode", "custom"]

DEFAULT_PROVIDER_BINS: dict[str, str] = {
    "agy": "agy",
    "codex": "codex",
    "opencode": "opencode",
}


class GlobalConfig(BaseModel):
    """Global runtime settings loaded from environment variables."""

    onebot_ws_url: str = "ws://127.0.0.1:3001"
    onebot_access_token: str = ""
    projects_config_path: Path = Path("projects.yaml")
    db_path: Path = Path("data/bot.db")
    agent_provider: AgentProvider = "agy"
    agent_bin: str = ""
    agent_timeout_seconds: int = Field(default=300, ge=10)
    log_level: str = "INFO"

    @property
    def agy_bin(self) -> str:
        """Backward-compatible alias for agent_bin."""
        return self.agent_bin or "agy"

    @property
    def agy_timeout_seconds(self) -> int:
        """Backward-compatible alias for agent_timeout_seconds."""
        return self.agent_timeout_seconds


class ProjectConfig(BaseModel):
    """Configuration for a single graduation thesis project."""

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    workspace_dir: Path
    group_ids: list[int] = Field(min_length=1)
    teacher_qq_ids: list[int] = Field(min_length=1)
    main_qq_id: int
    student_name: str = Field(min_length=1)
    student_aliases: list[str] = Field(default_factory=list)
    reference_docs: list[str] = Field(default_factory=list)
    git_auto_pull: bool = True
    agent_provider: AgentProvider | None = None
    agent_bin: str = ""
    agent_exec_mode: Literal["plan", "accept-edits"] = "plan"
    agent_model: str = ""
    agent_extra_args: list[str] = Field(default_factory=list)
    custom_command: list[str] = Field(default_factory=list)
    debounce_seconds: int = Field(default=20, ge=0)
    triage_prompt_file: Path = Path("prompts/default_triage.md")
    reply_prompt_file: Path = Path("prompts/default_reply.md")

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_agy_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            migrated = dict(data)
            if "agy_exec_mode" in migrated and "agent_exec_mode" not in migrated:
                migrated["agent_exec_mode"] = migrated.pop("agy_exec_mode")
            if "agy_model" in migrated and "agent_model" not in migrated:
                migrated["agent_model"] = migrated.pop("agy_model")
            return migrated
        return data

    @field_validator("workspace_dir", "triage_prompt_file", "reply_prompt_file", mode="before")
    @classmethod
    def _coerce_path(cls, v: str | Path) -> Path:
        return Path(v)

    @property
    def agy_exec_mode(self) -> Literal["plan", "accept-edits"]:
        """Backward-compatible alias for agent_exec_mode."""
        return self.agent_exec_mode

    @property
    def agy_model(self) -> str:
        """Backward-compatible alias for agent_model."""
        return self.agent_model


class AppConfig(BaseModel):
    """Root application configuration combining global and per-project settings."""

    global_cfg: GlobalConfig
    projects: list[ProjectConfig] = Field(min_length=1)

    @field_validator("projects")
    @classmethod
    def _unique_project_ids(cls, projects: list[ProjectConfig]) -> list[ProjectConfig]:
        seen: set[str] = set()
        for p in projects:
            if p.id in seen:
                raise ValueError(f"Duplicate project id: {p.id}")
            seen.add(p.id)
        return projects

    def find_projects_for_group_teacher(
        self, group_id: int, teacher_qq: int
    ) -> list[ProjectConfig]:
        """Return all projects monitoring the given (group_id, teacher_qq) pair."""
        return [
            p
            for p in self.projects
            if group_id in p.group_ids and teacher_qq in p.teacher_qq_ids
        ]

    def find_projects_for_main_qq(self, main_qq: int) -> list[ProjectConfig]:
        """Return all projects owned by the given main QQ account."""
        return [p for p in self.projects if p.main_qq_id == main_qq]

    def get_project(self, project_id: str) -> ProjectConfig | None:
        """Look up a project by its unique ID."""
        for p in self.projects:
            if p.id == project_id:
                return p
        return None


def load_config(
    env_path: Path | str | None = None,
    projects_path: Path | str | None = None,
) -> AppConfig:
    """Load global `.env` settings and `projects.yaml` into a validated AppConfig."""
    if env_path is not None:
        load_dotenv(dotenv_path=env_path, override=True)
    else:
        load_dotenv(override=False)

    agent_provider_raw = os.getenv("AGENT_PROVIDER", "agy").strip().lower()
    agent_bin = os.getenv("AGENT_BIN") or os.getenv("AGY_BIN", "")
    timeout_raw = os.getenv("AGENT_TIMEOUT_SECONDS") or os.getenv("AGY_TIMEOUT_SECONDS", "300")

    global_cfg = GlobalConfig(
        onebot_ws_url=os.getenv("ONEBOT_WS_URL", "ws://127.0.0.1:3001"),
        onebot_access_token=os.getenv("ONEBOT_ACCESS_TOKEN", ""),
        projects_config_path=Path(
            projects_path or os.getenv("PROJECTS_CONFIG_PATH", "projects.yaml")
        ),
        db_path=Path(os.getenv("DB_PATH", "data/bot.db")),
        agent_provider=agent_provider_raw,  # type: ignore[arg-type]
        agent_bin=agent_bin,
        agent_timeout_seconds=int(timeout_raw),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
    )

    cfg_file = global_cfg.projects_config_path
    if not cfg_file.exists():
        raise FileNotFoundError(
            f"Projects config file not found: {cfg_file}. "
            "Copy projects.example.yaml to projects.yaml and configure it."
        )

    raw_data = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}
    projects_raw = raw_data.get("projects", [])
    projects = [ProjectConfig.model_validate(item) for item in projects_raw]
    return AppConfig(global_cfg=global_cfg, projects=projects)
