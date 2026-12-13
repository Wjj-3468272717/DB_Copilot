"""节点 ①：意图解析 —— 把用户问题变成 QueryIntent。

这一轮唯一的变化：函数体从"返回写死的 dict"换成了"真实调用模型"。
节点签名、返回值形状、在 state 里的位置都没变 —— 这正是上一轮把图跑通的好处：
换零件不影响图。

Prompt 放在 app/agent/prompts/intent_parser.txt，不写进代码：
改措辞不需要改代码，也方便以后做版本管理（spec §12）。
"""

from __future__ import annotations

import sys
import time
from functools import lru_cache
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from app.agent.state import CopilotState
from app.llm.client import get_llm
from app.models.schemas import QueryIntent

PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "intent_parser.txt"


@lru_cache(maxsize=1)
def _system_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def _structured_llm():
    """把 chat model 包成一个"直接吐 QueryIntent"的对象。

    with_structured_output 做两件事：
    1. 把 QueryIntent 的 JSON Schema 交给模型（DeepSeek 走 function calling）；
    2. 把模型的返回解析成 QueryIntent 实例——字段名错、枚举值错会在这里抛错，
       而不是带着脏数据流到下游。
    """
    return get_llm().with_structured_output(QueryIntent)


def parse_intent(state: CopilotState) -> dict:
    intent = _structured_llm().invoke(
        [
            SystemMessage(_system_prompt()),
            HumanMessage(state["user_question"]),
        ]
    )
    # 个别版本会返回 dict，这里兼容一下，保证 state 里一定是 dict
    if not isinstance(intent, QueryIntent):
        intent = QueryIntent(**intent)
    return {"intent": intent.model_dump()}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")

    questions = [
        "最近 30 天每天的商品发布成功率是多少？",
        "哪些商家的商品发布失败率明显高于平均水平？",
        "最近的情况怎么样？",
    ]

    for question in questions:
        started = time.perf_counter()
        result = parse_intent({"user_question": question})
        elapsed = int((time.perf_counter() - started) * 1000)
        intent = result["intent"]
        print(f"\n问：{question}   ({elapsed}ms)")
        print(f"  task_type           = {intent['task_type']}")
        print(f"  metrics             = {intent['metrics']}")
        print(f"  dimensions          = {intent['dimensions']}")
        print(f"  entities            = {intent['entities']}")
        print(f"  time_range          = {intent['time_range']!r}")
        print(f"  clarification_needed= {intent['clarification_needed']}")
        print(f"  missing_information = {intent['missing_information']}")
