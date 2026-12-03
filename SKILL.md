---
name: lceda-review-agent
description: AI-powered schematic & PCB design review, live editor highlighting, and safe V3 auto-fix for JLCEDA Pro (.eprj3 & LCEDA-Pro CLI).
---

# LCEDA Review Agent Skill

当用户需要审查 **嘉立创 EDA 专业版（`.eprj3` / `.epro2`）** 原理图或 PCB 设计、检查硬件电路逻辑坑（MCU 去耦、DCDC 反馈分压、USB-C CC 5.1kΩ、I2C 上拉、嘉立创免费打样/SMT 基础库成本），或在运行中的嘉立创 EDA 客户端里高亮定位与一键修复问题器件时，使用本 Skill。

## 环境要求
- Python `>= 3.11` 与 `uv`
- 嘉立创 EDA 专业版桌面客户端 `>= V4.1.70`（用于实时高亮、DRC 与 `format validate`）

## 命令行用法

```bash
# 1. 检测本机嘉立创 EDA CLI 与活动会话
uv run lceda-review doctor

# 2. 对工程执行规则引擎 + 大模型深度审图，并生成可视化报告
uv run lceda-review review <project_dir> --ai -o report.md --html report.html

# 3. 在运行中的嘉立创 EDA 编辑器中高亮并缩放到问题器件
uv run lceda-review highlight <project_dir> -d U1 -d R2

# 4. 预览或一键修复可自动修正的缺陷，并调用官方 format validate 校验
uv run lceda-review fix <project_dir> --apply --validate
```

## MCP Server 接入配置

在支持 MCP 的 AI 编程工具（Antigravity / Claude Code / Cursor）中添加：

```json
{
  "mcpServers": {
    "lceda-review-agent": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/lceda-review-agent", "lceda-review", "mcp"]
    }
  }
}
```

提供以下 4 个 MCP 工具：
- `lceda_doctor`：检测 `LCEDA-Pro` CLI 与桌面桥接会话；
- `lceda_review_project`：解析 `.eprj3` / `.epro2`，运行 9 条硬件/DFM 规则 + 可选 LLM 深度审查；
- `lceda_highlight_components`：在运行中的嘉立创 EDA 编辑器内高亮并缩放定位问题器件；
- `lceda_fix_project`：预览或执行 V3 日志安全修复写回并调用 `format validate`。
