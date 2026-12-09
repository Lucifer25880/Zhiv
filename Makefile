# 需要 make（choco install make）。Windows 上也可以直接用 scripts/dev.ps1。
.PHONY: help install dev lint format type test check

help:
	@echo "install  安装依赖（uv sync）"
	@echo "dev      启动开发服务器（:8000）"
	@echo "lint     ruff 检查"
	@echo "format   ruff 格式化"
	@echo "type     mypy 类型检查"
	@echo "test     pytest"
	@echo "check    lint + type + test"

install:
	uv sync

dev:
	uv run uvicorn --app-dir src zhivai.main:app --reload --port 8000

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff format .
	uv run ruff check --fix .

type:
	uv run mypy src

test:
	uv run pytest

check: lint type test
