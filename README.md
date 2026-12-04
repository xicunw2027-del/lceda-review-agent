# LCEDA Review Agent（嘉立创 EDA 智能审图与一键修复助手）

> 面向 **嘉立创 EDA 专业版（≥ V4.1.70）** 的 AI 驱动原理图 & PCB 逻辑审图、DFM 合规检查与编辑器闭环修复 Agent。
> 参赛赛道：**嘉立创 EDA AI 驱动硬件开发工具生态热身赛 · AI Agent 赛道** ｜ `#嘉立创EDA AI生态热身赛`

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
| G6 | 多格式报告与演示 | 输出终端彩色摘要 + Markdown / HTML / JSON 可视化审图报告 | 已提供 4 份实测 Markdown/HTML 演示报告，并发布完整实操演示视频（[B 站演示视频](https://www.bilibili.com/video/BV1NskWzYE5m/)） | ✅ 已完成 |

---

## 测试案例运行命令与预期结果

仓库 `examples/` 目录内置 **3 个由嘉立创 EDA 专业版 V4.1.123 原生生成、可直接用客户端打开的 `.eprj3` 测试工程**：

| 案例目录 | 测试场景 | 运行命令 | 预期结果 |
| :--- | :--- | :--- | :--- |
| `examples/case1_mcu_minsys` | STM32 最小系统板（异常场景） | `uv run lceda-review review examples/case1_mcu_minsys --no-ai` | 检出 **3 ERROR + 3 WARN**：`PWR-001`（U1 +3V3 缺去耦电容）、`IF-002`×2（I2C1_SCL/SDA 缺上拉）、`MCU-001`×2（NRST/BOOT0 悬空）、`SCH-001`（R99 孤立未连线） |
| `examples/case2_usbc_buck` | USB-C + TPS54331 电源板（异常 + 一键修复闭环） | `uv run lceda-review review examples/case2_usbc_buck --no-ai` <br> `uv run lceda-review fix examples/case2_usbc_buck --apply --validate` | 审图检出 **3 ERROR**：`IF-001`×2（CC1 误用 10kΩ、CC2 漏接下拉）、`PWR-002`（TPS54331 反馈分压预计输出 `8.80V ≠ 3.3V`）；执行一键修复后 `R1→5.1k`、`R2→31.25k`，通过 `LCEDA-Pro format validate`，复跑后该 2 项 ERROR 消除 |
| `examples/case3_smt_dfm` | 嘉立创打样与 SMT 成本板（SCH + PCB 联合检测） | `uv run lceda-review review examples/case3_smt_dfm --no-ai` | 检出 **1 ERROR + 3 WARN**：`DFM-003`（3mil 最小线宽违规 + 丝印压焊盘）、`DFM-001`（120×85mm 超出 10×10cm 免费打样红线）、`DFM-002`（R1 扩展库 `C309081` 支持一键替换为基础库 `C21190`） |

---

## 模型实测验证记录

按赛事多模型验证规范，记录同一版本代码在统一测试集上的真实模型实测结果：

| 厂商 | 模型名称及版本 | 验证测试样例 | 运行命令 | 实测预期结果与验证报告 |
| :--- | :--- | :--- | :--- | :--- |
| **硅基流动（SiliconFlow）** | `deepseek-ai/DeepSeek-V4.1-Flash` | `case1_mcu_minsys`、`case2_usbc_buck`、`case3_smt_dfm`、真实工程 `ESP32-C3_Codex_Usage_Display_V1` | `uv run lceda-review review examples/case2_usbc_buck --ai -o report.md` | ✅ **实测通过**：成功返回严格 JSON 结构化中文审图摘要与分级缺陷，在规则引擎之外额外识别出 TPS54331 缺功率电感/续流二极管/BOOT 自举、VBUS 缺 ESD/TVS、MCU 缺晶振与 SWD 调试口等深层隐患（见下方 4 份实测报告） |
| **OpenAI / DeepSeek / Google Gemini** | 协议已原生适配（`LlmConfig` 同时支持 OpenAI Chat Completions 兼容协议与 Gemini REST v1beta） | 同上测试样例 | 在 `.env` 中切换 `LCEDA_REVIEW_LLM_BASE_URL` / `LCEDA_REVIEW_LLM_MODEL` 或设置 `GEMINI_API_KEY` 后运行同上命令 | 🔌 协议已实现并通过单元测试，待补充对应厂商独立实测报告 |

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

## 安装与使用指南

### 一、安装过程（3 步搞定）

1. **安装前置环境**
   - 安装并打开 **嘉立创 EDA 专业版桌面客户端（≥ V4.1.70）**（内置 `LCEDA-Pro` CLI 桥接服务）；
   - 安装 Python `>= 3.11` 与 [`uv`](https://docs.astral.sh/uv/)。
2. **拉取仓库并安装依赖**
   ```bash
   git clone https://github.com/xicunw2027-del/lceda-review-agent.git
   cd lceda-review-agent
   uv sync --extra dev
   ```
3. **配置 AI 模型密钥（可选，不配置也可运行全部 9 条确定性硬件规则）**
   ```bash
   cp .env.example .env
   ```
   在 `.env` 中填入你的 API Key（支持硅基流动 / DeepSeek / OpenAI / 通义千问 / Gemini 等，`.env` 已被 `.gitignore` 忽略不会泄露）。

---

### 二、3 种使用方式

#### 方式 1：图形界面工作台（最简单，零命令行，推荐）
- **启动**：macOS 可直接双击仓库根目录的 `启动审图助手.command`，或执行：
  ```bash
  uv run lceda-review ui
  ```
- **操作流程**（浏览器会自动打开 `http://127.0.0.1:8765`，建议与嘉立创 EDA 左右并排摆放）：
  1. 在顶部下拉框选择一个 `.eprj3` 工程（自动发现 `examples/` 及本机 `~/Documents/LCEDA-Pro/projects/` 下的工程）；
  2. 点击 **「🔍 开始智能审图」**，查看确定性规则 + AI 深度电路审查卡片；
  3. 点击问题卡片上的 **「📍 在嘉立创 EDA 中定位」**，嘉立创 EDA 画布自动切换原理图页并高亮缩放到对应器件；
  4. 点击 **「⚡ 一键自动修复并校验」**，自动按 V3 日志规范写回 `.eprj3`、调用官方 `format validate` 校验并自动复查。

#### 方式 2：作为 MCP 插件接入 AI 编程工具（Antigravity / Claude Code / Cursor）
本项目内置标准 stdio MCP Server 与 [SKILL.md](SKILL.md)，在支持 MCP 的工具中加入以下配置即可通过自然语言直接调用审图、高亮与修复：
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
暴露 4 个工具：`lceda_doctor`、`lceda_review_project`、`lceda_highlight_components`、`lceda_fix_project`。

#### 方式 3：命令行模式（适合批量脚本与 CI/CD）
```bash
uv run lceda-review doctor                                                  # 检测客户端桥接与活动会话
uv run lceda-review review examples/case2_usbc_buck --ai --html report.html # 规则 + AI 审图并导出 HTML
uv run lceda-review highlight examples/case2_usbc_buck -d R2                # 在编辑器中高亮并缩放到 R2
uv run lceda-review fix examples/case2_usbc_buck --apply --validate         # 一键修复并跑 format validate
```

---

### 三、运行自检与验收测试
```bash
# 1. 验证嘉立创 EDA 专业版 CLI 桥接连通性
uv run lceda-review doctor

# 2. 运行全部自动化单元测试（覆盖 V3 日志解析、3 个真实 .eprj3 案例、一键修复、MCP 与 Web UI）
uv run pytest -v
```

---

## 版权与授权声明

本项目采用 **保留所有权利（All Rights Reserved）** 许可声明（详见 [LICENSE](LICENSE)）：
- 🔍 本仓库公开源码与测试工程，**允许赛事官方评审、大众评委及社区用户按文档克隆、复现体验与测试验证**；
- 🚫 **任何商业用途、二次分发、产品集成或其他未授权用途，均须事先获得作者书面授权**；
- 📩 **授权联系邮箱**：`6477078@qq.com`
