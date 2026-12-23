"""Backward-compatible re-exports for legacy agy_runner imports."""

from qq_thesis_bot.agent_runner import (
    REPLY_JSON_SCHEMA,
    AgentOutput,
    AgyBackend,
    extract_agy_json_payload,
    sanitize_teacher_reply,
    strip_code_fences,
)

AgyOutput = AgentOutput
AgyRunner = AgyBackend
extract_json_payload = extract_agy_json_payload

__all__ = [
    "REPLY_JSON_SCHEMA",
    "AgyOutput",
    "AgyRunner",
    "extract_json_payload",
    "sanitize_teacher_reply",
    "strip_code_fences",
]
