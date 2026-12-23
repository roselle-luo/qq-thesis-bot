"""Tests for OneBot event parsing, debouncing, and triage decisions."""

import asyncio
from pathlib import Path

from qq_thesis_bot.config import ProjectConfig
from qq_thesis_bot.onebot_client import parse_onebot_event, split_message
from qq_thesis_bot.triage import MessageDebouncer, TriageDecision


def _sample_project() -> ProjectConfig:
    return ProjectConfig(
        id="p1",
        name="测试毕设",
        workspace_dir=Path("."),
        group_ids=[1001],
        teacher_qq_ids=[2001],
        main_qq_id=3001,
        student_name="张三",
        debounce_seconds=0,
    )


def test_parse_onebot_array_and_cq_formats() -> None:
    arr_event = {
        "post_type": "message",
        "message_type": "group",
        "group_id": 1001,
        "user_id": 2001,
        "message_id": "m1",
        "message": [
            {"type": "reply", "data": {"id": "m0"}},
            {"type": "at", "data": {"qq": "3001"}},
            {"type": "text", "data": {"text": "请发一下开题报告终稿"}},
        ],
    }
    parsed = parse_onebot_event(arr_event)
    assert parsed is not None
    assert parsed.reply_message_id == "m0"
    assert parsed.at_targets == ["3001"]
    assert "请发一下开题报告终稿" in parsed.raw_text

    cq_event = {
        "post_type": "message",
        "message_type": "private",
        "user_id": 3001,
        "message_id": "m2",
        "message": "[CQ:at,qq=all] 明天交材料",
    }
    parsed_cq = parse_onebot_event(cq_event)
    assert parsed_cq is not None
    assert parsed_cq.at_targets == ["all"]


def test_split_message_respects_max_len() -> None:
    text = "第一段\n" * 50
    chunks = split_message(text, max_len=40)
    assert len(chunks) > 1
    assert all(len(c) <= 40 for c in chunks)


async def test_debouncer_merges_consecutive_messages() -> None:
    flushed: list[str] = []

    async def on_flush(project: ProjectConfig, group_id: int, teacher_qq: int, text: str) -> None:
        flushed.append(text)

    proj = _sample_project()
    proj.debounce_seconds = 0.05  # type: ignore[assignment]
    debouncer = MessageDebouncer(on_flush=on_flush)
    await debouncer.add_message(proj, 1001, 2001, "第一句")
    await debouncer.add_message(proj, 1001, 2001, "第二句")
    await asyncio.sleep(0.12)
    assert flushed == ["第一句\n第二句"]


def test_triage_decision_should_process() -> None:
    yes = TriageDecision(
        is_new_requirement=True,
        is_for_me=True,
        needs_feedback=True,
        task_type="qa_progress",
        task_summary="汇报进度",
        reason="明确要求",
    )
    assert yes.should_process is True

    no = TriageDecision(
        is_new_requirement=True,
        is_for_me=False,
        needs_feedback=True,
        task_type="other",
        task_summary="",
        reason="回复其他同学",
    )
    assert no.should_process is False
