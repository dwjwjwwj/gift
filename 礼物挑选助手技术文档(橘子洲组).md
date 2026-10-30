# 礼物挑选助手 — MVP Code Wiki

> **版本**：v1.1 · 个人使用版
> **日期**：2026-10-23
> **性质**：对已有 `app.py`（439 行，单文件过程式脚本）的技术分析与文档化
> **核心风格**：双层 LLM 编排 + Python 强制计算护栏

## 目录

1. [项目概述](#1-项目概述)
2. [整体架构与核心流程](#2-整体架构与核心流程)
3. [技术选型与依赖关系](#3-技术选型与依赖关系)
4. [项目目录结构](#4-项目目录结构)
5. [模块职责与关键代码段](#5-模块职责与关键代码段)
6. [数据模型与 JSON 契约](#6-数据模型与-json-契约)
7. [运行与配置](#7-运行与配置)
8. [异常处理、测试与后续扩展](#8-异常处理测试与后续扩展)

------

## 1. 项目概述

### 1.1 定位

**礼物挑选助手** 是一款纯终端（CLI）运行的 AI 礼物决策工具。用户用自然语言描述收礼人画像、备选礼物和预算，系统自动从候选清单中筛选、打分、排序，最终生成一份结构化 Markdown 报告。

### 1.2 MVP 范围（已实现）

| 功能 | 现状 |
|------|------|
| 终端单次输入 | ✅ `input()` 粘贴或直接回车用默认文案 |
| 自由文本解析 | ✅ LLM 提取礼物清单 / 画像 / 预算 / 禁忌 |
| 多维度打分排序 | ✅ 双层 LLM：第一次提取字段、第二次评分，Python 负责计算与排序 |
| 预算硬拦截 | ✅ Python 正则解析预算范围，超支直接剔除 |
| 禁忌一票否决 | ✅ Python 模糊匹配，包含禁忌词的礼物直接剔除 |
| Markdown 报告 | ✅ 纯字符串拼接，同目录生成 `礼物推荐报告.md` |
| `response_format` 降级 | ✅ 不支持时自动去掉参数重试 |

### 1.3 明确不做（当前版本）

Web 界面、多轮对话、本地数据库、流式输出、用户登录、云端部署、FastAPI/Vue、Pydantic、SQLite、Redis、Celery、额外 OCR 服务。

**核心设计原则**：大模型负责"理解与估值"，Python 负责"计算与裁决"。不信任 LLM 的数学能力，所有权重归一化、加权总分、排序、预算拦截、禁忌过滤全部由 Python 强制完成。

------

## 2. 整体架构与核心流程

### 2.1 架构总览

```
                 app.py（单文件脚本）
         ┌─────────────────────────────┐
         │  环境配置 + OpenAI 客户端    │
         │  两段 Prompt 字符串定义      │
         └──────────┬──────────────────┘
                    ▼
         ┌─────────────────────────────┐
         │        终端 input()         │
         └──────────┬──────────────────┘
                    ▼
    ┌───────────────┴───────────────┐
    ▼                                ▼
第一次 LLM 调用                 第二次 LLM 调用
EXTRACTOR_PROMPT                task PROMPT
从自由文本提取 4 字段           维度拆解 + 价格估算 + 打分 + 理由
    └───────────────┬───────────────┘
                    ▼
         ┌─────────────────────────────┐
         │  Python 字段解析 + 正则      │
         │  预算范围提取 / 礼物拆分 /   │
         │  禁忌列表 / 拼接上下文        │
         └──────────┬──────────────────┘
                    ▼
         ┌─────────────────────────────┐
         │  Python 计算引擎 🛡️          │
         │  禁忌拦截 → 预算拦截 →      │
         │  权重归一化 → 加权计算 → 排序 │
         └──────────┬──────────────────┘
                    ▼
         ┌─────────────────────────────┐
         │   Markdown 报告字符串拼接    │
         └──────────┬──────────────────┘
                    ▼
              礼物推荐报告.md
```

### 2.2 核心流程图

```mermaid
flowchart TD
    Start[python app.py] --> Input{输入?}
    Input -- 直接回车 --> Default[使用默认测试文案]
    Input -- 粘贴文本 --> Extract
    Default --> Extract

    Extract["第一次 LLM 调用<br>EXTRACTOR_PROMPT"]
    Parse1{JSON 解析成功?}
    Validate{礼物数大于等于2?}
    Extract --> Parse1
    Parse1 -- 否 --> Err1[ERROR - SystemExit]
    Parse1 -- 是 --> Validate
    Validate -- 否 --> Err2[ERROR - SystemExit]
    Validate -- 是 --> Budget[正则解析预算范围]

    Budget --> Call2["第二次 LLM 调用<br>task PROMPT 加拼接上下文"]
    Parse2{JSON加必填字段?}
    Call2 --> Parse2
    Parse2 -- 否 --> Err3[ERROR - SystemExit]
    Parse2 -- 是 --> Filter

    subgraph PythonGuard
        Filter[禁忌词模糊匹配 一票否决]
        BudgetF[预算范围硬过滤 超支剔除]
        AllOut{所有礼物被拦截?}
        Normalize[权重归一化<br>权重和非100时强制缩放]
        Calc[加权总分计算<br>权重乘分数 再除100]
        Sort[双关键字排序<br>总分降序 加 核心分降序]
    end

    Filter --> BudgetF
    BudgetF --> AllOut
    AllOut -- 是 --> Err4[ERROR - SystemExit]
    AllOut -- 否 --> Normalize --> Calc --> Sort

    Sort --> GenMD[拼接 Markdown 字符串]
    GenMD --> Write["写入文件<br>礼物推荐报告.md"]
    Write --> End[完成]

    style Start fill:#27ae60,color:#fff,stroke:#1e8449,stroke-width:2px
    style End fill:#27ae60,color:#fff,stroke:#1e8449,stroke-width:2px
    style Err1 fill:#e74c3c,color:#fff,stroke:#c0392b,stroke-width:2px
    style Err2 fill:#e74c3c,color:#fff,stroke:#c0392b,stroke-width:2px
    style Err3 fill:#e74c3c,color:#fff,stroke:#c0392b,stroke-width:2px
    style Err4 fill:#e74c3c,color:#fff,stroke:#c0392b,stroke-width:2px
    style Calc fill:#e67e22,color:#fff,stroke:#ca6f1e,stroke-width:2px
    style Normalize fill:#e67e22,color:#fff,stroke:#ca6f1e,stroke-width:2px
```

### 2.3 双层 LLM 设计思想

为什么拆两次调用、不让 LLM 一次做完：

| 维度 | 第一次（提取） | 第二次（打分） |
|------|---------------|---------------|
| 认知负担 | 极轻：只抽 4 个纯文本字段 | 中等：维度拆解 + 价格估算 + 多礼物打分 |
| JSON 稳定性 | 高：无嵌套，4 个字符串 | 中：嵌套结构，Python 二次校验 |
| 不信任什么 | 提取不准后续全错 | LLM 数学计算（归一化/排序/加权） |
| Python 兜底 | 预算用正则重新解析，不信 LLM 给的字符串 | 所有权重修正、总分、排序、拦截全部 Python 强制执行 |

------

## 3. 技术选型与依赖关系

### 3.1 技术栈

| 技术 | 版本 | 用途 |
|------|------|------|
| Python | 3.12+ | 主脚本运行时 |
| openai SDK | latest | 连接任意 OpenAI 兼容端点；`response_format` 强制 JSON 输出 |
| python-dotenv | latest | 从 `.env` 读取 API Key / Base URL / Model |
| 标准库 | - | `json` 解析、`re` 正则预算、`pathlib.Path` 文件、`datetime` 时间戳 |

### 3.2 `requirements.txt`

```
openai
python-dotenv
```

只有 2 个第三方依赖。Pydantic、FastAPI、SQLite、pandas 等均**未使用**。

### 3.3 外部依赖关系图

```mermaid
graph TD
    subgraph apppy [app.py 主脚本]
        A[OpenAI 客户端初始化]
        B[python-dotenv 加载]
        C[标准库<br>json 加 re 加 pathlib]
    end

    subgraph External [外部服务]
        D[LLM API<br>DeepSeek 或 百炼 或 OpenAI]
        E[.env 文件<br>三项配置变量]
    end

    B --> E
    A --> D
    C --> A
    C --> B

    style A fill:#3498db,stroke:#2980b9,color:#fff,stroke-width:2px
    style D fill:#e74c3c,stroke:#c0392b,color:#fff,stroke-width:2px
    style E fill:#f39c12,color:#fff,stroke-width:2px
```

### 3.4 内部执行依赖顺序

```mermaid
graph LR
    S1[环境初始化] --> S2[Prompt定义]
    S2 --> S3[终端输入]
    S3 --> S4[第一次 LLM 调用]
    S4 --> S5[字段解析加正则]
    S5 --> S6[第二次 LLM 调用]
    S6 --> S7[Python 计算引擎]
    S7 --> S8[Markdown 报告生成]

    style S7 fill:#e74c3c,stroke:#c0392b,color:#fff,stroke-width:2px
    style S4 fill:#3498db,stroke:#2980b9,color:#fff,stroke-width:2px
    style S6 fill:#3498db,stroke:#2980b9,color:#fff,stroke-width:2px
```

------

## 4. 项目目录结构

```
zpzs/
├── app.py                    # 核心代码（439 行单文件过程式脚本）
├── requirements.txt          # 第三方依赖清单（openai + python-dotenv）
├── .env                      # API Key / Base URL / Model（.gitignore 忽略）
├── .gitignore                # 忽略 .env、__pycache__、.venv、IDE 配置
├── 礼物推荐报告.md            # 每次运行自动生成的输出（覆盖写入）
└── TECHNICAL_DESIGN.md       # 本文档
```

**当前只有一个 Python 源文件**，没有模块拆分。后续 V1.1 升级 Web UI 时才需要拆函数/模块。

------

## 5. 模块职责与关键代码段

app.py 无函数/类定义，以下按**逻辑区段** 组织：

| 区段 | 核心职责 | 关键变量 / 逻辑 |
|------|---------|----------------|
| 环境初始化 | 加载 `.env`，校验 3 个必需变量，创建 OpenAI 客户端 | `load_dotenv(override=False)`、`required` 元组、`OpenAI(max_retries=2, timeout=120.0)` |
| Prompt 定义（打分） | 第二次 LLM 调用的打分约束 Prompt `task` | 五档分数 `0/40/60/80/100`、权重和必须 100、禁止 Markdown 只输出 JSON |
| 默认测试文案 | `DEFAULT_TEXT`，直接回车时使用 | 包含完整画像 / 7 个礼物 / 预算 / 禁忌的自然语言 |
| 提取 Prompt | 第一次 LLM 调用的抽取 Prompt `EXTRACTOR_PROMPT` | 4 个字段：`gifts` / `profile` / `budget` / `taboos`，纯字符串无嵌套 |
| 终端输入 | 单次 `input()`，空输入回退 `DEFAULT_TEXT` | `raw_input` |
| 第一次 LLM 调用 | 提取 4 字段，`response_format` 不支持时降级重试，`json.loads` 解析 | APIError 细分处理；⚠️ 降级后 Markdown 代码块极易导致 `json.loads` 崩溃（详见 8.2） |
| 字段校验 + 正则解析 | gifts 非空且 ≥ 2、预算正则提取、禁忌列表拆分、拼接第二次调用的 `input_text` | `GIFT_LIST`、`budget_min/max`（regex `(\d+)\s*[-~到至—]\s*(\d+)`）、`taboo_list` |
| 第二次 LLM 调用 | 维度拆解 + 打分 + 估值，`response_format` 降级，API 异常细分 | ⚠️ 同第一次调用，降级后存在 Markdown 代码块包裹风险 |
| **禁忌拦截** 🛡️ | Python 字符串 `in` 模糊匹配，包含禁忌词即剔除 | `hit_taboo = any(t in gift for t in taboo_list)`；`status_map[gift] = "taboo"` |
| **预算拦截** 🛡️ | 超上限或低于下限（若 `budget_min` 非 None）即剔除 | `price = int(prices.get(gift, 0))`；⚠️ **仅做 int() 转换，无正数校验**（详见 8.2） |
| 礼物完整性补齐 | 用 `setdefault` 确保每个礼物都有 scores/prices/reasons | ⚠️ **scores 漏礼物会被兜底成空 dict → 计算时默认 0 分静默落榜，无任何警告**（详见 8.2 静默扣分） |
| **权重归一化** 🛡️ | Σweight ≠ 100 时线性缩放修正 | `total_weight = Σ weight` → `scale = 100.0 / total_weight`；`round(..., 2)` 保留 2 位小数 |
| **加权计算 + 排序** 🛡️ | 先算 `core_score`（核心爱好维度合计），再算加权总分，双关键字降序排列 | `total = Σ w×s / 100`；`formula_parts` 记录推导公式；`sort(key=(total, core_score), reverse=True)` |
| Markdown 报告生成 | 纯字符串列表拼接 → `write_text()` 写入 | Top 3 详情、完整明细表（含被拦截礼物）、维度权重表、送礼建议、寄语 |

### 5.1 Python 护栏三重机制（本项目灵魂）

**第 1 重：禁忌一票否决** ——在所有计算前执行，优先级最高。模糊匹配 `"猫" in "猫砂盆"` → True。

**第 2 重：预算硬过滤** ——剔除后不进入计算引擎。支持单值 `"500元以内"` → `(0, 500)` 和范围 `"200-500"` → `(200, 500)` 两种格式，正则自动修正上下限。

**第 3 重：权重归一化 + 精确计算** ——LLM 声称权重和为 100 但实际是 98.3 或 101.7，Python 用 `scale = 100/total` 强制缩放。加权总分用 Python 浮点运算 `Σ w×s / 100`，LLM 不参与任何数学计算。

**为什么不信任 LLM 排序**：排序涉及对多个礼物的数学比较，模型容易出现"看似正确但逻辑矛盾"的结果，且无法验证。Python 双关键字 `(total, core_score)` 排序是确定性的。

### 5.2 两次 LLM 调用参数对比

| 参数 | 第一次（提取） | 第二次（打分） |
|------|---------------|---------------|
| `temperature` | 0.0 | 0.0 |
| `response_format` | `{"type": "json_object"}` | `{"type": "json_object"}` |
| `seed` | 无 | `42`（保证可复现） |
| `user content` | 用户原始文本 | 拼接后的完整上下文：礼物清单 + 画像 + 预算 + 禁忌 |
| 降级策略 | `response_format` 报错时去掉参数重试 | 同上 |

------

## 6. 数据模型与 JSON 契约

### 6.1 第一次 LLM 调用（提取）—— `EXTRACTOR_PROMPT` 约定

LLM 输出（4 个纯字符串字段，无嵌套）：

```json
{
  "gifts": "机械键盘,口红,乐高积木,蓝牙耳机,香水,手写贺卡,桌面绿植",
  "profile": "25岁女生，设计师，喜欢玩原神、学化妆，通勤听播客",
  "budget": "500元以内",
  "taboos": "猫毛,太浓的香水"
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `gifts` | `str` | 英文逗号分隔。原文没提填 `"无"` |
| `profile` | `str` | 收礼人画像。原文没提填 `"无"` |
| `budget` | `str` | 原样保留原文表达（如 `"500"`、`"200-500"`、`"500元以内"`） |
| `taboos` | `str` | 英文逗号分隔。没提填 `"无"` |

**Python 解析**：`json.loads()` 后立即用 `.strip()` 取 4 个字段 → 拆成 `GIFT_LIST` / `budget_min` / `budget_max` / `taboo_list`。

### 6.2 第二次 LLM 调用（打分）—— `task` Prompt 约定

LLM 输出（嵌套结构）：

```json
{
  "dimensions": [
    {"name": "游戏喜好", "weight": 40, "category": "核心爱好"},
    {"name": "美妆偏好", "weight": 30, "category": "次要爱好"},
    {"name": "通勤场景", "weight": 20, "category": "生活场景"},
    {"name": "办公氛围", "weight": 10, "category": "其他"}
  ],
  "scores": {
    "机械键盘": {"游戏喜好": 100, "美妆偏好": 0, "通勤场景": 40, "办公氛围": 60},
    "口红":     {"游戏喜好": 0,   "美妆偏好": 100, "通勤场景": 40, "办公氛围": 40},
    "香水":     {"游戏喜好": 0,   "美妆偏好": 80,  "通勤场景": 40, "办公氛围": 40}
  },
  "prices": {
    "机械键盘": 399,   // ⚠️ 代码仅做 int() 转换，无正数校验。如果 LLM 输出 -100 或 0，代码会放行
    "口红": 289,
    "香水": 458
  },
  "reasons": {
    "机械键盘": "提升原神游戏体验，Cherry 轴手感好",
    "口红": "日常通勤百搭色号",
    "香水": "清香型，适合日常佩戴"
  },
  "greeting": "愿你每天都有好心情~",
  "advice": "建议在她生日当天午休时送出，搭配手写贺卡更有温度。"
}
```

**字段说明**：

| 字段 | 类型 | LLM 约束 | Python 二次校验 |
|------|------|---------|----------------|
| `dimensions[].weight` | `number` | 声称总和=100 | ✅ 权重归一化强制修正 |
| `dimensions[].category` | `str` | 四选一：核心爱好/次要爱好/生活场景/其他 | 无显式校验 |
| `scores[礼物][维度]` | `number` | 只能是 **0 / 40 / 60 / 80 / 100** | ❌ **完全未校验**。如果 LLM 输出 75，代码直接按 75 参与加权计算，导致分数失真（详见 8.2） |
| `prices[礼物]` | `number` | 正整数，单位元 | ⚠️ 仅做 `int()` 转换，**无正数校验**。`-100` 会放行；非数值会被 `except (TypeError, ValueError)` 兜底成 0 |
| `reasons[礼物]` | `str` | 1-2 句话 | `setdefault` 兜底 |
| `greeting` / `advice` | `str` | 50 字 / 100 字建议 | `.get()` 带默认值 |

**必填字段检查**：`dimensions` / `scores` / `reasons` / `prices` 四个 key 缺一个直接 SystemExit。

### 6.3 Python 内部数据模型

这些是运行时中间态，不暴露给 LLM：

```python
# 预算解析结果（regex 提取后）
budget_min: int | None
budget_max: int | None

# 礼物清单（逗号+中文逗号分割后 strip）
GIFT_LIST: list[str]

# 拦截状态追踪（每个礼物在计算引擎的命运）
status_map: dict[str, "ok" | "budget_exceed" | "taboo"]

# 最终排序结果（加权计算 + 双关键字 sort 后）
results: list[dict] = [
    {
        "gift": str,
        "total": float,        # 加权总分（百分制）
        "core_score": int,     # 核心爱好维度合计
        "formula": str,        # 推导公式字符串（如 "游戏喜好(40%)×100 + 美妆偏好(30%)×0 = 40.0%"）
        "price": int,
        "status": "ok"
    },
    ...
]
```

------

## 7. 运行与配置

### 7.1 安装步骤

```bash
# 1. 创建虚拟环境
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1

# 2. 安装依赖
pip install -r requirements.txt
```

### 7.2 `.env` 配置（手动创建，三项缺一不可）

```bash
COURSE_API_KEY=sk-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
COURSE_BASE_URL=https://api.deepseek.com/v1
COURSE_MODEL=deepseek-chat
```

**常见兼容端点**：

| 平台 | BASE_URL | MODEL |
|------|----------|-------|
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` |
| 阿里云百炼 | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` |
| OpenAI 官方 | `https://api.openai.com/v1` | `gpt-4o-mini` |
| 智谱 AI | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash` |

> `load_dotenv(override=False)` 使系统环境变量优先于 `.env`，方便生产环境注入密钥。

### 7.3 启动命令

```bash
python app.py
```

运行流程：
1. 终端提示粘贴需求 → 直接回车使用默认测试文案
2. 等待两次 LLM 调用（每次 3-10 秒）
3. 终端打印解析结果和拦截日志
4. 同目录生成 `礼物推荐报告.md`

### 7.4 启动失败快速排查

| SystemExit 提示 | 原因 | 解决 |
|----------------|------|------|
| 缺少配置：COURSE_API_KEY | `.env` 没创建或缺项 | 创建 `.env` 填三项 |
| API 返回错误：response_format | 模型端点不支持 | SDK 已自动降级重试，仍失败则换模型 |
| 连接失败 | 网络问题 | 检查代理或 BASE_URL |
| 认证失败 | API Key 错误 | 核对 Key |
| 模型未返回合法 JSON | 降级后 LLM 输出了 Markdown 代码块包裹 | **当前无代码块剥离逻辑，极易崩溃**。换更听话的模型或手动清理 |
| 所有礼物都被拦截 | 预算/禁忌太紧 | 放宽预算或清单 |

------

## 8. 异常处理、测试与后续扩展

### 8.1 已有的异常防御

| 类别 | 处理方式 |
|------|---------|
| 环境变量缺失 | 启动即 SystemExit，打印缺失项 |
| `response_format` 不兼容 | 去掉参数重试（⚠️ 但降级后极易引发下一条问题） |
| API 超时 / 连接 / 认证 / 限流 | 分别 SystemExit + 明确提示 |
| `json.JSONDecodeError` | SystemExit + 原始输出截取前 300/500 字符（⚠️ 降级后高频触发） |
| JSON 必填字段缺失 | SystemExit |
| 礼物清单为空或 < 2 | SystemExit |
| 所有权重为 0 | SystemExit |
| 所有礼物被拦截 | SystemExit |
| 用户 Ctrl+C | SystemExit("\n用户中断，已停止。") |

### 8.2 当前缺失的防御（已知）

| # | 缺失 | 风险等级 | 详细说明 | 补代码量 |
|---|------|---------|---------|---------|
| 1 | **静默扣分（scores 漏礼物 → 0 分无警告）** | 🔴 严重 | `scores.setdefault(g, {})` 对 LLM 返回的 scores 中**完全缺失某个礼物**做了空 dict 兜底。计算循环里 `dim_scores.get(dim["name"], 0)` 再兜底，导致该礼物**所有维度静默按 0 分计算，直接落榜，全程无任何 print 警告**。用户看到的报告上这个礼物根本不出现（因为进不了 Top 3），也不会在被拦截列表里（因为没触发禁忌/预算拦截）——凭空消失。**建议**：在 setdefault 后立即检测，如果 scores[gift] 为空 dict，打印 `[警告] 模型完全遗漏了【礼物名】的所有维度分数，已按 0 分计算`。 | ~5 行 |
| 2 | **降级重试隐藏 Bug：Markdown 代码块包裹 → json.loads 崩溃** | 🔴 高频必现 | 代码为兼容不支持 `response_format` 的 API，会去掉该参数重试。但**一旦降级，LLM 极大概率会输出带有 `\`\`\`json ... \`\`\`` Markdown 代码块包裹的文本**（因为没有了 JSON 格式强制约束，模型倾向于输出更"规范"的代码块格式）。当前 `json.loads()` 会直接因为开头和结尾的 `\`\`\`json` 而崩溃。**这不是偶发，是降级后的常态问题**。**必须**在 `json.loads` 前加清理逻辑：先 strip Markdown 代码块标记再解析。 | ~10 行 |
| 3 | **未校验打分档位（0/40/60/80/100）** | 🟠 中 | Prompt 写死只允许这 5 档，但 Python 端完全不校验。如果 LLM 输出 75，代码直接按 75 参与加权计算。75 分既不是低档位的 60，也不是高档位的 80，会让加权总分偏高、排序失真。**建议**：计算前检查每个分数是否在允许集合内，否则 clamp 到最近档位（75→80 或 60）或打印警告。 | ~15 行 |
| 4 | **价格正性未校验** | 🟡 低 | 代码对 prices 只做 `int()` 转换，**不校验结果是否为正数**。LLM 如果输出 -100，代码会放行，然后 `-100 > budget_max` 可能为 False（如 budget_max=500 时通过），但参与加权计算时该礼物 price 为负数，预算逻辑被绕过。非数值会被 `except` 兜底成 0。 | ~5 行 |
| 5 | **维度名 ↔ scores key 一致性** | 🟠 中 | 计算时用 `dim_scores.get(dim["name"], 0)` 取值。如果 LLM 维度名与 scores 的 key 略有差异（如 "游戏喜好" vs "原神相关"），该维度静默按 0 分计算，无警告。**建议**：计算循环里如果 `dim["name"] not in dim_scores`，打印 `[警告] 模型遗漏了【礼物名】的【维度名】分数，已按 0 分计算`。 | ~8 行 |

### 8.3 建议补充的测试用例

| 场景 | 输入 | 预期结果 |
|------|------|---------|
| 预算边界 | `"预算500"` + 礼物 500 元 | 应包含（price ≤ budget_max） |
| 预算超支边界 | `"预算500"` + 礼物 501 元 | `budget_exceed` 拦截 |
| 禁忌模糊匹配 | `"禁忌：猫"` + `"猫砂盆"` | `taboo` 拦截 |
| 禁忌误判风险 | `"禁忌：猫"` + `"猫眼石摆件"` | 当前会被误拦截 ⚠️ |
| 空礼物清单 | 没提礼物 | SystemExit |
| 单礼物 | 只列了 1 个 | SystemExit（要求 ≥ 2） |
| 所有权重为 0 | LLM 全输出 weight=0 | SystemExit |
| 浮点边界 | total_weight = 99.995（0.01 容差内） | 不触发归一化 |
| **scores 漏整个礼物** | LLM scores 里漏掉礼物 C | **应有警告但当前静默**，礼物 C 不出现（🔴 静默扣分） |
| **降级后 Markdown 代码块** | `response_format` 不支持 | **当前大概率 SystemExit**（🔴 降级隐藏 Bug） |
| **打分档位偏离** | LLM 输出 75 而非 80 | **当前直接按 75 计算**，分数失真（🟠 档位未校验） |
| **负数价格** | LLM 输出 `"礼物A": -100` | **当前放行**，预算逻辑被绕过（🟡 正性未校验） |

### 8.4 后续扩展路线图

**建议按顺序升级：**

1. **V1.1 函数化改造 + Streamlit Web UI**：把过程式脚本拆成 `extract_fields()` / `score_gifts()` / `compute_and_filter()` / `render_report()` 四个函数，Streamlit 表单替代 `input()`，`st.progress()` 展示两次 LLM 调用进度，`st.download_button()` 直接下载报告。

2. **V1.2 补防御（对照 8.2）**：按优先级先解决 🔴 静默扣分和 🔴 降级 Markdown 代码块（这两个是必改的），再补 🟠 档位校验和维度名一致性警告，最后补 🟡 价格正性。同时报告文件名加时间戳，不再覆盖。

3. **V1.3 SQLite 历史记录**：新增 `gift_records` 表（id / created_at / profile / budget_min / budget_max / taboo_list / top_gifts / final_score / report_path），支持"去年给小王送了什么"的回访查询。

4. **V2.0 多模态能力**：用户上传收礼人朋友圈截图，用支持视觉的多模态 LLM 自动生成画像 JSON，复用现有 pipeline。

> 除非确实需要多人共享或远程部署，否则不引入 FastAPI/Vue/PostgreSQL 等完整前后端。保持工具属性，不做重型架构。

------

*维护约定：这是对已有 `app.py` 的技术文档化。若代码修改了字段、Prompt、正则或处理流程，请同步更新本 Wiki 对应章节。*
