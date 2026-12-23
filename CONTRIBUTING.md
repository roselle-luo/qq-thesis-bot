# Contributing to qq-thesis-bot

感谢你对 `qq-thesis-bot` 的兴趣！

## 开发环境搭建

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

## 代码规范与测试

提交 PR 前请确保以下命令全部通过：

```bash
ruff check src tests
pytest -v
```

## Commit 规范

请使用 Conventional Commits（如 `feat(core): ...`、`fix(onebot): ...`、`docs: ...`、`test: ...`）。
