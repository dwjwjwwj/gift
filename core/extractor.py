"""环境配置、LLM 客户端及第一次信息抽取。"""
import json
import os
import re
from pathlib import Path

from dotenv import load_dotenv
import openai
from openai import OpenAI


# ============================================================================
# 安全配置（.env 仅留本机；已有环境变量优先）
# ============================================================================
load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
required = ("COURSE_API_KEY", "COURSE_BASE_URL", "COURSE_MODEL")
missing = [name for name in required if not os.environ.get(name, "").strip()]


# ============================================================================
# 单次输入 + 大模型信息提取的 Prompt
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


def create_llm_client():
    """按原配置创建 LLM 客户端，失败时抛出可捕获异常。"""
    if missing:
        raise ValueError("缺少配置：" + "、".join(missing) + "。请在 .env 中配置 COURSE_API_KEY / COURSE_BASE_URL / COURSE_MODEL。")

    try:
        llm_client = OpenAI(
            api_key=os.environ["COURSE_API_KEY"],
            base_url=os.environ["COURSE_BASE_URL"],
            timeout=120.0,
            max_retries=2,
        )
        llm_model = os.environ["COURSE_MODEL"]
    except Exception as e:
        raise ValueError(f"LLM 客户端初始化失败：{e}") from e

    return llm_client, llm_model


# ============================================================================
# 辅助函数：LLM 调用（统一异常返回）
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


def extract_fields(text: str) -> dict:
    """执行第一次信息抽取，并返回后续阶段所需的字段。"""
    llm_client, llm_model = create_llm_client()

    success, result = call_llm(
        llm_client, llm_model,
        [
            {"role": "system", "content": EXTRACTOR_PROMPT},
            {"role": "user", "content": text},
        ],
        temperature=0.0,
    )
    if not success:
        raise ValueError(f"【提取阶段】{result}")
    extracted = result

    raw_gifts = extracted.get("gifts", "无").strip()
    raw_profile = extracted.get("profile", "无").strip()
    raw_budget = extracted.get("budget", "无").strip()
    raw_taboo = extracted.get("taboos", "无").strip()

    # --- 字段校验 ---
    if not raw_gifts or raw_gifts in ("无", "none", "None", ""):
        raise ValueError("未能提取到礼物清单，请在需求中明确列出备选礼物。")
    if not raw_profile or raw_profile in ("无", "none", "None", ""):
        raw_profile = "无特殊描述"

    gift_list = [g.strip() for g in raw_gifts.replace("，", ",").split(",") if g.strip()]
    if len(gift_list) < 2:
        raise ValueError("至少需要 2 个礼物，请列出更多备选。")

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
