"""Tests for SQLite TaskStorage."""

from pathlib import Path

from qq_thesis_bot.storage import TaskStorage


def test_message_dedup_and_task_lifecycle(tmp_path: Path) -> None:
    storage = TaskStorage(tmp_path / "bot.db")
    try:
        assert not storage.is_message_processed("msg-1")
        storage.mark_message_processed("msg-1", 1001, 2001)
        assert storage.is_message_processed("msg-1")

        task = storage.create_task(
            project_id="thesis-a",
            group_id=1001,
            teacher_qq=2001,
            main_qq=3001,
            teacher_message="请把第三章实验补一下",
            task_summary="补充第三章实验",
            task_type="code_or_doc_change",
        )
        assert task.version == 0
        assert task.status == "queued"

        v1 = storage.update_task_result(
            task.id,
            reply_text="老师好，第三章实验已补充。",
            notes_text="参考了 README",
            agy_conversation_id="conv-123",
        )
        assert v1.version == 1
        assert v1.status == "ready"
        assert v1.agy_conversation_id == "conv-123"

        v2 = storage.update_task_result(
            task.id,
            reply_text="老师好，第三章实验将在本周五前补充完成。",
            notes_text="已按要求调整语气",
            user_feedback="改成周五前完成",
        )
        assert v2.version == 2
        revs = storage.get_task_revisions(task.id)
        assert [r.version for r in revs] == [1, 2]
        assert revs[1].user_feedback == "改成周五前完成"

        active = storage.get_latest_active_task(3001)
        assert active is not None and active.id == task.id

        storage.update_task_status(task.id, "done")
        assert storage.get_latest_active_task(3001) is None
    finally:
        storage.close()
