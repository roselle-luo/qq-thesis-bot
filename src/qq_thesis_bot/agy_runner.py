"""Antigravity (agy) CLI runner with git auto-pull, --resume revisions, and sanitization."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qq_thesis_bot.config import ProjectConfig
from qq_thesis_bot.storage import TaskRecord

logger = logging.getLogger(__name__)

CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?```$", re.DOTALL | re.IGNORECASE)
WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s\"'<>|]+")
UNIX_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])/(?:home|root|srv|Users|var|etc|tmp)/[^\s\"'<>|]+")
SECRET_RE = re.compile(
    r"(?:sk-[A-Za-z0-9]{16,}|gho_[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{16,}|Bearer\s+[A-Za-z0-9._-]{16,})"
)

REPLY_JSON_SCHEMA = json.dumps(
    {
        "type": "object",
        "properties": {
            "reply_to_teacher": {"type": "string"},
            "notes_for_me": {"type": "string"},
        },
        "required": ["reply_to_teacher", "notes_for_me"],
        "additionalProperties": False,
    },
    ensure_ascii=False,
)


@dataclass(slots=True)
class AgyOutput:
    """Structured result extracted from an agy CLI invocation."""

    reply_to_teacher: str
    notes_for_me: str
    conversation_id: str | None
    raw_output: str


def strip_code_fences(text: str) -> str:
    """Remove surrounding markdown ```json ... ``` fences if present."""
    stripped = text.strip()
    match = CODE_FENCE_RE.match(stripped)
    if match:
        return match.group(1).strip()
    return stripped


def extract_json_payload(raw_stdout: str) -> tuple[dict[str, Any], str | None]:
    """Parse `agy --output-format json` stdout into (parsed_response_dict, conversation_id)."""
    outer = json.loads(raw_stdout)
    if not isinstance(outer, dict):
        raise ValueError("Expected JSON object from agy CLI")

    conv_id = outer.get("conversation_id")
    if conv_id is not None:
        conv_id = str(conv_id)

    response_field = outer.get("response", "")
    if isinstance(response_field, dict):
        return response_field, conv_id

    cleaned = strip_code_fences(str(response_field))
    inner = json.loads(cleaned)
    if not isinstance(inner, dict):
        raise ValueError("Expected JSON object inside agy response field")
    return inner, conv_id


def sanitize_teacher_reply(text: str, workspace_dir: Path | str) -> str:
    """Strip local filesystem paths and accidental secrets from advisor-facing text."""
    ws_str = str(workspace_dir)
    cleaned = text.replace(ws_str, "[项目目录]")
    cleaned = WIN_PATH_RE.sub("[本地路径]", cleaned)
    cleaned = UNIX_PATH_RE.sub("[服务端路径]", cleaned)
    cleaned = SECRET_RE.sub("[已脱敏凭据]", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


class AgyRunner:
    """Async wrapper around `agy` CLI subprocesses."""

    def __init__(self, agy_bin: str = "agy", timeout_seconds: int = 300) -> None:
        self.agy_bin = agy_bin
        self.timeout_seconds = timeout_seconds

    async def sync_workspace(self, project: ProjectConfig) -> None:
        """Run `git pull --ff-only` if enabled and workspace is a git repository."""
        if not project.git_auto_pull:
            return
        git_dir = project.workspace_dir / ".git"
        if not git_dir.exists():
            return

        proc = await asyncio.create_subprocess_exec(
            "git",
            "pull",
            "--ff-only",
            cwd=str(project.workspace_dir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
        if proc.returncode != 0:
            logger.warning(
                "git pull --ff-only failed in %s: %s",
                project.workspace_dir,
                stderr.decode("utf-8", errors="replace").strip(),
            )
        else:
            logger.info(
                "Synced workspace %s: %s",
                project.workspace_dir,
                stdout.decode("utf-8", errors="replace").strip(),
            )

    async def run_triage(
        self,
        project: ProjectConfig,
        prompt: str,
        json_schema: str,
    ) -> dict[str, Any]:
        """Invoke `agy -p --mode plan --output-format json --json-schema` for triage."""
        cmd = [
            self.agy_bin,
            "-p",
            prompt,
            "--mode",
            "plan",
            "--output-format",
            "json",
            "--json-schema",
            json_schema,
            "--print-timeout",
            f"{min(self.timeout_seconds, 90)}s",
        ]
        if project.agy_model:
            cmd.extend(["--model", project.agy_model])

        stdout = await self._exec_agy(cmd, cwd=project.workspace_dir)
        parsed, _ = extract_json_payload(stdout)
        return parsed

    async def generate_initial_reply(
        self,
        project: ProjectConfig,
        teacher_message: str,
        task_summary: str,
    ) -> AgyOutput:
        """Sync workspace and generate the first-round reply draft via agy."""
        await self.sync_workspace(project)
        prompt = self._render_reply_prompt(project, teacher_message, task_summary)
        cmd = [
            self.agy_bin,
            "-p",
            prompt,
            "--mode",
            project.agy_exec_mode,
            "--output-format",
            "json",
            "--json-schema",
            REPLY_JSON_SCHEMA,
            "--print-timeout",
            f"{self.timeout_seconds}s",
        ]
        if project.agy_model:
            cmd.extend(["--model", project.agy_model])

        stdout = await self._exec_agy(cmd, cwd=project.workspace_dir)
        return self._parse_reply_output(stdout, project.workspace_dir)

    async def revise_reply(
        self,
        project: ProjectConfig,
        task: TaskRecord,
        user_feedback: str,
    ) -> AgyOutput:
        """Revise an existing draft using `--resume` if available, else full-context fallback."""
        if task.agy_conversation_id:
            resume_prompt = (
                f"学生对上一版给老师的回复草稿提出了以下修改意见：\n{user_feedback}\n\n"
                "请按要求修改，并严格返回包含 `reply_to_teacher` 和 `notes_for_me` 的 JSON。"
            )
            cmd = [
                self.agy_bin,
                "--resume",
                task.agy_conversation_id,
                "-p",
                resume_prompt,
                "--mode",
                project.agy_exec_mode,
                "--output-format",
                "json",
                "--json-schema",
                REPLY_JSON_SCHEMA,
                "--print-timeout",
                f"{self.timeout_seconds}s",
            ]
            try:
                stdout = await self._exec_agy(cmd, cwd=project.workspace_dir)
                return self._parse_reply_output(stdout, project.workspace_dir)
            except Exception as exc:
                logger.warning(
                    "agy --resume failed for task #%s (%s); falling back to fresh prompt",
                    task.id,
                    exc,
                )

        fallback_prompt = (
            f"你正在协助学生 `{project.student_name}` 修改发给毕业设计指导老师的回复。\n\n"
            f"## 老师原话\n{task.teacher_message}\n\n"
            f"## 上一版回复草稿 (v{task.version})\n{task.latest_reply}\n\n"
            f"## 学生的修改意见\n{user_feedback}\n\n"
            "请严格返回包含 `reply_to_teacher` 和 `notes_for_me` 的 JSON，"
            "确保 `reply_to_teacher` 礼貌简洁且不包含任何本地路径或敏感信息。"
        )
        cmd = [
            self.agy_bin,
            "-p",
            fallback_prompt,
            "--mode",
            project.agy_exec_mode,
            "--output-format",
            "json",
            "--json-schema",
            REPLY_JSON_SCHEMA,
            "--print-timeout",
            f"{self.timeout_seconds}s",
        ]
        if project.agy_model:
            cmd.extend(["--model", project.agy_model])

        stdout = await self._exec_agy(cmd, cwd=project.workspace_dir)
        return self._parse_reply_output(stdout, project.workspace_dir)

    def _render_reply_prompt(
        self,
        project: ProjectConfig,
        teacher_message: str,
        task_summary: str,
    ) -> str:
        template = Path(project.reply_prompt_file).read_text(encoding="utf-8")
        docs = ", ".join(project.reference_docs) if project.reference_docs else "无"
        return template.format(
            student_name=project.student_name,
            project_name=project.name,
            reference_docs=docs,
            teacher_message=teacher_message,
            task_summary=task_summary,
        )

    def _parse_reply_output(self, stdout: str, workspace_dir: Path) -> AgyOutput:
        parsed, conv_id = extract_json_payload(stdout)
        reply = sanitize_teacher_reply(str(parsed.get("reply_to_teacher", "")), workspace_dir)
        notes = str(parsed.get("notes_for_me", "")).strip()
        return AgyOutput(
            reply_to_teacher=reply,
            notes_for_me=notes,
            conversation_id=conv_id,
            raw_output=stdout,
        )

    async def _exec_agy(self, cmd: list[str], cwd: Path) -> str:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_b, stderr_b = await asyncio.wait_for(
            proc.communicate(),
            timeout=self.timeout_seconds + 15,
        )
        stdout = stdout_b.decode("utf-8", errors="replace").strip()
        stderr = stderr_b.decode("utf-8", errors="replace").strip()
        if proc.returncode != 0:
            raise RuntimeError(f"agy exited with {proc.returncode}: {stderr or stdout}")
        return stdout
