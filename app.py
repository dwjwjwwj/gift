"""礼物挑选助手 Streamlit 网页版。"""
import re

import streamlit as st

from core import engine, evaluator, extractor


st.set_page_config(page_title="礼物挑选助手", page_icon="🎁")


STATUS_LABELS = {
    "ok": "✅ 可推荐",
    "price_unknown": "⚠️ 价格待确认",
    "budget_exceed": "⚠️ 预算超支",
    "taboo": "⛔ 禁忌拦截",
    "unknown": "❓ 未知",
}
RANK_EMOJIS = ["🥇", "🥈", "🥉"]


st.session_state.setdefault("parse_succeeded", False)
st.session_state.setdefault("extracted_data", None)
st.session_state.setdefault("ranking_result", None)
st.session_state.setdefault("conditions_modified", False)


def invalidate_recommendations():
    """人工条件发生变化时，立即作废旧推荐结果。"""
    st.session_state.ranking_result = None
    st.session_state.conditions_modified = True


def build_extracted_data(raw_gifts, raw_profile, raw_budget, raw_taboo):
    """将人工校对字段转换为 core 的既有输入结构，规则与 extractor 保持一致。"""
    raw_gifts = raw_gifts.strip()
    raw_profile = raw_profile.strip()
    raw_budget = raw_budget.strip()
    raw_taboo = raw_taboo.strip()

    if not raw_gifts or raw_gifts in ("无", "none", "None", ""):
        raise ValueError("未能提取到礼物清单，请在需求中明确列出备选礼物。")
    if not raw_profile or raw_profile in ("无", "none", "None", ""):
        raw_profile = "无特殊描述"

    gift_list = [g.strip() for g in raw_gifts.replace("，", ",").split(",") if g.strip()]
    if len(gift_list) < 2:
        raise ValueError("至少需要 2 个礼物，请列出更多备选。")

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

    return {
        "raw_gifts": raw_gifts,
        "raw_profile": raw_profile,
        "raw_budget": raw_budget,
        "raw_taboo": raw_taboo,
        "gift_list": gift_list,
        "budget_min": budget_min,
        "budget_max": budget_max,
        "taboo_list": taboo_list,
    }


def price_display(price):
    return "待确认" if price is None else f"{price} 元"


def render_gift_card(item, result, rank=None):
    gift = item["gift"]
    title = f"{RANK_EMOJIS[rank]} {gift}" if rank is not None else gift
    with st.container(border=True):
        st.subheader(title)
        if item.get("incomplete"):
            st.warning("评价不完整：缺失维度先补 50，再按档位纠正为 60。")

        columns = st.columns(3)
        columns[0].metric("匹配度", f"{item['total']}%")
        columns[1].metric("核心分", item["core_score"])
        columns[2].metric("预估价格", price_display(item["price"]))

        st.markdown(f"**推荐理由**：{result['reasons'].get(gift, '（模型未提供理由）')}")
        st.caption("计算推导")
        st.code(item["formula"], language=None)


def render_warnings(result):
    warning_count = 0

    price_details = result.get("price_warning_details") or [
        f"礼物【{gift}】价格待确认，未进行预算拦截。"
        for gift in result["price_warnings"]
    ]
    for detail in price_details:
        st.warning(detail)
        warning_count += 1

    for gift in result["removed"]:
        reason = result.get("interception_reasons", {}).get(gift)
        if reason:
            st.warning(f"礼物【{gift}】：{reason}")
            warning_count += 1

    for gift, dimension, reason in result["score_warnings"]:
        st.warning(f"评分异常：礼物【{gift}】维度【{dimension}】，{reason}。")
        warning_count += 1

    for gift, dimension, original, clamped in result["score_clamp_warnings"]:
        st.warning(
            f"打分档位纠正：礼物【{gift}】维度【{dimension}】，"
            f"{original} → {clamped}。"
        )
        warning_count += 1

    for gift, dimension, original, penalized in result["reason_penalty_warnings"]:
        st.warning(
            f"理由反向安检降分：礼物【{gift}】维度【{dimension}】，"
            f"理由未匹配画像，{original} → {penalized}。"
        )
        warning_count += 1

    for gift, reason in result["reason_warnings"]:
        current_reason = result["reasons"].get(gift, "（模型未提供理由）")
        st.warning(f"推荐理由警告：礼物【{gift}】，{reason}。当前理由：{current_reason}")
        warning_count += 1

    if warning_count == 0:
        st.success("未发现异常或警告。")


