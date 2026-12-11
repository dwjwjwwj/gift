"""纯 Python 礼物评估、拦截、排序与 Markdown 报告生成。"""
import re
from datetime import datetime


def process_ranking(extracted_data, raw_llm_data) -> dict:
    """根据抽取字段和模型原始 JSON 完成全部本地计算，返回最终结果。"""
    raw_gifts = extracted_data["raw_gifts"]
    raw_profile = extracted_data["raw_profile"]
    raw_budget = extracted_data["raw_budget"]
    raw_taboo = extracted_data["raw_taboo"]
    gift_list = extracted_data["gift_list"]
    budget_min = extracted_data["budget_min"]
    budget_max = extracted_data["budget_max"]
    taboo_list = extracted_data["taboo_list"]

    data = raw_llm_data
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
    price_warning_details = []  # 展示层直接使用的完整价格警告

    for g in gift_list:
        raw_val = prices_raw.get(g)
        if raw_val is None:
            prices[g] = None
            price_warnings.append(g)
            price_warning_details.append(f"礼物【{g}】的价格为 null，已标记为价格待确认，跳过预算拦截。")
        elif isinstance(raw_val, (int, float)):
            val = int(raw_val)
            if val <= 0:
                prices[g] = None
                price_warnings.append(g)
                price_warning_details.append(f"礼物【{g}】的价格为非正整数 {raw_val}，已标记为价格待确认，跳过预算拦截。")
            else:
                prices[g] = val
        else:
            # 非数字也视为待确认
            prices[g] = None
            price_warnings.append(g)
            price_warning_details.append(f"礼物【{g}】的价格类型异常（{type(raw_val).__name__}），已标记为价格待确认，跳过预算拦截。")

    # ========================================================================
    # 业务逻辑修复 2：漏评分静默出局修复 + 打分档位强制纠正
    #   - 显式检查每个礼物、每个维度的分数是否存在
    #   - 缺失或类型异常先补 50，再按统一规则纠正到合法档位
    #   - 所有非 0/40/60/80/100 的数字均强制纠正并记录
    # ========================================================================
    dimension_names = [d["name"] for d in dimensions]
    scores = {}          # gift -> {dim_name: score}
    score_warnings = []   # [(gift, dim_name, reason)]
    score_clamp_warnings = []  # [(gift, dim_name, original, clamped)]
    incomplete_gifts = set()  # 评价不完整的礼物
    allowed_scores = (0, 40, 60, 80, 100)

    for g in gift_list:
        gift_scores = {}
        raw_gift_scores = scores_raw.get(g)

        # 整个礼物被遗漏
        if raw_gift_scores is None or not isinstance(raw_gift_scores, dict):
            incomplete_gifts.add(g)
            for dn in dimension_names:
                score_warnings.append((g, dn, "整个礼物的 scores 条目缺失"))
                gift_scores[dn] = 50  # 先补中位分，后续统一纠档
        else:
            for dn in dimension_names:
                raw_dim_score = raw_gift_scores.get(dn)
                if raw_dim_score is None:
                    # 维度分数缺失
                    incomplete_gifts.add(g)
                    score_warnings.append((g, dn, f"维度【{dn}】漏评"))
                    gift_scores[dn] = 50  # 先补中位分，后续统一纠档
                elif not isinstance(raw_dim_score, (int, float)):
                    # 类型不对
                    incomplete_gifts.add(g)
                    score_warnings.append((g, dn, f"维度【{dn}】分数类型异常：{type(raw_dim_score).__name__}"))
                    gift_scores[dn] = 50
                else:
                    # 保留原始数值，避免 40.5 等非档位值被 int() 静默吞掉
                    gift_scores[dn] = raw_dim_score

        # 严格限制最终档位；分界线：<20→0，20~49→40，50~69→60，70~89→80，>=90→100
        for dn in dimension_names:
            original_score = gift_scores[dn]
            if original_score in allowed_scores:
                gift_scores[dn] = int(original_score)
                continue

            if original_score < 20:
                clamped_score = 0
            elif original_score < 50:
                clamped_score = 40
            elif original_score < 70:
                clamped_score = 60
            elif original_score < 90:
                clamped_score = 80
            else:
                clamped_score = 100

            gift_scores[dn] = clamped_score
            score_clamp_warnings.append((g, dn, original_score, clamped_score))

        scores[g] = gift_scores

    # ========================================================================
    # 业务逻辑修复 3：推荐理由溯源检查
    #   - 检查 reason 是否包含 "因为"、"TA"、"画像" 等关键词
    #   - 警告写入结果，由展示层负责呈现
    # ========================================================================
    reasons = {}
    reason_warnings = []

    for g in gift_list:
        raw_reason = reasons_raw.get(g)
        if raw_reason is None or not isinstance(raw_reason, str) or not raw_reason.strip():
            reasons[g] = "（模型未提供理由）"
            reason_warnings.append((g, "理由缺失或为空"))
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

    # ========================================================================
    # 理由反向安检：高分维度的理由必须能溯源到 raw_profile
    #   - 提取画像中的英文/数字词及单个汉字，进行不区分大小写的宽松匹配
    #   - 高分但毫无画像依据时，该维度强制降 20 分，最低为 0
    # ========================================================================
    reason_penalty_warnings = []  # [(gift, dim_name, original, penalized)]
    profile_tokens = {
        token.lower()
        for token in re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]", raw_profile)
    }

    for g in gift_list:
        reason_text = reasons.get(g, "").lower()
        has_profile_reference = any(token in reason_text for token in profile_tokens)
        if has_profile_reference:
            continue

        for dn in dimension_names:
            original_score = scores[g][dn]
            if original_score < 80:
                continue
            penalized_score = max(0, original_score - 20)
            scores[g][dn] = penalized_score
            reason_penalty_warnings.append((g, dn, original_score, penalized_score))

    # ========================================================================
    # A. 一票否决（禁忌）
    # ========================================================================
    status_map = {}  # gift -> "ok" / "budget_exceed" / "taboo" / "price_unknown"
    removed = []
    interception_reasons = {}  # gift -> 具体拦截原因

    for gift in gift_list:
        matched_taboos = [t for t in taboo_list if t in gift] if taboo_list else []
        if matched_taboos:
            status_map[gift] = "taboo"
            removed.append(gift)
            taboo_text = "、".join(f"‘{t}’" for t in matched_taboos)
            interception_reasons[gift] = f"因为包含禁忌词{taboo_text}被拦截"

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
        interception_details = []
        if budget_min is not None and price < budget_min:
            out_of_budget = True
            interception_details.append(f"价格 {price} 元低于下限 {budget_min} 元")
        if budget_max is not None and price > budget_max:
            out_of_budget = True
            interception_details.append(f"价格 {price} 元超出上限 {budget_max} 元")
        if out_of_budget:
            status_map[gift] = "budget_exceed"
            removed.append(gift)
            interception_reasons[gift] = "；".join(interception_details)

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
            raise ValueError("所有维度权重为 0，无法计算。")

    core_dimensions = [d for d in dimensions if d.get("category") == "核心爱好"]
    core_total_weight = sum(float(d["weight"]) for d in core_dimensions)

    # ========================================================================
    # Python 端计算加权总分
    #   注意：active_gifts 不包括 taboo 和 budget_exceed 的礼物；
    #   price_unknown 的礼物仍然参与排序，但价格栏显示"待确认"
    # ========================================================================
    active_gifts = [g for g in gift_list if g not in removed]
    if not active_gifts:
        raise ValueError("所有礼物都被预算或禁忌拦截，无法生成推荐。请调整预算或清单。")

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
        if core_total_weight > 0:
            core_score = sum(
                float(dim["weight"]) * dim_scores.get(dim["name"], 50)
                for dim in core_dimensions
            ) / core_total_weight
            core_score = round(core_score, 2)
        else:
            # 没有可用的核心爱好权重时，以总分作为同分排序依据
            core_score = total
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
    # 正式 Top 3 仅保留价格明确且未拦截的礼物；价格待确认项单独展示
    top3 = [item for item in results if item["status"] == "ok"][:3]
    price_unknown_recommendations = [
        item for item in results if item["status"] == "price_unknown"
    ]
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
            "intercept_reason": interception_reasons.get(gift, ""),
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
        lines.append(f"> ⚠️ 评价不完整礼物：{', '.join(sorted(incomplete_gifts))}（缺失维度先补 50，再按档位纠正为 60）")
    lines.append("")
    lines.append("---")
    lines.append("")

    # === 计算与校验说明 ===
    lines.append("### 📝 计算与校验说明")
    lines.append("")
    lines.append("- **总分公式**：总分 = Σ(维度权重 × 维度得分) / 100")
    lines.append("- **核心分公式**：核心分 = Σ(核心爱好权重 × 得分) / Σ(核心爱好权重)（用于同分排序；核心爱好总权重为 0 时取总分）。")
    lines.append("- **排序规则**：按（总分、核心分）降序排列。")
    lines.append("- **打分校验**：非 0/40/60/80/100 的分数会按分界线强制纠正并记录。")
    lines.append("- **理由安检**：高分维度的理由若无法溯源到收礼人画像，该维度降 20 分。")
    lines.append("")
    lines.append("---")
    lines.append("")

    # === Top 3 ===
    lines.append("## 🏆 Top 3 推荐（含详细推导）")
    lines.append("")
    if not top3:
        lines.append("暂无价格明确且通过预算、禁忌筛选的礼物。")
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
        lines.append(f"- **核心分**：**{item['core_score']}**")
        lines.append(f"- **预估价格**：{price_display}")
        lines.append(f"- **计算推导**：`{formula}`")
        lines.append(f"- **推荐理由**：{reason}")
        if item["incomplete"]:
            lines.append("- ⚠️ 该礼物存在漏评分，缺失维度先补 50，再按档位纠正为 60")
        lines.append("")

    # === 价格待确认的高分推荐：不参与正式 Top 3 ===
    if price_unknown_recommendations:
        lines.append("### ⚠️ 待确认价格推荐 (未进行预算拦截)")
        lines.append("")
        lines.append("> 以下按总分、核心分降序展示，请人工确认价格并核对预算后再决策。")
        lines.append("")
        for item in price_unknown_recommendations:
            gift = item["gift"]
            reason = reasons.get(gift, "（模型未提供理由）")
            tag = "  ⚠️ 评价不完整" if item["incomplete"] else ""
            lines.append(f"#### {gift}{tag}")
            lines.append("")
            lines.append(f"- **匹配度**：**{item['total']}%**")
            lines.append(f"- **核心分**：**{item['core_score']}**")
            lines.append(f"- **推荐理由**：{reason}")
            if item["incomplete"]:
                lines.append("- ⚠️ 该礼物存在漏评分，缺失维度先补 50，再按档位纠正为 60")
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
        remark_parts = []
        if r.get("incomplete"):
            remark_parts.append("评价不完整")
        if r.get("intercept_reason"):
            remark_parts.append(r["intercept_reason"])
        remark = "；".join(remark_parts)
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

    # === 异常与警告汇总：完整列出程序侧校验结果 ===
    lines.append("### 🚨 异常与警告汇总")
    lines.append("")
    warning_groups = [
        (
            "拦截原因（interception_reasons）",
            [f"礼物【{g}】：{interception_reasons[g]}" for g in removed],
        ),
        (
            "价格待确认（price_warnings）",
            price_warning_details,
        ),
        (
            "漏评分与类型异常（score_warnings）",
            [f"礼物【{g}】维度【{dn}】：{reason}" for g, dn, reason in score_warnings],
        ),
        (
            "打分档位纠正（score_clamp_warnings）",
            [
                f"礼物【{g}】维度【{dn}】：{original} → {clamped}"
                for g, dn, original, clamped in score_clamp_warnings
            ],
        ),
        (
            "理由反向安检降分（reason_penalty_warnings）",
            [
                f"礼物【{g}】维度【{dn}】：理由未匹配画像，{original} → {penalized}"
                for g, dn, original, penalized in reason_penalty_warnings
            ],
        ),
    ]
    for warning_title, warning_entries in warning_groups:
        lines.append(f"#### {warning_title}（{len(warning_entries)} 条）")
        lines.append("")
        if warning_entries:
            for entry in warning_entries:
                lines.append(f"- {entry}")
        else:
            lines.append("- 无")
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
        "price_unknown_recommendations": price_unknown_recommendations,
        "removed": removed,
        "interception_reasons": interception_reasons,
        "status_map": status_map,
        "active_gifts": active_gifts,
        # 价格
        "prices": prices,
        "price_warnings": price_warnings,
        "price_warning_details": price_warning_details,
        # 分数
        "scores": scores,
        "score_warnings": score_warnings,
        "score_clamp_warnings": score_clamp_warnings,
        "incomplete_gifts": incomplete_gifts,
        # 理由
        "reasons": reasons,
        "reason_warnings": reason_warnings,
        "reason_penalty_warnings": reason_penalty_warnings,
        # 附加
        "greeting": greeting,
        "advice": advice,
        "total_weight": total_weight,
        # Markdown 报告
        "md_report": md_report,
    }

    return result_dict
