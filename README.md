# LCEDA Review Agent（嘉立创 EDA 智能审图与一键修复助手）

> 面向 **嘉立创 EDA 专业版（≥ V4.1.70）** 的 AI 驱动原理图 & PCB 逻辑审图、DFM 合规检查与编辑器闭环修复 Agent。
> 参赛赛道：**嘉立创 EDA AI 驱动硬件开发工具生态热身赛 · AI Agent 赛道**

---

## 为什么做这个项目？

传统 EDA 自带的 ERC / DRC 只能检查物理层面的“开路、短路、线距违规”，却无法发现硬件设计中最容易导致**第一版打样翻车**或**SMT 贴片白花冤枉钱**的工程逻辑问题：

- **电路逻辑坑**：USB-C 接口 CC 引脚漏接 5.1kΩ 下拉电阻（插 C-to-C 线完全不供电）、I2C 总线忘加上拉电阻、DCDC 反馈分压电阻算错导致输出电压烧芯片、MCU 电源引脚缺去耦电容、关键控制脚（RESET / BOOT / EN）悬空。
- **嘉立创制造与成本坑**：误选非立创基础库阻容导致 SMT 换料费飙升、板框尺寸踩到免费打样红线、丝印与焊盘冲突。

**LCEDA Review Agent** 采用 **「`.eprj3` 确定性解析 + 硬件规则引擎 + LLM 深度电路审查 + `LCEDA-Pro` CLI 实时联动」** 三层架构，提供 **零命令行图形界面工作台（`lceda-review ui`）**、**CLI 命令行** 与 **标准 MCP Server**，实现从静态检查到编辑器内高亮定位、一键修复与复跑验证的完整闭环。

## 效果预览（图形界面工作台实机截图）

![LCEDA Review Agent 图形界面工作台实机审图效果](docs/images/workbench-ai-review.png)

> 顶部实时显示嘉立创 EDA V4.1.123 连接状态与当前接入的 AI 模型；点击每条缺陷上的 **「📍 在嘉立创 EDA 中定位」** 可自动切换原理图页并缩放到问题器件，点击 **「⚡ 一键自动修复并校验」** 自动写回 `.eprj3` 并通过官方 `format validate` 校验。

---

## 核心架构

```text
  [.eprj3 / .epro2 工程]
           │
           ▼
  ① V3 日志解析与电路图谱层 (parser/)
     ├─ 按 ticket 归并最终一致性状态
     └─ 提取 BOM 器件表 / 引脚连接网表 / 电源树 / PCB 几何信息
           │
           ▼
  ② 混合审图引擎层 (rules/ + agent/)
     ├─ 确定性硬件规则库：电源/接口/去耦/分压计算/嘉立创 DFM & 基础库
     └─ LLM 深度电路 Review Agent：结合网表与器件型号推理复杂逻辑隐患
           │
           ▼
  ③ LCEDA-Pro CLI 闭环执行层 (cli_bridge/ + report/)
     ├─ 调用 LCEDA-Pro 在编辑器中高亮定位问题器件与网络
     ├─ 支持一键修复属性/参数/批注，并调用 `format validate` 校验落盘
     ├─ 自动复跑 `eda.sch_Drc.check()` 验证修复结果
     └─ 生成 Markdown / HTML / JSON 审图报告
```

---

## 目标验收表

| 编号 | 验收维度 | 目标描述 | 验收标准 | 当前状态 |
| :--- | :--- | :--- | :--- | :--- |
| G1 | `.eprj3` 真实解析 | 解析嘉立创 EDA V3 日志文档，支持最终一致性合并与网表构建 | 单元测试全通过，能无损解析官方校验通过的 `.eprj3` 工程 | ✅ 已完成 |
| G2 | 确定性硬件规则审查 | 内置 ≥ 8 条高频电路逻辑与嘉立创 DFM/SMT 规则（已实现 9 条） | 对 3 个典型“埋坑”测试工程的已知缺陷检出率 100%，零误报 | ✅ 已完成 |
| G3 | AI Agent 深度审图 | 接入主流大模型（OpenAI 兼容 / DeepSeek / Gemini 等），基于网表做电路级逻辑审查 | 输出结构化分级缺陷、电路原理解释与可执行修复建议 | ✅ 已完成 |
| G4 | `LCEDA-Pro` CLI 闭环联动 | 自动发现本机 `LCEDA-Pro` CLI，支持 `doctor`、打开工程、编辑器高亮定位、修复与复跑验证 | 在嘉立创 EDA 专业版（V4.1.123）实测连通并可复现 | ✅ 已完成 |
| G5 | 可运行测试案例 | 提供 ≥ 3 个完整 `.eprj3` 测试工程（MCU 最小系统、Type-C DCDC 电源板、SMT 合规测试板） | 全部通过自动化单元测试并可一键运行 `lceda-review` 复现 | ✅ 已完成 |
| G6 | 多格式报告与演示 | 输出终端彩色摘要 + Markdown / HTML / JSON 可视化审图报告 | 已提供 4 份实测 Markdown/HTML 演示报告；待补录演示视频 | 🚧 待录演示 |

