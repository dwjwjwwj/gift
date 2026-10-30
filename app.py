"""礼物挑选助手：预算控制 + 一票否决 + Python 端计算 + Markdown 报告。

⚠️ 依赖提醒：请在 requirements.txt 中加入以下两行：
    streamlit   （pip install streamlit）
    pandas      （pip install pandas）
⚠️ 运行方式：streamlit run app.py
"""
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv
import openai
from openai import OpenAI
import streamlit as st
import pandas as pd

# ============================================================================
# ① 安全配置（.env 仅留本机；已有环境变量优先）
# ============================================================================
load_dotenv(Path(__file__).with_name(".env"), override=False)
required = ("COURSE_API_KEY", "COURSE_BASE_URL", "COURSE_MODEL")
missing = [name for name in required if not os.environ.get(name, "").strip()]

# ============================================================================
# ② 任务提示词 —— 绝对禁止 Markdown，只输出纯 JSON
#    修改点：价格允许 null；reasons 强制溯源格式
# ============================================================================
task = (
    "你是一名礼物挑选助手。请严格依据用户提供的【礼物清单】和【收礼人画像】，"
    "完成维度拆解、价格估算和满足度打分。加权计算、排序、拦截、渲染全部由程序完成，"
    "你只负责输出 JSON。\n"
    "\n"
    "【维度拆解规则】根据收礼人画像拆解出 3-4 个需求维度，权重固定："
    "核心爱好 40、次要爱好 30、生活场景 20、其他 10（总和必须 100）。\n"
    "\n"
    "【满足度打分规则】每个礼物对每个维度的满足度只能取以下档位之一："
    "100（完全满足）、80（高度满足）、60（一般满足）、40（低度满足）、0（不满足）。\n"
    "\n"
    "【价格估算规则】请根据常识合理估算每个礼物的价格（整数，单位元）。"
    "⚠️ 关键规则：如果无法准确估算价格（例如商品过于小众、价格波动极大、或你完全没有把握），"
    "必须输出 JSON 的 null 值，而不是瞎编一个 0 或任意数字。"
    "程序看到 null 会标记为『价格待确认』并跳过预算拦截，由用户人工核实。\n"
    "\n"
    "【推荐理由溯源规则】reasons 字段必须严格使用以下句式格式："
    "因为 TA [画像中的某个具体特征]，这款 [礼物名] 能 [带来什么具体价值/体验/帮助]。"
    "示例：\"因为 TA 喜欢玩原神，这款机械键盘能让 TA 在游戏中获得更爽快的敲击手感。\""
    "绝对禁止写空泛的\"这款礼物很不错\"之类无溯源的理由。\n"
    "\n"
    "【输出格式 —— 必须严格遵守，否则程序会报错】\n"
    "你必须且只能输出纯 JSON 字符串。不要输出任何表格、不要输出任何 Markdown 代码块"
    "（如 ```json）、不要输出任何解释性文字、不要输出换行以外的多余字符。\n"
    "\n"
    "JSON 结构必须为：\n"
    "{\n"
    '  "dimensions": [\n'
    '    {"name": "维度名", "weight": 40, "category": "核心爱好|次要爱好|生活场景|其他"},\n'
    '    ...\n'
    '  ],\n'
    '  "scores": {\n'
    '    "礼物名A": {"维度1": 100, "维度2": 0, ...},\n'
    '    "礼物名B": {...},\n'
    '    ... （必须覆盖礼物清单中每一个礼物、每一个维度，禁止遗漏）\n'
    '  },\n'
    '  "prices": {\n'
    '    "礼物名A": 299,\n'
    '    "礼物名B": null,\n'
    '    ... （覆盖礼物清单中每一个礼物；不确定时必须为 null）\n'
    '  },\n'
    '  "reasons": {\n'
    '    "礼物名A": "因为 TA [画像特征]，这款 [礼物] 能 [价值]",\n'
    '    ... （必须覆盖每一个礼物，且严格遵守溯源句式）\n'
    '  },\n'
    '  "greeting": "送给收礼人的祝福（50字以内）",\n'
    '  "advice": "送礼场景建议（100字左右：怎么送、什么时机送、搭配什么小物件等）"\n'
    "}\n"
    "\n"
    "硬性约束：\n"
    "- dimensions 中所有 weight 之和必须等于 100\n"
    "- scores 必须覆盖礼物清单中的每一个礼物，且每个礼物必须包含所有维度的分数——禁止遗漏任何礼物或任何维度\n"
    "- prices 必须覆盖礼物清单中的每一个礼物；有把握时给正整数，没把握时给 null（绝对不能给 0）\n"
    "- reasons 必须覆盖每一个礼物，且严格遵守\"因为 TA ... 这款 ... 能 ...\"的溯源句式\n"
    "- 每个满足度只能是 0/40/60/80/100 之一\n"
)

