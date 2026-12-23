"""Main application orchestrating OneBot events, debounced triage, and serial agy queue."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from qq_thesis_bot.agy_runner import AgyRunner
from qq_thesis_bot.config import AppConfig, ProjectConfig
from qq_thesis_bot.onebot_client import OneBotClient, ParsedMessage
from qq_thesis_bot.revision_handler import RevisionHandler, format_draft_messages
from qq_thesis_bot.storage import TaskStorage
from qq_thesis_bot.triage import MessageDebouncer, triage_messages

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class QueuedJob:
    """Unit of work processed serially by the agy worker."""

    kind: str  # "initial" | "revision"
    project: ProjectConfig
    task_id: int
    feedback: str = ""


class ThesisBotApp:
    """Top-level async application wiring all bot components."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.storage = TaskStorage(config.global_cfg.db_path)
        self.runner = AgyRunner(
            agy_bin=config.global_cfg.agy_bin,
            timeout_seconds=config.global_cfg.agy_timeout_seconds,
        )
        self.onebot = OneBotClient(
            ws_url=config.global_cfg.onebot_ws_url,
            access_token=config.global_cfg.onebot_access_token,
            on_message=self.on_onebot_message,
        )
        self.debouncer = MessageDebouncer(on_flush=self.on_debounced_teacher_messages)
        self.revision_handler = RevisionHandler(
            config=config,
            storage=self.storage,
            send_dm=self.onebot.send_private_msg,
            enqueue_revision=self.enqueue_revision,
        )
        self.queue: asyncio.Queue[QueuedJob] = asyncio.Queue()

    async def on_onebot_message(self, msg: ParsedMessage) -> None:
        """Route incoming OneBot group or private messages."""
        if msg.message_type == "private":
            await self.revision_handler.handle_private_message(msg.user_id, msg.raw_text)
            return

        if msg.message_type != "group" or msg.group_id is None:
            return

        matched_projects = self.config.find_projects_for_group_teacher(msg.group_id, msg.user_id)
        if not matched_projects:
            return

        if msg.message_id and self.storage.is_message_processed(msg.message_id):
            return
        if msg.message_id:
            self.storage.mark_message_processed(msg.message_id, msg.group_id, msg.user_id)

        for project in matched_projects:
            await self.debouncer.add_message(project, msg.group_id, msg.user_id, msg.raw_text)

    async def on_debounced_teacher_messages(
        self,
        project: ProjectConfig,
        group_id: int,
        teacher_qq: int,
        combined_text: str,
    ) -> None:
        """Run triage on merged advisor messages and enqueue agy generation if needed."""
        try:
            decision = await triage_messages(project, combined_text, self.runner)
        except Exception:
            logger.exception("Triage failed for project %s", project.id)
            return

        logger.info(
            "Triage [%s] should_process=%s reason=%s",
            project.id,
            decision.should_process,
            decision.reason,
        )
        if not decision.should_process:
            return

        task = self.storage.create_task(
            project_id=project.id,
            group_id=group_id,
            teacher_qq=teacher_qq,
            main_qq=project.main_qq_id,
            teacher_message=combined_text,
            task_summary=decision.task_summary,
            task_type=decision.task_type,
            status="queued",
        )
        await self.queue.put(QueuedJob(kind="initial", project=project, task_id=task.id))

    async def enqueue_revision(self, task_id: int, feedback: str) -> None:
        """Enqueue a user-requested revision for an existing task."""
        task = self.storage.get_task(task_id)
        if task is None:
            return
        project = self.config.get_project(task.project_id)
        if project is None:
            return
        self.storage.update_task_status(task.id, "revising")
        await self.queue.put(
            QueuedJob(kind="revision", project=project, task_id=task.id, feedback=feedback)
        )

    async def worker_loop(self) -> None:
        """Serially process queued agy jobs and send drafts to main_qq_id."""
        while True:
            job = await self.queue.get()
            try:
                task = self.storage.get_task(job.task_id)
                if task is None:
                    continue
                self.storage.update_task_status(task.id, "running")

                if job.kind == "initial":
                    output = await self.runner.generate_initial_reply(
                        job.project,
                        task.teacher_message,
                        task.task_summary,
                    )
                else:
                    output = await self.runner.revise_reply(job.project, task, job.feedback)

                updated = self.storage.update_task_result(
                    task.id,
                    reply_text=output.reply_to_teacher,
                    notes_text=output.notes_for_me,
                    agy_conversation_id=output.conversation_id,
                    user_feedback=job.feedback,
                    status="ready",
                )
                header_msg, reply_msg = format_draft_messages(job.project, updated)
                await self.onebot.send_private_msg(updated.main_qq, header_msg)
                if reply_msg:
                    await self.onebot.send_private_msg(updated.main_qq, reply_msg)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Worker failed for task #%s", job.task_id)
                self.storage.update_task_status(job.task_id, "failed")
                task = self.storage.get_task(job.task_id)
                if task is not None:
                    await self.onebot.send_private_msg(
                        task.main_qq,
                        f"[毕设助手] 任务 #{task.id} 处理失败：{exc}",
                    )
            finally:
                self.queue.task_done()

    async def run(self) -> None:
        """Start the OneBot client and serial worker until cancelled."""
        worker_task = asyncio.create_task(self.worker_loop())
        try:
            await self.onebot.run_forever()
        finally:
            worker_task.cancel()
            await self.debouncer.cancel_all()
            await self.onebot.close()
            self.storage.close()
