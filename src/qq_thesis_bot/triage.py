"""Advisor message debouncing and structured intent triage."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from qq_thesis_bot.config import ProjectConfig

if TYPE_CHECKING:
    from qq_thesis_bot.agent_runner import MultiAgentRunner

logger = logging.getLogger(__name__)

TRIAGE_JSON_SCHEMA = json.dumps(
    {
        "type": "object",
        "properties": {
            "is_new_requirement": {"type": "boolean"},
            "is_for_me": {"type": "boolean"},
            "needs_feedback": {"type": "boolean"},
            "task_type": {
                "type": "string",
                "enum": ["qa_progress", "code_or_doc_change", "other"],
            },
            "task_summary": {"type": "string"},
            "reason": {"type": "string"},
        },
        "required": [
            "is_new_requirement",
            "is_for_me",
            "needs_feedback",
            "task_type",
            "task_summary",
            "reason",
        ],
        "additionalProperties": False,
    },
    ensure_ascii=False,
)


class TriageDecision(BaseModel):
    """Structured triage decision returned by agy."""

    is_new_requirement: bool
    is_for_me: bool
    needs_feedback: bool
    task_type: Literal["qa_progress", "code_or_doc_change", "other"] = "other"
    task_summary: str = ""
    reason: str = ""

    @property
    def should_process(self) -> bool:
        """Return True when the message requires agy processing and feedback."""
        return self.is_new_requirement and self.is_for_me and self.needs_feedback


class MessageDebouncer:
    """Merge consecutive messages from the same (project, group, teacher) within a window."""

    def __init__(
        self,
        on_flush: Callable[[ProjectConfig, int, int, str], Awaitable[None]],
    ) -> None:
        self._on_flush = on_flush
        self._buffers: dict[tuple[str, int, int], list[str]] = {}
        self._timers: dict[tuple[str, int, int], asyncio.Task[None]] = {}
        self._projects: dict[tuple[str, int, int], ProjectConfig] = {}

    async def add_message(
        self,
        project: ProjectConfig,
        group_id: int,
        teacher_qq: int,
        text: str,
    ) -> None:
        """Buffer a message and reset the debounce timer for its key."""
        cleaned = text.strip()
        if not cleaned:
            return

        key = (project.id, group_id, teacher_qq)
        self._projects[key] = project
        self._buffers.setdefault(key, []).append(cleaned)

        existing = self._timers.pop(key, None)
        if existing is not None:
            existing.cancel()

        delay = project.debounce_seconds
        if delay <= 0:
            await self._flush_key(key)
            return

        self._timers[key] = asyncio.create_task(self._delayed_flush(key, delay))

    async def _delayed_flush(self, key: tuple[str, int, int], delay: int) -> None:
        try:
            await asyncio.sleep(delay)
            await self._flush_key(key)
        except asyncio.CancelledError:
            return

    async def _flush_key(self, key: tuple[str, int, int]) -> None:
        self._timers.pop(key, None)
        project = self._projects.pop(key, None)
        messages = self._buffers.pop(key, [])
        if project is None or not messages:
            return

        combined = "\n".join(messages)
        await self._on_flush(project, key[1], key[2], combined)

    async def cancel_all(self) -> None:
        """Cancel all pending debounce timers on shutdown."""
        for task in self._timers.values():
            task.cancel()
        self._timers.clear()
        self._buffers.clear()
        self._projects.clear()


def render_triage_prompt(project: ProjectConfig, teacher_message: str) -> str:
    """Load and render the triage prompt template for a project."""
    template_path = Path(project.triage_prompt_file)
    template = template_path.read_text(encoding="utf-8")
    aliases = ", ".join(project.student_aliases) if project.student_aliases else "无"
    return template.format(
        project_name=project.name,
        student_name=project.student_name,
        student_aliases=aliases,
        teacher_message=teacher_message,
    )


async def triage_messages(
    project: ProjectConfig,
    combined_text: str,
    runner: MultiAgentRunner,
) -> TriageDecision:
    """Run structured triage via agy and validate into TriageDecision."""
    prompt = render_triage_prompt(project, combined_text)
    raw_decision = await runner.run_triage(project, prompt, TRIAGE_JSON_SCHEMA)
    return TriageDecision.model_validate(raw_decision)