---

## 审图报告演示（实测输出）

以下报告均由 `lceda-review review --ai`（确定性规则引擎 + `deepseek-ai/DeepSeek-V4.1-Flash` 实测）生成，点击 Markdown 可在 GitHub 直接浏览：

| 演示工程 | 场景说明 | Markdown 报告（在线预览） | HTML 可视化报告 |
| :--- | :--- | :--- | :--- |
| **真实工程：`ESP32-C3_Codex_Usage_Display_V1`** | 嘉立创 EDA V4.1.123 真实 `.eprj3` 工程（12 器件 / 12 网络） | [esp32_c3_real_project_report.md](docs/demo-reports/esp32_c3_real_project_report.md) | [esp32_c3_real_project_report.html](docs/demo-reports/esp32_c3_real_project_report.html) |
| **Case 1：`case1_mcu_minsys`** | STM32 最小系统板（去耦缺失、I2C 缺上拉、引脚悬空、晶振/ESD 隐患） | [case1_mcu_minsys_report.md](docs/demo-reports/case1_mcu_minsys_report.md) | [case1_mcu_minsys_report.html](docs/demo-reports/case1_mcu_minsys_report.html) |
| **Case 2：`case2_usbc_buck`** | Type-C + TPS54331 电源板（CC 5.1kΩ 错误、反馈分压 8.8V 烧板风险，支持一键修复） | [case2_usbc_buck_report.md](docs/demo-reports/case2_usbc_buck_report.md) | [case2_usbc_buck_report.html](docs/demo-reports/case2_usbc_buck_report.html) |
| **Case 3：`case3_smt_dfm`** | 嘉立创打样与 SMT 成本测试板（超 10×10cm、3mil 线宽、丝印压焊盘、立创基础库平替） | [case3_smt_dfm_report.md](docs/demo-reports/case3_smt_dfm_report.md) | [case3_smt_dfm_report.html](docs/demo-reports/case3_smt_dfm_report.html) |

---

## 快速开始

### 环境要求
- Python `>= 3.11`（推荐使用 [`uv`](https://docs.astral.sh/uv/)）
- 嘉立创 EDA 专业版桌面客户端 `>= V4.1.70`（用于 CLI 实时联动、高亮与格式校验）

### 安装与运行
```bash
# 1. 安装依赖
uv sync --extra dev

# 2. 零命令行图形界面工作台（推荐！Mac 也可直接双击根目录「启动审图助手.command」）
uv run lceda-review ui

# 3. 命令行模式（适合脚本与 CI/CD）
uv run lceda-review doctor
uv run lceda-review review examples/case1_mcu_minsys --output report.md
uv run lceda-review highlight examples/case1_mcu_minsys --designator U1
uv run lceda-review fix examples/case2_usbc_buck --apply
```

### 配置 AI 模型（支持硅基流动 / DeepSeek / OpenAI / Gemini，自动读取 `.env`）
```bash
cp .env.example .env
# 在 .env 中填入你的 API Key（.env 已被 .gitignore 忽略，不会泄露密钥）
# 默认示例为硅基流动 (https://api.siliconflow.cn/v1) + deepseek-ai/DeepSeek-V4.1-Flash
```

### MCP Server 与 Agent Skill 接入
本项目内置标准 stdio MCP Server（[SKILL.md](SKILL.md)），可直接接入 Antigravity / Claude Code / Cursor：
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

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
