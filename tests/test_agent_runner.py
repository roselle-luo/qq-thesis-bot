"""Tests for pluggable multi-agent CLI backends (agy, codex, opencode, custom)."""

import json
from pathlib import Path
from unittest.mock import AsyncMock

from qq_thesis_bot.agent_runner import (
    CodexBackend,
    CustomCliBackend,
    MultiAgentRunner,
    OpenCodeBackend,
    extract_opencode_ndjson_payload,
)
from qq_thesis_bot.config import GlobalConfig, ProjectConfig
from qq_thesis_bot.storage import TaskRecord


def _make_project(tmp_path: Path, **overrides: object) -> ProjectConfig:
    data: dict[str, object] = {
        "id": "p1",
        "name": "测试毕设",
        "workspace_dir": tmp_path,
        "group_ids": [1001],
        "teacher_qq_ids": [2001],
        "main_qq_id": 3001,
        "student_name": "张三",
        "git_auto_pull": False,
    }
    data.update(overrides)
    return ProjectConfig.model_validate(data)


def test_legacy_agy_project_fields_migrated(tmp_path: Path) -> None:
    proj = _make_project(tmp_path, agy_exec_mode="accept-edits", agy_model="gemini-2.5-pro")
    assert proj.agent_exec_mode == "accept-edits"
    assert proj.agent_model == "gemini-2.5-pro"


def test_opencode_ndjson_payload_parser() -> None:
    ndjson = "\n".join(
        [
            json.dumps({"type": "step_start", "sessionID": "ses_abc123"}),
            json.dumps(
                {
                    "type": "text",
                    "sessionID": "ses_abc123",
                    "part": {"text": '{"reply_to_teacher": "收到", "notes_for_me": "ok"}'},
                }
            ),
        ]
    )
    parsed, sid = extract_opencode_ndjson_payload(ndjson)
    assert sid == "ses_abc123"
    assert parsed["reply_to_teacher"] == "收到"


async def test_codex_backend_uses_sandbox_and_schema(tmp_path: Path) -> None:
    backend = CodexBackend(binary="codex")
    proj = _make_project(tmp_path, agent_provider="codex", agent_exec_mode="plan")

    async def fake_exec(cmd: list[str], cwd: Path) -> str:
        assert cmd[0] == "codex"
        assert "exec" in cmd
        assert "--sandbox" in cmd
        assert cmd[cmd.index("--sandbox") + 1] == "read-only"
        out_path = Path(cmd[cmd.index("--output-last-message") + 1])
        out_path.write_text(
            json.dumps({"reply_to_teacher": "Codex回复", "notes_for_me": "已核对"}),
            encoding="utf-8",
        )
        return ""

    backend._exec_cmd = fake_exec  # type: ignore[method-assign]
    res = await backend.run_triage(proj, "prompt", '{"type": "object"}')
    assert res["reply_to_teacher"] == "Codex回复"


async def test_opencode_backend_session_resume_and_fallback(tmp_path: Path) -> None:
    backend = OpenCodeBackend(binary="opencode")
    proj = _make_project(tmp_path, agent_provider="opencode")
    task = TaskRecord(
        id=1,
        project_id="p1",
        group_id=1001,
        teacher_qq=2001,
        main_qq=3001,
        teacher_message="请补充实验",
        task_summary="补充实验",
        task_type="code_or_doc_change",
        status="ready",
        version=1,
        latest_reply="旧回复",
        latest_notes="",
        agy_conversation_id="ses_old",
        created_at="",
        updated_at="",
    )
    fallback_ndjson = json.dumps(
        {
            "type": "text",
            "sessionID": "ses_new",
            "part": {"text": '{"reply_to_teacher": "新回复", "notes_for_me": "已修改"}'},
        }
    )
    mock_exec = AsyncMock(side_effect=[RuntimeError("session expired"), fallback_ndjson])
    backend._exec_cmd = mock_exec  # type: ignore[method-assign]

    out = await backend.revise_reply(proj, task, "语气更礼貌")
    assert out.reply_to_teacher == "新回复"
    assert out.conversation_id == "ses_new"
    assert mock_exec.call_count == 2


async def test_custom_cli_backend_substitutes_placeholders(tmp_path: Path) -> None:
    backend = CustomCliBackend(binary="my-ai")
    proj = _make_project(
        tmp_path,
        agent_provider="custom",
        custom_command=["my-ai", "--schema", "{schema_file}", "--prompt", "{prompt}"],
    )

    async def fake_exec(cmd: list[str], cwd: Path) -> str:
        assert cmd[0] == "my-ai"
        assert Path(cmd[2]).exists()
        assert cmd[4] == "triage prompt"
        return '{"is_new_requirement": true}'

    backend._exec_cmd = fake_exec  # type: ignore[method-assign]
    res = await backend.run_triage(proj, "triage prompt", '{"type": "object"}')
    assert res["is_new_requirement"] is True


def test_multi_agent_runner_routes_per_project_provider(tmp_path: Path) -> None:
    runner = MultiAgentRunner(GlobalConfig(agent_provider="agy"))
    p_default = _make_project(tmp_path, id="p-agy")
    p_codex = _make_project(tmp_path, id="p-codex", agent_provider="codex")
    p_opencode = _make_project(tmp_path, id="p-oc", agent_provider="opencode")

    assert runner.get_backend(p_default).binary == "agy"
    assert isinstance(runner.get_backend(p_codex), CodexBackend)
    assert isinstance(runner.get_backend(p_opencode), OpenCodeBackend)
