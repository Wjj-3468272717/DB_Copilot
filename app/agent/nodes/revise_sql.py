"""节点：根据执行错误重写 SQL。

每调用一次，`retry_count` 加 1。真正的"最多重试 2 次"由边上的
`route_after_error` 检查 `retry_count < MAX_RETRIES` 来保证——节点自己不管上限，
只负责"改一版新的出来"。

改写后的 SQL 不会直接执行：它回到 validate_sql，重新过一遍完整 AST 校验
（spec §4.6：每次修正后的 SQL 都必须重新经过完整 AST 校验）。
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

PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "sql_reviser.txt"


@lru_cache(maxsize=1)
def _system_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def _structured_llm():
    return get_llm().with_structured_output(SQLCandidate)


def revise_sql(state: CopilotState) -> dict:
    previous = state.get("sql_candidate") or {}
    execution = state.get("execution_result") or {}
    schema_text = state.get("schema_context") or load_schema_text()

    user_message = (
        f"用户问题：{state['user_question']}\n\n"
        f"结构化意图（JSON）：{json.dumps(state.get('intent') or {}, ensure_ascii=False)}\n\n"
        f"上一次的 SQL：\n{previous.get('sql', '')}\n\n"
        f"执行错误（{execution.get('error_code')}）：{execution.get('safe_error_message')}\n\n"
        f"{schema_text}"
    )

    revised = _structured_llm().invoke(
        [SystemMessage(_system_prompt()), HumanMessage(user_message)]
    )
    if not isinstance(revised, SQLCandidate):
        revised = SQLCandidate(**revised)

    return {
        "sql_candidate": revised.model_dump(),
        "retry_count": state.get("retry_count", 0) + 1,
        "error": None,              # 旧错误先清掉；下一次失败会重新写
        "execution_result": None,   # 旧执行结果不能留，否则失败/成功会混在一起
    }


if __name__ == "__main__":
    # 手动验收：uv run python -m app.agent.nodes.revise_sql
    sys.stdout.reconfigure(encoding="utf-8")

    from app.sql.executor import execute

    state = {
        "user_question": "最近 30 天每天的商品发布成功率是多少？",
        "intent": {
            "task_type": "trend",
            "metrics": ["发布成功率"],
            "dimensions": ["日期"],
            "time_range": "最近30天",
        },
        "schema_context": load_schema_text(),
        "sql_candidate": {
            "sql": "SELECT attempt_date, COUNT(*) FROM publish_attempts GROUP BY attempt_date",
        },
        "retry_count": 0,
    }

    # 先用写错的字段名去执行，拿到真实错误，再交给修复器
    failed = execute(state["sql_candidate"]["sql"])
    print("错误 SQL 执行结果：", failed.success, failed.error_code, failed.safe_error_message)

    state["execution_result"] = failed.model_dump(mode="json")
    updated = revise_sql(state)
    print("\n修复后的 SQL：")
    print(updated["sql_candidate"]["sql"])
    print("\n假设：", updated["sql_candidate"]["assumptions"])
    print("retry_count ->", updated["retry_count"])
