"""Tests for main-account DM revision handler."""

from pathlib import Path

from qq_thesis_bot.config import AppConfig, GlobalConfig, ProjectConfig
from qq_thesis_bot.revision_handler import RevisionHandler, format_draft_messages
from qq_thesis_bot.storage import TaskStorage


def _make_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        global_cfg=GlobalConfig(db_path=tmp_path / "bot.db"),
        projects=[
            ProjectConfig(
                id="thesis-a",
                name="本科毕设",
                workspace_dir=tmp_path,
                group_ids=[1001],
                teacher_qq_ids=[2001],
                main_qq_id=3001,
                student_name="张三",
            )
        ],
    )


async def test_revision_handler_commands_and_security(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    storage = TaskStorage(cfg.global_cfg.db_path)
    sent_dms: list[tuple[int, str]] = []
    queued: list[tuple[int, str]] = []

    async def send_dm(uid: int, text: str) -> None:
        sent_dms.append((uid, text))

    async def enqueue_rev(task_id: int, fb: str) -> None:
        queued.append((task_id, fb))

    handler = RevisionHandler(cfg, storage, send_dm, enqueue_rev)
    try:
        # Non-main QQ is silently ignored
        await handler.handle_private_message(9999, "hello")
        assert sent_dms == []

        task = storage.create_task(
            project_id="thesis-a",
            group_id=1001,
            teacher_qq=2001,
            main_qq=3001,
            teacher_message="请汇报进度",
            task_summary="汇报进度",
            task_type="qa_progress",
        )
        updated = storage.update_task_result(
            task.id,
            reply_text="老师好，目前已完成核心模块。",
            notes_text="已核对进度",
        )

        header, clean_reply = format_draft_messages(cfg.projects[0], updated)
        assert "任务 #1 (v1)" in header
        assert clean_reply == "老师好，目前已完成核心模块。"

        # Plain text routes to latest active task
        await handler.handle_private_message(3001, "加上周五前联调")
        assert queued == [(task.id, "加上周五前联调")]

        # /show returns clean reply
        await handler.handle_private_message(3001, f"/show {task.id}")
        assert sent_dms[-1] == (3001, "老师好，目前已完成核心模块。")

        # /done marks task completed
        await handler.handle_private_message(3001, "/done")
        done_task = storage.get_task(task.id)
        assert done_task is not None and done_task.status == "done"
    finally:
        storage.close()