# ============================================================================
# ③ 单次输入 + 大模型信息提取的 Prompt
# ============================================================================
EXTRACTOR_PROMPT = (
    "你是一个信息抽取器。从用户的自由文本中提取 4 个字段，严格按 JSON 格式输出。"
    "只输出 JSON，不要解释文字或 Markdown 代码块。\n\n"
    "字段说明：\n"
    '- gifts: 礼物清单，英文逗号分隔（如 "机械键盘,口红"）。原文没提则填 "无"\n'
    '- profile: 收礼人画像。原文没提则填 "无"\n'
    '- budget: 预算，原样保留原文表达（如 "500"、"200-500"、"500元以内"）。没提则填 "无"\n'
    '- taboos: 禁忌/不喜欢的东西，英文逗号分隔。没提则填 "无"\n\n'
    '输出结构：{"gifts": "...", "profile": "...", "budget": "...", "taboos": "..."}'
)

DEFAULT_TEXT = (
    "送一份礼物给同事小王，25岁女生，设计师，喜欢玩原神、学化妆，通勤听播客。"
    "备选礼物：机械键盘、口红、乐高积木、蓝牙耳机、香水、手写贺卡、桌面绿植。"
    "预算500元以内。她对猫毛过敏，也不喜欢太浓的香水。"
)

# ============================================================================
# ④ 辅助函数：LLM 调用（统一异常返回）
# ============================================================================
def call_llm(client_obj, model_name, messages_list, temperature=0.0, seed=None):
    """统一的 LLM 调用，捕获常见错误并返回 (success, result_or_error)。"""
    kwargs = dict(model=model_name, messages=messages_list, temperature=temperature)
    if seed is not None:
        kwargs["seed"] = seed
    # 尝试带 response_format
    try:
        kwargs["response_format"] = {"type": "json_object"}
        resp = client_obj.chat.completions.create(**kwargs)
    except openai.APIError as e:
        err_msg = str(e).lower()
        if "response_format" in err_msg or "unsupported" in err_msg or "not support" in err_msg:
            kwargs.pop("response_format", None)
            resp = client_obj.chat.completions.create(**kwargs)
        else:
            return False, f"API 错误：{type(e).__name__}: {e}"
    except openai.APITimeoutError:
        return False, "请求超时：请检查网络或适当调大 timeout。"
    except openai.APIConnectionError as e:
        return False, f"连接失败：{e}"
    except openai.AuthenticationError:
        return False, "认证失败：请检查 COURSE_API_KEY。"
    except openai.RateLimitError:
        return False, "请求被限流，请稍后重试。"
    except Exception as e:
        return False, f"未知错误：{type(e).__name__}: {e}"

    if not getattr(resp, "choices", None):
        return False, "模型未返回有效内容（choices 为空）。"

    first_choice = resp.choices[0]
    output_text = getattr(getattr(first_choice, "message", None), "content", None)
    if not output_text or not output_text.strip():
        return False, f"模型 content 为空（finish_reason={getattr(first_choice, 'finish_reason', '?')}）。"

    # 解析 JSON
    try:
        data = json.loads(output_text)
    except json.JSONDecodeError as e:
        return False, f"模型未返回合法 JSON：{e}\n原始输出：{output_text[:500]}"

    return True, data


