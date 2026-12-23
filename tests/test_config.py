"""Tests for multi-project configuration loading and routing."""

from pathlib import Path

import pytest

from qq_thesis_bot.config import load_config


def test_load_multi_project_config(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("ONEBOT_WS_URL=ws://127.0.0.1:3002\nLOG_LEVEL=DEBUG\n", encoding="utf-8")

    projects_file = tmp_path / "projects.yaml"
    projects_file.write_text(
        """
projects:
  - id: thesis-a
    name: "毕设A"
    workspace_dir: "/srv/a"
    group_ids: [1001]
    teacher_qq_ids: [2001]
    main_qq_id: 3001
    student_name: "张三"
  - id: thesis-b
    name: "毕设B"
    workspace_dir: "/srv/b"
    group_ids: [1002]
    teacher_qq_ids: [2002]
    main_qq_id: 3001
    student_name: "张三"
""",
        encoding="utf-8",
    )

    cfg = load_config(env_path=env_file, projects_path=projects_file)
    assert cfg.global_cfg.onebot_ws_url == "ws://127.0.0.1:3002"
    assert len(cfg.projects) == 2
    assert [p.id for p in cfg.find_projects_for_group_teacher(1001, 2001)] == ["thesis-a"]
    assert cfg.find_projects_for_group_teacher(1001, 9999) == []
    assert len(cfg.find_projects_for_main_qq(3001)) == 2


def test_duplicate_project_ids_rejected(tmp_path: Path) -> None:
    projects_file = tmp_path / "projects.yaml"
    projects_file.write_text(
        """
projects:
  - id: dup
    name: "A"
    workspace_dir: "/srv/a"
    group_ids: [1]
    teacher_qq_ids: [2]
    main_qq_id: 3
    student_name: "张三"
  - id: dup
    name: "B"
    workspace_dir: "/srv/b"
    group_ids: [4]
    teacher_qq_ids: [5]
    main_qq_id: 3
    student_name: "张三"
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate project id"):
        load_config(projects_path=projects_file)
