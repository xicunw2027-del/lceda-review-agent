#!/bin/bash
cd "$(dirname "$0")"
echo "正在启动 LCEDA Review Agent 图形界面工作台..."
uv run lceda-review ui