# ============================================================================
# ⑤ 核心处理函数：从原始文本到结果
# ============================================================================
def process(raw_input_text):
    """返回 (success: bool, result_dict_or_error: dict|str)。"""

    # --- 初始化 LLM 客户端 ---
    if missing:
        return False, "缺少配置：" + "、".join(missing) + "。请在 .env 中配置 COURSE_API_KEY / COURSE_BASE_URL / COURSE_MODEL。"

    try:
        llm_client = OpenAI(
            api_key=os.environ["COURSE_API_KEY"],
            base_url=os.environ["COURSE_BASE_URL"],
            timeout=120.0,
            max_retries=2,
        )
        llm_model = os.environ["COURSE_MODEL"]
    except Exception as e:
        return False, f"LLM 客户端初始化失败：{e}"

    # ========== 第一次 LLM 调用：提取字段 ==========
    success, result = call_llm(
        llm_client, llm_model,
        [
            {"role": "system", "content": EXTRACTOR_PROMPT},
            {"role": "user", "content": raw_input_text},
        ],
        temperature=0.0,
    )
    if not success:
        return False, f"【提取阶段】{result}"
    extracted = result

    raw_gifts = extracted.get("gifts", "无").strip()
    raw_profile = extracted.get("profile", "无").strip()
    raw_budget = extracted.get("budget", "无").strip()
    raw_taboo = extracted.get("taboos", "无").strip()

    # --- 字段校验 ---
    if not raw_gifts or raw_gifts in ("无", "none", "None", ""):
        return False, "未能提取到礼物清单，请在需求中明确列出备选礼物。"
    if not raw_profile or raw_profile in ("无", "none", "None", ""):
        raw_profile = "无特殊描述"

    gift_list = [g.strip() for g in raw_gifts.replace("，", ",").split(",") if g.strip()]
    if len(gift_list) < 2:
        return False, "至少需要 2 个礼物，请列出更多备选。"

    # --- 预算解析 ---
    budget_min, budget_max = None, None
    if raw_budget and raw_budget not in ("无", "不限", "无限", "none", "None", ""):
        m = re.search(r"(\d+)\s*[-~到至—]\s*(\d+)", raw_budget)
        if m:
            try:
                a, b = int(m.group(1)), int(m.group(2))
                budget_min, budget_max = (a, b) if a <= b else (b, a)
            except ValueError:
                pass
        else:
            single = re.search(r"\d+", raw_budget)
            if single:
                try:
                    budget_max = int(single.group())
                    budget_min = 0
                except ValueError:
                    pass

    taboo_list = []
    if raw_taboo and raw_taboo not in ("无", "没有", "none", "None", ""):
        taboo_list = [t.strip() for t in raw_taboo.replace("，", ",").split(",") if t.strip()]

    # ========== 第二次 LLM 调用：打分 ==========
    gift_text_lines = ["【礼物清单】"] + [f"{i+1}. {g}" for i, g in enumerate(gift_list)]
    extra_blocks = ""
    if budget_min is not None or budget_max is not None:
        extra_blocks += f"\n\n【预算范围】{budget_min or 0} - {budget_max or '不限'} 元"
    if taboo_list:
        extra_blocks += f"\n\n【禁忌/不喜欢】{', '.join(taboo_list)}（礼物名包含即一票否决）"

    input_text = (
        "\n".join(gift_text_lines)
        + "\n\n【收礼人画像】\n" + raw_profile
        + extra_blocks
    )

    success, result = call_llm(
        llm_client, llm_model,
        [
            {"role": "system", "content": task},
            {"role": "user", "content": input_text},
        ],
        temperature=0.0,
        seed=42,
    )
    if not success:
        return False, f"【打分阶段】{result}"

    data = result
    required_keys = {"dimensions", "scores", "reasons", "prices"}
    missing_keys = required_keys - set(data.keys())
    if missing_keys:
        return False, f"JSON 缺少必要字段：{missing_keys}"

    dimensions = data["dimensions"]
    scores_raw = data["scores"]
    prices_raw = data["prices"]
    reasons_raw = data["reasons"]
    greeting = data.get("greeting", "愿这份礼物，让 TA 感受到你的用心。")
    advice = data.get("advice", "用心挑选的礼物，在对方最放松的时刻呈上，就是最好的时机。")

    # ========================================================================
    # 业务逻辑修复 1：价格幻觉修复
    #   - 不使用 prices.setdefault / int(prices.get(gift, 0))
    #   - 遇到 null / None / 非正整数 → 标记 "待确认"（price=None）
    #   - price=None 的礼物不参与预算拦截，但会被警示
    # ========================================================================
    prices = {}        # gift -> int 或 None("待确认")
    price_warnings = []  # 价格待确认的礼物名列表

    for g in gift_list:
        raw_val = prices_raw.get(g)
        if raw_val is None:
            prices[g] = None
            price_warnings.append(g)
            print(f"[价格待确认] 礼物 {g} 的价格为 null，跳过预算拦截。")
        elif isinstance(raw_val, (int, float)):
            val = int(raw_val)
            if val <= 0:
                prices[g] = None
                price_warnings.append(g)
                print(f"[价格待确认] 礼物 {g} 的价格为非正整数 {raw_val}，跳过预算拦截。")
            else:
                prices[g] = val
        else:
            # 非数字也视为待确认
            prices[g] = None
            price_warnings.append(g)
            print(f"[价格待确认] 礼物 {g} 的价格类型异常（{type(raw_val).__name__}），跳过预算拦截。")

    # ========================================================================
    # 业务逻辑修复 2：漏评分静默出局修复
    #   - 严禁 scores.setdefault(g, {}) 这种静默兜底
    #   - 显式检查每个礼物、每个维度的分数是否存在
    #   - 缺失则 st.warning 警告 + 补 50 分（中位分）+ 标记 "评价不完整"
    # ========================================================================
    dimension_names = [d["name"] for d in dimensions]
    scores = {}          # gift -> {dim_name: score}
    score_warnings = []   # [(gift, dim_name, reason)]
    incomplete_gifts = set()  # 评价不完整的礼物

    for g in gift_list:
        gift_scores = {}
        raw_gift_scores = scores_raw.get(g)

        # 整个礼物被遗漏
        if raw_gift_scores is None or not isinstance(raw_gift_scores, dict):
            incomplete_gifts.add(g)
            for dn in dimension_names:
                score_warnings.append((g, dn, "整个礼物的 scores 条目缺失"))
                gift_scores[dn] = 50  # 补中位分
            scores[g] = gift_scores
            print(f"[漏评分] 模型完全漏评了礼物【{g}】，所有维度已补为中位分 50。")
            continue

        for dn in dimension_names:
            raw_dim_score = raw_gift_scores.get(dn)
            if raw_dim_score is None:
                # 维度分数缺失
                incomplete_gifts.add(g)
                score_warnings.append((g, dn, f"维度【{dn}】漏评"))
                gift_scores[dn] = 50  # 补中位分
                print(f"[漏评分] 模型漏评了【{g}】的【{dn}】分数，已补为中位分 50。")
            elif not isinstance(raw_dim_score, (int, float)):
                # 类型不对
                incomplete_gifts.add(g)
                score_warnings.append((g, dn, f"维度【{dn}】分数类型异常：{type(raw_dim_score).__name__}"))
                gift_scores[dn] = 50
                print(f"[漏评分] 礼物【{g}】的【{dn}】分数类型异常，已补为中位分 50。")
            else:
                gift_scores[dn] = int(raw_dim_score)

        scores[g] = gift_scores

    # ========================================================================
    # 业务逻辑修复 3：推荐理由溯源检查
    #   - 检查 reason 是否包含 "因为"、"TA"、"画像" 等关键词
    #   - 没有则后台 print 警告
    # ========================================================================
    reasons = {}
    reason_warnings = []

    for g in gift_list:
        raw_reason = reasons_raw.get(g)
        if raw_reason is None or not isinstance(raw_reason, str) or not raw_reason.strip():
            reasons[g] = "（模型未提供理由）"
            reason_warnings.append((g, "理由缺失或为空"))
            print(f"[推荐理由] 礼物【{g}】的 reason 缺失。")
        else:
            reasons[g] = raw_reason.strip()
            # 关键词检查：应包含 "因为" 和至少一个溯源相关词
            reason_text = reasons[g]
            has_yinwei = "因为" in reason_text
            has_someone = any(k in reason_text for k in ["TA", "他", "她"])
            has_wupin = "这款" in reason_text or "这个" in reason_text
            has_jiazhi = any(k in reason_text for k in ["能", "可以", "带来", "让"])
            if not (has_yinwei and has_someone and (has_wupin or has_jiazhi)):
                reason_warnings.append((g, "理由未采用溯源格式"))
                print(
                    f"[推荐理由溯源警告] 礼物【{g}】的理由未遵循"
                    f"『因为 TA [画像特征]，这款 [礼物] 能 [价值]』格式。"
                    f"当前理由：{reason_text}"
                )

    # ========================================================================
    # A. 一票否决（禁忌）
    # ========================================================================
    status_map = {}  # gift -> "ok" / "budget_exceed" / "taboo" / "price_unknown"
    removed = []

    for gift in gift_list:
        hit_taboo = any(t in gift for t in taboo_list) if taboo_list else False
        if hit_taboo:
            status_map[gift] = "taboo"
            removed.append(gift)

    # ========================================================================
    # B. 预算拦截（价格为 None 的礼物跳过预算拦截，只警示）
    # ========================================================================
    for gift in gift_list:
        if gift in removed:
            continue
        price = prices[gift]
        if price is None:
            # 价格待确认：不拦截，标记特殊状态
            status_map[gift] = "price_unknown"
            continue

        out_of_budget = False
        if budget_min is not None and price < budget_min:
            out_of_budget = True
        if budget_max is not None and price > budget_max:
            out_of_budget = True
        if out_of_budget:
            status_map[gift] = "budget_exceed"
            removed.append(gift)

    # ========================================================================
    # 权重归一化
    # ========================================================================
    total_weight = sum(float(d.get("weight", 0)) for d in dimensions)
    if abs(total_weight - 100.0) > 0.01:
        if total_weight > 0:
            scale = 100.0 / total_weight
            for d in dimensions:
                d["weight"] = round(float(d["weight"]) * scale, 2)
            total_weight = sum(d["weight"] for d in dimensions)
        else:
            return False, "所有维度权重为 0，无法计算。"

    core_dim_names = [d["name"] for d in dimensions if d.get("category") == "核心爱好"]

    # ========================================================================
    # Python 端计算加权总分
    #   注意：active_gifts 不包括 taboo 和 budget_exceed 的礼物；
    #   price_unknown 的礼物仍然参与排序，但价格栏显示"待确认"
    # ========================================================================
    active_gifts = [g for g in gift_list if g not in removed]
    if not active_gifts:
        return False, "所有礼物都被预算或禁忌拦截，无法生成推荐。请调整预算或清单。"

    results = []
    for gift in active_gifts:
        dim_scores = scores[gift]
        total = 0.0
        formula_parts = []
        for dim in dimensions:
            w = dim["weight"]
            s = dim_scores.get(dim["name"], 50)  # 已经补过中位分，这里兜底 50
            total += w * s
            formula_parts.append(f"{dim['name']}({w}%)×{s}")
        total = round(total / 100.0, 2)
        core_score = sum(dim_scores.get(cd, 50) for cd in core_dim_names)
        formula_str = " + ".join(formula_parts) + f" = {total}%"
        results.append({
            "gift": gift,
            "total": total,
            "core_score": core_score,
            "formula": formula_str,
            "price": prices[gift],    # None 或 int
            "status": status_map.get(gift, "ok"),
            "incomplete": gift in incomplete_gifts,
        })

    results.sort(key=lambda x: (x["total"], x["core_score"]), reverse=True)

    # ========================================================================
    # 生成 Markdown 报告
    # ========================================================================
    top3 = results[:3]
    rank_emojis = ["🥇", "🥈", "🥉"]

    # 把被拦截礼物也放进明细表
    all_for_table = []
    for r in results:
        all_for_table.append(r)
    for gift in removed:
        all_for_table.append({
            "gift": gift,
            "total": "-",
            "core_score": 0,
            "formula": "-",
            "price": prices.get(gift),
            "status": status_map.get(gift, "unknown"),
            "incomplete": False,
        })
    # price_unknown 但没被 removed 的礼物已经在 results 里了

    status_icon = {
        "ok": "✅",
        "price_unknown": "⚠️ 价格待确认",
        "budget_exceed": "⚠️ 预算超支",
        "taboo": "⛔ 避雷",
        "unknown": "❓",
    }

    lines = []
    lines.append("# 🎁 礼物推荐报告")
    lines.append("")
    lines.append(f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"> 收礼人画像：{raw_profile}")
    budget_str = f"{budget_min or 0} - {budget_max}" if (budget_min is not None or budget_max is not None) else "无限制"
    lines.append(f"> 预算范围：{budget_str} 元")
    if taboo_list:
        lines.append(f"> 禁忌词：{', '.join(taboo_list)}")
    lines.append(f"> 权重总和校验：{round(total_weight, 2)}%（计算由 Python 完成）")
    lines.append(f"> 通过筛选礼物数：{len(active_gifts)} / {len(gift_list)}")

    # 汇总提示
    if price_warnings:
        lines.append(f"> ⚠️ 价格待确认礼物：{', '.join(price_warnings)}（未进行预算拦截）")
    if incomplete_gifts:
        lines.append(f"> ⚠️ 评价不完整礼物：{', '.join(sorted(incomplete_gifts))}（缺失维度已补为中位分 50）")
    lines.append("")
    lines.append("---")
    lines.append("")

    # === Top 3 ===
    lines.append("## 🏆 Top 3 推荐（含详细推导）")
    lines.append("")
    for i, item in enumerate(top3):
        emoji = rank_emojis[i]
        gift = item["gift"]
        score = item["total"]
        price = item["price"]
        reason = reasons.get(gift, "（模型未提供理由）")
        formula = item["formula"]
        price_display = "待确认" if price is None else f"{price} 元"
        tag = "  ⚠️ 评价不完整" if item["incomplete"] else ""
        lines.append(f"### {emoji} {gift}{tag}")
        lines.append("")
        lines.append(f"- **排名**：第 {i + 1} 名")
        lines.append(f"- **匹配度**：**{score}%**")
        lines.append(f"- **预估价格**：{price_display}")
        lines.append(f"- **计算推导**：`{formula}`")
        lines.append(f"- **推荐理由**：{reason}")
        if item["incomplete"]:
            lines.append("- ⚠️ 该礼物存在漏评分，缺失维度已补为中位分 50")
        lines.append("")

    lines.append("---")
    lines.append("")

    # === 完整明细表 ===
    lines.append("## 📋 完整礼物评估明细表")
    lines.append("")
    lines.append("| 排名 | 礼物名称 | 预估价格 | 状态 | 最终得分 | 备注 |")
    lines.append("|------|----------|----------|------|----------|------|")
    rank = 1
    for r in all_for_table:
        status_txt = status_icon.get(r["status"], r["status"])
        score_txt = f"{r['total']}%" if isinstance(r["total"], (int, float)) else "-"
        rank_txt = rank if r["status"] in ("ok", "price_unknown") else "-"
        price_display = "待确认" if r["price"] is None else f"{r['price']} 元"
        remark = "评价不完整" if r.get("incomplete") else ""
        lines.append(f"| {rank_txt} | {r['gift']} | {price_display} | {status_txt} | {score_txt} | {remark} |")
        if r["status"] in ("ok", "price_unknown"):
            rank += 1
    lines.append("")

    # === 维度权重表 ===
    lines.append("## ⚖️ 维度权重分布")
    lines.append("")
    lines.append("| 需求维度 | 权重 | 归类 |")
    lines.append("|----------|------|------|")
    for d in dimensions:
        lines.append(f"| {d['name']} | {d['weight']}% | {d.get('category', '-')} |")
    lines.append("")

    # === 送礼建议 ===
    lines.append("---")
    lines.append("")
    lines.append("## 💝 送礼场景建议")
    lines.append("")
    lines.append(f"{advice}")
    lines.append("")

    lines.append("## 💌 送给 TA 的一句话")
    lines.append("")
    lines.append(f"> {greeting}")
    lines.append("")

    md_report = "\n".join(lines)

    # ========================================================================
    # 组装返回结果
    # ========================================================================
    result_dict = {
        # 提取出的字段
        "raw_gifts": raw_gifts,
        "raw_profile": raw_profile,
        "raw_budget": raw_budget,
        "raw_taboo": raw_taboo,
        "gift_list": gift_list,
        "budget_min": budget_min,
        "budget_max": budget_max,
        "taboo_list": taboo_list,
        # 维度
        "dimensions": dimensions,
        # 计算结果
        "results": results,
        "top3": top3,
        "removed": removed,
        "status_map": status_map,
        "active_gifts": active_gifts,
        # 价格
        "prices": prices,
        "price_warnings": price_warnings,
        # 分数
        "scores": scores,
        "score_warnings": score_warnings,
        "incomplete_gifts": incomplete_gifts,
        # 理由
        "reasons": reasons,
        "reason_warnings": reason_warnings,
        # 附加
        "greeting": greeting,
        "advice": advice,
        "total_weight": total_weight,
        # Markdown 报告
        "md_report": md_report,
    }

    return True, result_dict


