"""Tests for AgyRunner output parsing, sanitization, and --resume fallback."""

import json
from pathlib import Path
from unittest.mock import AsyncMock

from qq_thesis_bot.agy_runner import AgyRunner, extract_json_payload, sanitize_teacher_reply
from qq_thesis_bot.config import ProjectConfig
from qq_thesis_bot.storage import TaskRecord


def test_extract_json_payload_strips_code_fence() -> None:
    raw = json.dumps(
        {
            "conversation_id": "conv-abc",
            "status": "SUCCESS",
            "response": '```json\n{"reply_to_teacher": "您好", "notes_for_me": "已核对"}\n```',
        }
    )
    parsed, conv_id = extract_json_payload(raw)
    assert conv_id == "conv-abc"
    assert parsed["reply_to_teacher"] == "您好"


def test_sanitize_teacher_reply_removes_paths_and_tokens() -> None:
    dirty = (
        "已查看 C:\\secret\\repo\\main.py 和 /srv/projects/thesis/app.py，"
        "密钥 sk-1234567890abcdef1234567890。"
    )
    cleaned = sanitize_teacher_reply(dirty, Path("C:\\secret\\repo"))
    assert "C:\\secret" not in cleaned
    assert "/srv/projects" not in cleaned
    assert "sk-1234567890" not in cleaned


async def test_revise_reply_falls_back_when_resume_fails(tmp_path: Path) -> None:
    runner = AgyRunner()
    project = ProjectConfig(
        id="p1",
        name="测试",
        workspace_dir=tmp_path,
        group_ids=[1],
        teacher_qq_ids=[2],
        main_qq_id=3,
        student_name="张三",
    )
    task = TaskRecord(
        id=1,
        project_id="p1",
        group_id=1,
        teacher_qq=2,
        main_qq=3,
        teacher_message="请补充实验",
        task_summary="补充实验",
        task_type="code_or_doc_change",
        status="ready",
        version=1,
        latest_reply="旧回复",
        latest_notes="",
        agy_conversation_id="conv-expired",
        created_at="",
        updated_at="",
    )

    fallback_json = json.dumps(
        {
            "conversation_id": "conv-new",
            "response": json.dumps(
                {"reply_to_teacher": "新回复", "notes_for_me": "已按意见修改"}
            ),
        }
    )
    mock_exec = AsyncMock(side_effect=[RuntimeError("resume failed"), fallback_json])
    runner._exec_agy = mock_exec  # type: ignore[method-assign]

    out = await runner.revise_reply(project, task, "语气更礼貌")
    assert out.reply_to_teacher == "新回复"
    assert out.conversation_id == "conv-new"
    assert mock_exec.call_count == 2
