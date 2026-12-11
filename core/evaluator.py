"""第二次 LLM 调用：维度拆解、价格估算和满足度打分。"""
from .extractor import call_llm, create_llm_client


# ============================================================================
# 任务提示词 —— 绝对禁止 Markdown，只输出纯 JSON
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


def evaluate_gifts(extracted_data: dict) -> dict:
    """执行第二次 LLM 调用，返回模型原始 JSON。"""
    llm_client, llm_model = create_llm_client()

    gift_list = extracted_data["gift_list"]
    raw_profile = extracted_data["raw_profile"]
    budget_min = extracted_data["budget_min"]
    budget_max = extracted_data["budget_max"]
    taboo_list = extracted_data["taboo_list"]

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
        raise ValueError(f"【打分阶段】{result}")

    data = result
    required_keys = {"dimensions", "scores", "reasons", "prices"}
    missing_keys = required_keys - set(data.keys())
    if missing_keys:
        raise ValueError(f"JSON 缺少必要字段：{missing_keys}")

    return data