# ============================================================================
# ⑥ Streamlit UI 入口
# ============================================================================
def main():
    st.set_page_config(page_title="🎁 智能礼物挑选助手", page_icon="🎁")
    st.title("🎁 智能礼物挑选助手")

    st.caption("输入你的送礼需求，AI 将帮你从候选清单中挑出最合适的礼物。")

    # --- 输入区 ---
    user_input = st.text_area(
        "请输入送礼需求（收礼人、候选礼物、预算、禁忌等）：",
        value=DEFAULT_TEXT,
        height=150,
        placeholder="例如：送一份礼物给同事小王，25岁女生，喜欢玩原神...",
    )

    col1, col2 = st.columns([1, 5])
    with col1:
        submitted = st.button("🚀 开始计算", type="primary")
    with col2:
        st.caption("提示：点击按钮后会调用两次 LLM，大约需要 5-15 秒。")

    if not submitted:
        st.info("👆 在上方输入需求，然后点击「开始计算」。")
        return

    if not user_input.strip():
        st.error("请先输入送礼需求内容。")
        return

    # --- 包裹整个 LLM 调用和计算过程 ---
    with st.spinner("正在解析需求并打分，请稍候..."):
        success, result = process(user_input.strip())

    if not success:
        st.error(f"❌ 处理失败：{result}")
        st.stop()

    data = result

    # ====================================================================
    # 展示提取出的四个字段
    # ====================================================================
    with st.expander("📤 大模型提取的字段", expanded=True):
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**🎁 礼物清单**")
            st.write(data["raw_gifts"] or "（无）")
            st.markdown("**💰 预算**")
            st.write(data["raw_budget"] or "（无）")
        with c2:
            st.markdown("**👤 收礼人画像**")
            st.write(data["raw_profile"] or "（无）")
            st.markdown("**🚫 禁忌/不喜欢**")
            st.write(data["raw_taboo"] or "（无）")

    # ====================================================================
    # 显示警告区：价格待确认 + 漏评分 + 理由溯源
    # ====================================================================
    warnings_occurred = False

    # 价格待确认警告（红色）
    if data["price_warnings"]:
        warnings_occurred = True
        st.subheader("⚠️ 价格待确认（未进行预算拦截）")
        for g in data["price_warnings"]:
            st.error(f"⚠️ 【{g}】价格待确认，请人工核实，未进行预算拦截")

    # 漏评分警告（黄色）
    if data["score_warnings"]:
        warnings_occurred = True
        st.subheader("⚠️ 模型漏评警告（已补中位分 50）")
        for (g, dim, reason) in data["score_warnings"]:
            st.warning(f"[警告] 模型漏评了【{g}】的【{dim}】分数！—— {reason}")

    # 理由溯源警告（黄色）
    if data["reason_warnings"]:
        warnings_occurred = True
        with st.expander("📝 推荐理由溯源提示", expanded=False):
            for (g, info) in data["reason_warnings"]:
                st.warning(f"【{g}】：{info}")

    # 被拦截的礼物
    removed_taboo = [g for g in data["removed"] if data["status_map"].get(g) == "taboo"]
    removed_budget = [g for g in data["removed"] if data["status_map"].get(g) == "budget_exceed"]

    if removed_taboo or removed_budget:
        warnings_occurred = True
        st.subheader("⛔ 被拦截的礼物")
        if removed_taboo:
            for g in removed_taboo:
                st.error(f"⛔ {g} — 命中禁忌词，一票否决")
        if removed_budget:
            budget_str = (
                f"{data['budget_min'] or 0} - {data['budget_max']}"
                if (data["budget_min"] is not None or data["budget_max"] is not None)
                else "无限制"
            )
            for g in removed_budget:
                p = data["prices"][g]
                p_display = f"{p} 元" if p else "待确认"
                st.error(f"⚠️ {g} — 预算超支（预估 {p_display}，不在 {budget_str} 范围内）")

    # ====================================================================
    # Top 3 推荐卡片
    # ====================================================================
    st.subheader("🏆 Top 3 推荐")

    top3_list = data["top3"]
    rank_labels = ["🥇 第 1 名", "🥈 第 2 名", "🥉 第 3 名"]
    top3_cols = st.columns(3) if len(top3_list) >= 3 else st.columns(len(top3_list))

    for idx, (col, item) in enumerate(zip(top3_cols, top3_list)):
        with col:
            gift = item["gift"]
            price = item["price"]
            score = item["total"]
            reason = data["reasons"].get(gift, "（模型未提供理由）")
            price_display = "⚠️ 待确认" if price is None else f"💰 {price} 元"

            # 卡片
            st.markdown(f"### {rank_labels[idx]}")
            st.markdown(f"#### 🎁 {gift}")

            # 匹配度进度条
            st.progress(min(score / 100.0, 1.0))
            st.metric("匹配度", f"{score}%")

            st.write(price_display)

            if item.get("incomplete"):
                st.warning("⚠️ 评价不完整（部分维度已补中位分 50）")

            # 推荐理由（溯源）
            with st.expander("💡 推荐理由（溯源）", expanded=True):
                st.write(reason)

    # ====================================================================
    # 完整评估明细表
    # ====================================================================
    with st.expander("📋 完整礼物评估明细表", expanded=False):
        # 构造表格数据
        rows_for_df = []
        rank_num = 1
        # 先放排序后的 active gifts
        for r in data["results"]:
            price_display = "待确认" if r["price"] is None else r["price"]
            status_text = {
                "ok": "✅ 通过",
                "price_unknown": "⚠️ 价格待确认",
                "budget_exceed": "⚠️ 预算超支",
                "taboo": "⛔ 禁忌",
                "unknown": "❓",
            }.get(r["status"], r["status"])
            rank_val = rank_num if r["status"] in ("ok", "price_unknown") else "-"
            score_text = f"{r['total']}%" if isinstance(r["total"], (int, float)) else "-"
            remark = "评价不完整" if r.get("incomplete") else ""
            rows_for_df.append({
                "排名": rank_val,
                "礼物": r["gift"],
                "预估价格(元)": price_display,
                "状态": status_text,
                "最终得分": score_text,
                "备注": remark,
            })
            if r["status"] in ("ok", "price_unknown"):
                rank_num += 1

        # 再放被拦截的
        for g in data["removed"]:
            price_display = "待确认" if data["prices"].get(g) is None else data["prices"].get(g)
            status_map_local = {
                "ok": "✅ 通过",
                "price_unknown": "⚠️ 价格待确认",
                "budget_exceed": "⚠️ 预算超支",
                "taboo": "⛔ 禁忌",
                "unknown": "❓",
            }
            status_text = status_map_local.get(data["status_map"].get(g, "unknown"), data["status_map"].get(g, "unknown"))
            rows_for_df.append({
                "排名": "-",
                "礼物": g,
                "预估价格(元)": price_display,
                "状态": status_text,
                "最终得分": "-",
                "备注": "",
            })

        if rows_for_df:
            df = pd.DataFrame(rows_for_df)
            st.dataframe(df, use_container_width=True, hide_index=True)
        else:
            st.info("暂无数据。")

    # ====================================================================
    # 维度权重 + 送礼建议 + 寄语
    # ====================================================================
    col_l, col_r = st.columns(2)
    with col_l:
        st.subheader("⚖️ 维度权重")
        dim_rows = []
        for d in data["dimensions"]:
            dim_rows.append({
                "维度": d["name"],
                "权重": f"{d['weight']}%",
                "归类": d.get("category", "-"),
            })
        if dim_rows:
            st.dataframe(pd.DataFrame(dim_rows), use_container_width=True, hide_index=True)
    with col_r:
        st.subheader("💝 送礼建议")
        st.write(data["advice"])
        st.markdown(f"**💌 送给 TA 的一句话**：\n\n> {data['greeting']}")

    # ====================================================================
    # 下载 Markdown 报告
    # ====================================================================
    st.divider()
    st.subheader("📄 下载报告")
    md_bytes = data["md_report"].encode("utf-8")
    st.download_button(
        label="⬇️ 下载 礼物推荐报告.md",
        data=md_bytes,
        file_name=f"礼物推荐报告_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md",
        mime="text/markdown",
        use_container_width=True,
    )

    # 同时写入本地文件（保留原逻辑）
    try:
        report_path = Path(__file__).with_name("礼物推荐报告.md")
        report_path.write_text(data["md_report"], encoding="utf-8")
        st.caption(f"📁 报告也已保存到本地：{report_path.name}")
    except Exception as e:
        st.caption(f"（本地保存失败：{e}，可通过上方按钮下载）")


if __name__ == "__main__":
    main()
