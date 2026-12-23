"""Main-account private message handler for draft delivery and multi-round revisions."""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable

from qq_thesis_bot.config import AppConfig, ProjectConfig
from qq_thesis_bot.storage import TaskRecord, TaskStorage

logger = logging.getLogger(__name__)

TASK_FEEDBACK_RE = re.compile(r"^#(\d+)\s+(.+)$", re.DOTALL)
SHOW_CMD_RE = re.compile(r"^/show\s+(\d+)$")
DONE_CMD_RE = re.compile(r"^/done(?:\s+(\d+))?$")


def format_draft_messages(project: ProjectConfig, task: TaskRecord) -> tuple[str, str]:
    """Return (header_and_notes_msg, clean_copyable_reply_msg) for main-account DM."""
    header = (
        f"[毕设助手] 任务 #{task.id} (v{task.version}) | 项目: {project.name}\n"
        f"摘要: {task.task_summary}\n"
        f"给你参考的说明: {task.latest_notes or '无'}\n"
        "---\n"
        "满意请直接复制下一条发给老师；不满意请直接私信发修改意见，完成后发 /done"
    )
    return header, task.latest_reply


class RevisionHandler:
    """Handles private messages from configured main_qq_id accounts only."""

    def __init__(
        self,
        config: AppConfig,
        storage: TaskStorage,
        send_dm: Callable[[int, str], Awaitable[None]],
        enqueue_revision: Callable[[int, str], Awaitable[None]],
    ) -> None:
        self.config = config
        self.storage = storage
        self.send_dm = send_dm
        self.enqueue_revision = enqueue_revision

    async def handle_private_message(self, sender_id: int, raw_text: str) -> None:
        """Process a private message if sender_id is a configured main_qq_id."""
        owned_projects = self.config.find_projects_for_main_qq(sender_id)
        if not owned_projects:
            logger.debug("Ignored private message from non-main QQ %s", sender_id)
            return

        text = raw_text.strip()
        if not text:
            return

        if text == "/help":
            await self.send_dm(
                sender_id,
                "毕设助手私信指令：\n"
                "- 直接发文字：修改最近一条未完成任务的回复草稿\n"
                "- #<编号> <修改意见>：修改指定任务（如 #3 语气再委婉点）\n"
                "- /list：查看最近 5 条任务\n"
                "- /show <编号>：重新发送某任务的纯正文草稿（方便复制）\n"
                "- /done [编号]：标记任务已完成",
            )
            return

        if text == "/list":
            tasks = self.storage.list_recent_tasks(sender_id, limit=5)
            if not tasks:
                await self.send_dm(sender_id, "暂无任务记录。")
                return
            lines = ["最近任务列表："]
            for t in tasks:
                lines.append(
                    f"#{t.id} [v{t.version}][{t.status}] ({t.project_id}) {t.task_summary}"
                )
            await self.send_dm(sender_id, "\n".join(lines))
            return

        show_match = SHOW_CMD_RE.match(text)
        if show_match:
            task_id = int(show_match.group(1))
            task = self.storage.get_task(task_id)
            if task is None or task.main_qq != sender_id:
                await self.send_dm(sender_id, f"未找到任务 #{task_id}。")
                return
            await self.send_dm(sender_id, task.latest_reply or "(暂无草稿)")
            return

        done_match = DONE_CMD_RE.match(text)
        if done_match:
            if done_match.group(1):
                task_id = int(done_match.group(1))
                task = self.storage.get_task(task_id)
            else:
                task = self.storage.get_latest_active_task(sender_id)
            if task is None or task.main_qq != sender_id:
                await self.send_dm(sender_id, "当前没有可标记完成的活跃任务。")
                return
            self.storage.update_task_status(task.id, "done")
            await self.send_dm(sender_id, f"任务 #{task.id} 已标记为完成。")
            return

        feedback_match = TASK_FEEDBACK_RE.match(text)
        if feedback_match:
            task_id = int(feedback_match.group(1))
            feedback = feedback_match.group(2).strip()
            task = self.storage.get_task(task_id)
            if task is None or task.main_qq != sender_id:
                await self.send_dm(sender_id, f"未找到任务 #{task_id}。")
                return
        else:
            task = self.storage.get_latest_active_task(sender_id)
            if task is None:
                await self.send_dm(
                    sender_id,
                    "当前没有进行中的任务。可发送 /list 查看历史任务，或 /help 查看指令。",
                )
                return
            feedback = text

        await self.send_dm(
            sender_id,
            f"收到，正在根据你的意见修改任务 #{task.id} (当前 v{task.version})...",
        )
        await self.enqueue_revision(task.id, feedback)
