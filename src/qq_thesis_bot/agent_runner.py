"""Pluggable multi-agent CLI runner supporting agy, codex, opencode, and custom."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qq_thesis_bot.config import DEFAULT_PROVIDER_BINS, GlobalConfig, ProjectConfig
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
class AgentOutput:
    """Structured result extracted from an AI CLI invocation."""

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


def extract_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object from text, stripping code fences or extracting first {...}."""
    cleaned = strip_code_fences(text)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(cleaned[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("Expected JSON object in agent output")


def extract_agy_json_payload(raw_stdout: str) -> tuple[dict[str, Any], str | None]:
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

    return extract_json_object(str(response_field)), conv_id


def extract_opencode_ndjson_payload(raw_stdout: str) -> tuple[dict[str, Any], str | None]:
    """Parse `opencode run --format json` NDJSON stdout into (parsed_dict, session_id)."""
    session_id: str | None = None
    text_chunks: list[str] = []

    for line in raw_stdout.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue

        sid = event.get("sessionID") or event.get("session_id")
        if sid:
            session_id = str(sid)

        if event.get("type") == "text":
            part = event.get("part")
            if isinstance(part, dict) and part.get("text"):
                text_chunks.append(str(part["text"]))
            elif event.get("text"):
                text_chunks.append(str(event["text"]))
        elif "response" in event and isinstance(event["response"], str):
            text_chunks.append(event["response"])

    combined = "\n".join(text_chunks).strip() or raw_stdout
    return extract_json_object(combined), session_id


def sanitize_teacher_reply(text: str, workspace_dir: Path | str) -> str:
    """Strip local filesystem paths and accidental secrets from advisor-facing text."""
    ws_str = str(workspace_dir)
    cleaned = text.replace(ws_str, "[项目目录]")
    cleaned = WIN_PATH_RE.sub("[本地路径]", cleaned)
    cleaned = UNIX_PATH_RE.sub("[服务端路径]", cleaned)
    cleaned = SECRET_RE.sub("[已脱敏凭据]", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def render_reply_prompt(
    project: ProjectConfig,
    teacher_message: str,
    task_summary: str,
) -> str:
    """Render the initial reply prompt template for a project."""
    template = Path(project.reply_prompt_file).read_text(encoding="utf-8")
    docs = ", ".join(project.reference_docs) if project.reference_docs else "无"
    return template.format(
        student_name=project.student_name,
        project_name=project.name,
        reference_docs=docs,
        teacher_message=teacher_message,
        task_summary=task_summary,
    )


def build_revision_fallback_prompt(
    project: ProjectConfig,
    task: TaskRecord,
    user_feedback: str,
) -> str:
    """Build a self-contained revision prompt when session resume is unavailable."""
    return (
        f"你正在协助学生 `{project.student_name}` 修改发给毕业设计指导老师的回复。\n\n"
        f"## 老师原话\n{task.teacher_message}\n\n"
        f"## 上一版回复草稿 (v{task.version})\n{task.latest_reply}\n\n"
        f"## 学生的修改意见\n{user_feedback}\n\n"
        "请严格返回包含 `reply_to_teacher` 和 `notes_for_me` 的 JSON，"
        "确保 `reply_to_teacher` 礼貌简洁且不包含任何本地路径或敏感信息。"
    )


async def sync_workspace(project: ProjectConfig) -> None:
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


class BaseAgentBackend(ABC):
    """Abstract base class for AI CLI execution backends."""

    def __init__(self, binary: str, timeout_seconds: int = 300) -> None:
        self.binary = binary
        self.timeout_seconds = timeout_seconds

    @abstractmethod
    async def run_triage(
        self,
        project: ProjectConfig,
        prompt: str,
        json_schema: str,
    ) -> dict[str, Any]:
        """Run structured triage and return parsed JSON decision dict."""

    @abstractmethod
    async def generate_initial_reply(
        self,
        project: ProjectConfig,
        teacher_message: str,
        task_summary: str,
    ) -> AgentOutput:
        """Generate the first-round reply draft."""

    @abstractmethod
    async def revise_reply(
        self,
        project: ProjectConfig,
        task: TaskRecord,
        user_feedback: str,
    ) -> AgentOutput:
        """Revise an existing draft based on user feedback."""

    async def _exec_cmd(self, cmd: list[str], cwd: Path) -> str:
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
            raise RuntimeError(f"{self.binary} exited with {proc.returncode}: {stderr or stdout}")
        return stdout

    @staticmethod
    def _build_agent_output(
        parsed: dict[str, Any],
        conv_id: str | None,
        raw_output: str,
        workspace_dir: Path,
    ) -> AgentOutput:
        reply = sanitize_teacher_reply(str(parsed.get("reply_to_teacher", "")), workspace_dir)
        notes = str(parsed.get("notes_for_me", "")).strip()
        return AgentOutput(
            reply_to_teacher=reply,
            notes_for_me=notes,
            conversation_id=conv_id,
            raw_output=raw_output,
        )


class AgyBackend(BaseAgentBackend):
    """Antigravity (`agy`) CLI backend."""

    def __init__(self, binary: str = "agy", timeout_seconds: int = 300) -> None:
        super().__init__(binary=binary, timeout_seconds=timeout_seconds)

    async def run_triage(
        self,
        project: ProjectConfig,
        prompt: str,
        json_schema: str,
    ) -> dict[str, Any]:
        cmd = [
            self.binary,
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
        if project.agent_model:
            cmd.extend(["--model", project.agent_model])
        cmd.extend(project.agent_extra_args)

        stdout = await self._exec_cmd(cmd, cwd=project.workspace_dir)
        parsed, _ = extract_agy_json_payload(stdout)
        return parsed

    async def generate_initial_reply(
        self,
        project: ProjectConfig,
        teacher_message: str,
        task_summary: str,
    ) -> AgentOutput:
        await sync_workspace(project)
        prompt = render_reply_prompt(project, teacher_message, task_summary)
        cmd = [
            self.binary,
            "-p",
            prompt,
            "--mode",
            project.agent_exec_mode,
            "--output-format",
            "json",
            "--json-schema",
            REPLY_JSON_SCHEMA,
            "--print-timeout",
            f"{self.timeout_seconds}s",
        ]
        if project.agent_model:
            cmd.extend(["--model", project.agent_model])
        cmd.extend(project.agent_extra_args)

        stdout = await self._exec_cmd(cmd, cwd=project.workspace_dir)
        parsed, conv_id = extract_agy_json_payload(stdout)
        return self._build_agent_output(parsed, conv_id, stdout, project.workspace_dir)

    async def revise_reply(
        self,
        project: ProjectConfig,
        task: TaskRecord,
        user_feedback: str,
    ) -> AgentOutput:
        if task.agy_conversation_id:
            resume_prompt = (
                f"学生对上一版给老师的回复草稿提出了以下修改意见：\n{user_feedback}\n\n"
                "请按要求修改，并严格返回包含 `reply_to_teacher` 和 `notes_for_me` 的 JSON。"
            )
            cmd = [
                self.binary,
                "--resume",
                task.agy_conversation_id,
                "-p",
                resume_prompt,
                "--mode",
                project.agent_exec_mode,
                "--output-format",
                "json",
                "--json-schema",
                REPLY_JSON_SCHEMA,
                "--print-timeout",
                f"{self.timeout_seconds}s",
            ]
            cmd.extend(project.agent_extra_args)
            try:
                stdout = await self._exec_cmd(cmd, cwd=project.workspace_dir)
                parsed, conv_id = extract_agy_json_payload(stdout)
                return self._build_agent_output(parsed, conv_id, stdout, project.workspace_dir)
            except Exception as exc:
                logger.warning(
                    "agy --resume failed for task #%s (%s); falling back to fresh prompt",
                    task.id,
                    exc,
                )

        fallback_prompt = build_revision_fallback_prompt(project, task, user_feedback)
        cmd = [
            self.binary,
            "-p",
            fallback_prompt,
            "--mode",
            project.agent_exec_mode,
            "--output-format",
            "json",
            "--json-schema",
            REPLY_JSON_SCHEMA,
            "--print-timeout",
            f"{self.timeout_seconds}s",
        ]
        if project.agent_model:
            cmd.extend(["--model", project.agent_model])
        cmd.extend(project.agent_extra_args)

        stdout = await self._exec_cmd(cmd, cwd=project.workspace_dir)
        parsed, conv_id = extract_agy_json_payload(stdout)
        return self._build_agent_output(parsed, conv_id, stdout, project.workspace_dir)


class CodexBackend(BaseAgentBackend):
    """OpenAI Codex CLI (`codex exec`) backend."""

    async def run_triage(
        self,
        project: ProjectConfig,
        prompt: str,
        json_schema: str,
    ) -> dict[str, Any]:
        raw = await self._run_codex_exec(
            project,
            prompt,
            json_schema,
            sandbox_mode="read-only",
        )
        return extract_json_object(raw)

    async def generate_initial_reply(
        self,
        project: ProjectConfig,
        teacher_message: str,
        task_summary: str,
    ) -> AgentOutput:
        await sync_workspace(project)
        prompt = render_reply_prompt(project, teacher_message, task_summary)
        sandbox = "read-only" if project.agent_exec_mode == "plan" else "workspace-write"
        raw = await self._run_codex_exec(project, prompt, REPLY_JSON_SCHEMA, sandbox_mode=sandbox)
        parsed = extract_json_object(raw)
        return self._build_agent_output(parsed, None, raw, project.workspace_dir)

    async def revise_reply(
        self,
        project: ProjectConfig,
        task: TaskRecord,
        user_feedback: str,
    ) -> AgentOutput:
        prompt = build_revision_fallback_prompt(project, task, user_feedback)
        sandbox = "read-only" if project.agent_exec_mode == "plan" else "workspace-write"
        raw = await self._run_codex_exec(project, prompt, REPLY_JSON_SCHEMA, sandbox_mode=sandbox)
        parsed = extract_json_object(raw)
        return self._build_agent_output(parsed, None, raw, project.workspace_dir)

    async def _run_codex_exec(
        self,
        project: ProjectConfig,
        prompt: str,
        json_schema: str,
        *,
        sandbox_mode: str,
    ) -> str:
        with tempfile.TemporaryDirectory(prefix="qq-thesis-codex-") as tmp_dir:
            tmp_path = Path(tmp_dir)
            schema_file = tmp_path / "schema.json"
            out_file = tmp_path / "last_message.txt"
            schema_file.write_text(json_schema, encoding="utf-8")

            cmd = [
                self.binary,
                "exec",
                "--sandbox",
                sandbox_mode,
                "--output-schema",
                str(schema_file),
                "--output-last-message",
                str(out_file),
            ]
            if project.agent_model:
                cmd.extend(["--model", project.agent_model])
            cmd.extend(project.agent_extra_args)
            cmd.append(prompt)

            stdout = await self._exec_cmd(cmd, cwd=project.workspace_dir)
            if out_file.exists():
                return out_file.read_text(encoding="utf-8").strip()
            return stdout


class OpenCodeBackend(BaseAgentBackend):
    """OpenCode CLI (`opencode run --format json`) backend."""

    async def run_triage(
        self,
        project: ProjectConfig,
        prompt: str,
        json_schema: str,
    ) -> dict[str, Any]:
        full_prompt = f"{prompt}\n\n请严格输出符合以下 JSON Schema 的结果：\n{json_schema}"
        cmd = self._build_cmd(project, full_prompt)
        stdout = await self._exec_cmd(cmd, cwd=project.workspace_dir)
        parsed, _ = extract_opencode_ndjson_payload(stdout)
        return parsed

    async def generate_initial_reply(
        self,
        project: ProjectConfig,
        teacher_message: str,
        task_summary: str,
    ) -> AgentOutput:
        await sync_workspace(project)
        prompt = render_reply_prompt(project, teacher_message, task_summary)
        cmd = self._build_cmd(project, prompt)
        stdout = await self._exec_cmd(cmd, cwd=project.workspace_dir)
        parsed, session_id = extract_opencode_ndjson_payload(stdout)
        return self._build_agent_output(parsed, session_id, stdout, project.workspace_dir)

    async def revise_reply(
        self,
        project: ProjectConfig,
        task: TaskRecord,
        user_feedback: str,
    ) -> AgentOutput:
        if task.agy_conversation_id:
            resume_prompt = (
                f"学生对上一版给老师的回复草稿提出了以下修改意见：\n{user_feedback}\n\n"
                "请按要求修改，并严格返回包含 `reply_to_teacher` 和 `notes_for_me` 的 JSON。"
            )
            cmd = self._build_cmd(project, resume_prompt, session_id=task.agy_conversation_id)
            try:
                stdout = await self._exec_cmd(cmd, cwd=project.workspace_dir)
                parsed, session_id = extract_opencode_ndjson_payload(stdout)
                return self._build_agent_output(parsed, session_id, stdout, project.workspace_dir)
            except Exception as exc:
                logger.warning(
                    "opencode --session failed for task #%s (%s); falling back to fresh prompt",
                    task.id,
                    exc,
                )

        fallback_prompt = build_revision_fallback_prompt(project, task, user_feedback)
        cmd = self._build_cmd(project, fallback_prompt)
        stdout = await self._exec_cmd(cmd, cwd=project.workspace_dir)
        parsed, session_id = extract_opencode_ndjson_payload(stdout)
        return self._build_agent_output(parsed, session_id, stdout, project.workspace_dir)

    def _build_cmd(
        self,
        project: ProjectConfig,
        prompt: str,
        *,
        session_id: str | None = None,
    ) -> list[str]:
        cmd = [self.binary, "run", "--format", "json"]
        if session_id:
            cmd.extend(["--session", session_id])
        if project.agent_model:
            cmd.extend(["--model", project.agent_model])
        cmd.extend(project.agent_extra_args)
        cmd.append(prompt)
        return cmd


class CustomCliBackend(BaseAgentBackend):
    """Generic custom CLI backend configured via `project.custom_command`."""

    async def run_triage(
        self,
        project: ProjectConfig,
        prompt: str,
        json_schema: str,
    ) -> dict[str, Any]:
        stdout = await self._run_custom(project, prompt, json_schema)
        return extract_json_object(stdout)

    async def generate_initial_reply(
        self,
        project: ProjectConfig,
        teacher_message: str,
        task_summary: str,
    ) -> AgentOutput:
        await sync_workspace(project)
        prompt = render_reply_prompt(project, teacher_message, task_summary)
        stdout = await self._run_custom(project, prompt, REPLY_JSON_SCHEMA)
        parsed = extract_json_object(stdout)
        return self._build_agent_output(parsed, None, stdout, project.workspace_dir)

    async def revise_reply(
        self,
        project: ProjectConfig,
        task: TaskRecord,
        user_feedback: str,
    ) -> AgentOutput:
        prompt = build_revision_fallback_prompt(project, task, user_feedback)
        stdout = await self._run_custom(project, prompt, REPLY_JSON_SCHEMA)
        parsed = extract_json_object(stdout)
        return self._build_agent_output(parsed, None, stdout, project.workspace_dir)

    async def _run_custom(self, project: ProjectConfig, prompt: str, json_schema: str) -> str:
        if not project.custom_command:
            raise ValueError(
                f"Project '{project.id}' uses custom provider but custom_command is empty"
            )

        with tempfile.TemporaryDirectory(prefix="qq-thesis-custom-") as tmp_dir:
            schema_file = Path(tmp_dir) / "schema.json"
            schema_file.write_text(json_schema, encoding="utf-8")

            cmd: list[str] = []
            has_prompt = False
            for token in project.custom_command:
                if "{prompt}" in token:
                    has_prompt = True
                cmd.append(
                    token.replace("{prompt}", prompt).replace("{schema_file}", str(schema_file))
                )
            if not has_prompt:
                cmd.append(prompt)

            return await self._exec_cmd(cmd, cwd=project.workspace_dir)


class MultiAgentRunner:
    """Routes triage, generation, and revisions to each project's configured AI CLI backend."""

    def __init__(self, global_cfg: GlobalConfig) -> None:
        self.global_cfg = global_cfg

    def get_backend(self, project: ProjectConfig) -> BaseAgentBackend:
        """Resolve the appropriate backend instance for the given project."""
        provider = project.agent_provider or self.global_cfg.agent_provider
        binary = (
            project.agent_bin
            or self.global_cfg.agent_bin
            or DEFAULT_PROVIDER_BINS.get(provider, "")
        )
        timeout = self.global_cfg.agent_timeout_seconds

        if provider == "agy":
            return AgyBackend(binary=binary or "agy", timeout_seconds=timeout)
        if provider == "codex":
            return CodexBackend(binary=binary or "codex", timeout_seconds=timeout)
        if provider == "opencode":
            return OpenCodeBackend(binary=binary or "opencode", timeout_seconds=timeout)
        if provider == "custom":
            exe = binary or (project.custom_command[0] if project.custom_command else "custom")
            return CustomCliBackend(binary=exe, timeout_seconds=timeout)
        raise ValueError(f"Unsupported agent provider: {provider}")

    async def run_triage(
        self,
        project: ProjectConfig,
        prompt: str,
        json_schema: str,
    ) -> dict[str, Any]:
        return await self.get_backend(project).run_triage(project, prompt, json_schema)

    async def generate_initial_reply(
        self,
        project: ProjectConfig,
        teacher_message: str,
        task_summary: str,
    ) -> AgentOutput:
        return await self.get_backend(project).generate_initial_reply(
            project, teacher_message, task_summary
        )

    async def revise_reply(
        self,
        project: ProjectConfig,
        task: TaskRecord,
        user_feedback: str,
    ) -> AgentOutput:
        return await self.get_backend(project).revise_reply(project, task, user_feedback)