def build_detail_rows(result):
    rows = []
    for rank, item in enumerate(result["results"], start=1):
        rows.append({
            "排名": str(rank),
            "礼物名称": item["gift"],
            "预估价格": price_display(item["price"]),
            "状态": STATUS_LABELS.get(item["status"], item["status"]),
            "最终得分": f"{item['total']}%",
            "核心分": str(item["core_score"]),
            "备注": "评价不完整" if item.get("incomplete") else "",
        })

    for gift in result["removed"]:
        status = result["status_map"].get(gift, "unknown")
        rows.append({
            "排名": "-",
            "礼物名称": gift,
            "预估价格": price_display(result["prices"].get(gift)),
            "状态": STATUS_LABELS.get(status, status),
            "最终得分": "-",
            "核心分": "-",
            "备注": result.get("interception_reasons", {}).get(gift, "具体原因缺失，请重新评估"),
        })
    return rows


st.title("🎁 礼物挑选助手")
st.caption("先解析需求并人工校对，再开始评估打分。")

st.header("1. 输入与解析")
raw_input = st.text_area(
    "送礼需求",
    key="raw_input",
    height=140,
    placeholder="例如：送同事小王，喜欢玩原神，备选机械键盘、口红，预算500元以内……",
)

if st.button("解析需求", type="primary"):
    st.session_state.parse_succeeded = False
    st.session_state.extracted_data = None
    st.session_state.ranking_result = None
    st.session_state.conditions_modified = False

    if not raw_input.strip():
        st.error("请输入送礼需求后再解析。")
    else:
        try:
            with st.spinner("正在解析需求……"):
                extracted = extractor.extract_fields(raw_input)
        except Exception as exc:
            st.error(f"解析失败：{exc}")
        else:
            st.session_state.extracted_data = extracted
            st.session_state.parse_succeeded = True
            st.session_state.gifts_input = extracted["raw_gifts"]
            st.session_state.profile_input = extracted["raw_profile"]
            st.session_state.budget_input = extracted["raw_budget"]
            st.session_state.taboo_input = extracted["raw_taboo"]
            st.success("解析成功，请人工校对以下字段。")

if st.session_state.parse_succeeded:
    st.header("2. 人工校对")
    st.text_input("礼物清单", key="gifts_input", on_change=invalidate_recommendations)
    st.text_area("收礼人画像", key="profile_input", height=100, on_change=invalidate_recommendations)
    st.text_input("预算", key="budget_input", on_change=invalidate_recommendations)
    st.text_input("禁忌", key="taboo_input", on_change=invalidate_recommendations)

    if st.session_state.conditions_modified:
        st.warning("条件已修改，请重新点击开始评估")

    if st.button("开始评估打分", type="primary"):
        st.session_state.ranking_result = None
        st.session_state.conditions_modified = False
        try:
            current_data = build_extracted_data(
                st.session_state.gifts_input,
                st.session_state.profile_input,
                st.session_state.budget_input,
                st.session_state.taboo_input,
            )
            with st.spinner("正在评估、校验并排序……"):
                raw_llm_data = evaluator.evaluate_gifts(current_data)
                ranking_result = engine.process_ranking(current_data, raw_llm_data)
        except Exception as exc:
            st.error(f"评估失败：{exc}")
        else:
            st.session_state.extracted_data = current_data
            st.session_state.ranking_result = ranking_result
            st.success("评估完成。")

result = st.session_state.ranking_result
if result is not None and not st.session_state.conditions_modified:
    st.header("3. 评估与展示")

    st.subheader("异常与警告")
    render_warnings(result)

    top_tab, detail_tab, blocked_tab = st.tabs([
        "🏆 Top 3 推荐",
        "📋 完整明细表",
        "⛔ 被拦截列表",
    ])

    with top_tab:
        formal_top3 = [
            item for item in result["top3"]
            if item["status"] == "ok" and item["price"] is not None
        ]
        if formal_top3:
            for rank, item in enumerate(formal_top3):
                render_gift_card(item, result, rank)
        else:
            st.info("暂无价格明确且通过预算、禁忌筛选的礼物。")

        if result["price_unknown_recommendations"]:
            st.subheader("⚠️ 待确认价格推荐 (未进行预算拦截)")
            st.caption("以下礼物仍按总分、核心分降序排列，请确认价格后再决策。")
            for item in result["price_unknown_recommendations"]:
                render_gift_card(item, result)

    with detail_tab:
        st.dataframe(build_detail_rows(result), width="stretch", hide_index=True)

    with blocked_tab:
        if result["removed"]:
            blocked_rows = []
            for gift in result["removed"]:
                status = result["status_map"].get(gift, "unknown")
                blocked_rows.append({
                    "礼物名称": gift,
                    "状态": STATUS_LABELS.get(status, status),
                    "拦截原因": result.get("interception_reasons", {}).get(gift, "具体原因缺失，请重新评估"),
                    "预估价格": price_display(result["prices"].get(gift)),
                    "模型理由": result["reasons"].get(gift, "（模型未提供理由）"),
                })
            st.dataframe(blocked_rows, width="stretch", hide_index=True)
        else:
            st.info("没有被预算或禁忌拦截的礼物。")

    st.download_button(
        "下载 Markdown 报告",
        data=result["md_report"],
        file_name="礼物推荐报告.md",
        mime="text/markdown",
    )
