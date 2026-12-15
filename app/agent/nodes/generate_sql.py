"""节点 ②：SQL 生成 —— 让模型看着表结构写 SQL。

和 parse_intent 同一个套路：
    读 prompt 文件 → 把「问题 + 意图 + 表结构」拼成一条消息 → with_structured_output(SQLCandidate)
唯一不习惯的地方：这里有两个"外部世界"——模型和数据库元数据，所以函数里多了一步 load_schema_text()。

生成出来的 SQL 只是「候选」：真正能不能跑，要看下一步 validate_sql。
提示词里的规则（只用白名单表、单条 SELECT、MySQL 方言…）是软约束；
validator 的 AST 检查是硬约束。两道都要有。
"""

from __future__ import annotations

import json
import sys
from functools import lru_cache
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from app.agent.state import CopilotState
from app.llm.client import get_llm
from app.models.schemas import SQLCandidate
from app.rag.schema_loader import load_schema_text

PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "sql_generator.txt"


@lru_cache(maxsize=1)
def _system_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def _structured_llm():
    return get_llm().with_structured_output(SQLCandidate)


def generate_sql(state: CopilotState) -> dict:
    intent = state.get("intent") or {}

    # 意图解析已经说了「需要追问」：不调模型、不写 SQL，直接把决定交给下一步。
    # I8 会在图上加一条条件边，走到这里时直接去 END；在那之前这里先短路成一个空候选。
    if intent.get("clarification_needed"):
        return {
            "schema_context": None,
            "sql_candidate": {
                "sql": "",
                "explanation": "",
                "tables_used": [],
                "assumptions": [],
                "needs_clarification": True,
            },
        }

    schema_text = load_schema_text()

    user_message = (
        f"用户问题：{state['user_question']}\n\n"
        f"结构化意图（JSON）：{json.dumps(intent, ensure_ascii=False)}\n\n"
        f"{schema_text}"
    )

    candidate = _structured_llm().invoke(
        [SystemMessage(_system_prompt()), HumanMessage(user_message)]
    )
    if not isinstance(candidate, SQLCandidate):
        candidate = SQLCandidate(**candidate)

    return {
        "schema_context": schema_text,
        "sql_candidate": candidate.model_dump(),
    }


if __name__ == "__main__":
    # 手动验收：解析 → 生成 → 校验 → 执行，看模型写的 SQL 能不能查出真数据
    sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

    from app.agent.nodes.parse_intent import parse_intent
    from app.sql.executor import execute
    from app.sql.validator import validate_sql

    questions = [
        "最近 30 天每天的商品发布成功率是多少？",
        "最近 30 天每个城市的已支付订单数和成交金额是多少？",
        "最近 30 天发布失败率最高的前 5 个商家是哪些？",
    ]

    for question in questions:
        print("\n" + "=" * 72)
        print("问：", question)
        intent = parse_intent({"user_question": question})["intent"]
        candidate = generate_sql({"user_question": question, "intent": intent})["sql_candidate"]

        print("needs_clarification:", candidate["needs_clarification"])
        print("SQL:", candidate["sql"])
        if candidate["assumptions"]:
            print("假设:", candidate["assumptions"])

        if candidate["needs_clarification"] or not candidate["sql"]:
            print("（模型认为需要追问，跳过执行）")
            continue

        validation = validate_sql(candidate["sql"])
        print("校验:", validation.ok, validation.rule, validation.message or "")
        if not validation.ok:
            continue

        result = execute(validation.sql)
        print("执行:", result.success, f"行数={result.row_count}", f"耗时={result.elapsed_ms}ms",
              result.safe_error_message or "")
        for row in result.rows[:3]:
            print("   ", row)
