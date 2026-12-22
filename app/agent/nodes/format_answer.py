"""节点：结果分析与成答（spec §4.7）。

输出固定四段：查询结果 / 计算结果 / 分析解释 / 假设与限制。

分工是刻意的：
- **查询结果** 由程序从 `execution_result` 直接渲染——模型碰不到，所以"编造查询结果"在结构上不可能；
- **计算结果 / 分析解释 / 假设与限制** 由模型写（结构化 AnswerDraft），但程序会再追加确定性的限制说明
  （行数是否触顶、SQL 生成时的口径假设、相对时间的基准）；
- **失败路径和空结果不调模型**：失败原文照实说，0 行就照实说"没查到"，不给模型编故事的机会。
"""

from __future__ import annotations

import json
import sys
from functools import lru_cache
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from app.agent.state import CopilotState
from app.core.config import settings
from app.llm.client import get_llm
from app.models.schemas import AnswerDraft

PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "answer.txt"

# 给模型看的行数上限；超过时 final_answer 里会明确写"分析仅基于前 N 行"
ANALYSIS_ROW_LIMIT = 50
# final_answer 里展示给用户的行数
PREVIEW_ROWS = 10


@lru_cache(maxsize=1)
def _system_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def _structured_llm():
    return get_llm().with_structured_output(AnswerDraft)


def format_answer(state: CopilotState) -> dict:
    validation = state.get("validation_result") or {}
    execution = state.get("execution_result") or {}

    # ① 失败路径（校验拒绝 / 重试到上限 / 不可重试错误）：确定性文案，不调模型
    if not validation.get("ok") or not execution.get("success"):
        reason = (
            state.get("error")
            or validation.get("message")
            or execution.get("safe_error_message")
            or "查询未能完成。"
        )
        return {"final_answer": f"【查询失败】\n{reason}", "analysis": None}

    # ② 空结果：如实说"没查到"，不说"业务上不存在"
    row_count = execution.get("row_count", 0)
    if row_count == 0:
        answer = _compose(
            result_section="查询执行成功，但返回 0 行。",
            calculations=[],
            interpretation=(
                "在当前查询条件下没有查到数据。这只表示该条件下没有匹配记录，"
                "不能据此断定业务上不存在这种情况。"
            ),
            limitations=_deterministic_limitations(state, execution),
        )
        return {"final_answer": answer, "analysis": None}

    # ③ 正常路径：模型只写三段，第一段程序生成
    rows = execution.get("rows") or []
    columns = execution.get("columns") or []
    sample = rows[:ANALYSIS_ROW_LIMIT]

    user_message = (
        f"用户问题：{state.get('user_question', '')}\n\n"
        f"SQL：\n{(state.get('sql_candidate') or {}).get('sql', '')}\n\n"
        f"查询返回：列={json.dumps(columns, ensure_ascii=False)}，行数={row_count}\n"
        f"结果数据（前 {len(sample)} 行，JSON）：\n"
        f"{json.dumps(sample, ensure_ascii=False, default=str)}"
    )

    draft = _structured_llm().invoke(
        [SystemMessage(_system_prompt()), HumanMessage(user_message)]
    )
    if not isinstance(draft, AnswerDraft):
        draft = AnswerDraft(**draft)

    limitations = list(draft.limitations) + _deterministic_limitations(state, execution)
    answer = _compose(
        result_section=_render_result(execution),
        calculations=draft.calculations,
        interpretation=draft.interpretation,
        limitations=limitations,
    )
    return {"final_answer": answer, "analysis": draft.interpretation}


# --------------------------------------------------------------------------

def _render_result(execution: dict) -> str:
    """把查询结果渲染成一段 Markdown 表格（纯程序生成，模型改不了）。"""
    columns = execution.get("columns") or []
    rows = execution.get("rows") or []
    row_count = execution.get("row_count", len(rows))

    lines = [f"查询成功，返回 {row_count} 行，列：{', '.join(columns)}。"]
    if rows:
        lines.append("| " + " | ".join(columns) + " |")
        lines.append("| " + " | ".join("---" for _ in columns) + " |")
        for row in rows[:PREVIEW_ROWS]:
            lines.append("| " + " | ".join(str(row.get(c, "")) for c in columns) + " |")
        if row_count > PREVIEW_ROWS:
            lines.append(f"（仅展示前 {PREVIEW_ROWS} 行）")
    return "\n".join(lines)


def _deterministic_limitations(state: CopilotState, execution: dict) -> list[str]:
    limits: list[str] = []

    row_count = execution.get("row_count", 0)
    if row_count >= settings.sql_row_limit:
        limits.append(
            f"返回行数达到上限 {settings.sql_row_limit} 行，结果可能不完整，不能当作全量数据。"
        )
    if row_count > ANALYSIS_ROW_LIMIT:
        limits.append(f"分析仅基于前 {ANALYSIS_ROW_LIMIT} 行数据，其余行未参与计算。")

    for assumption in (state.get("sql_candidate") or {}).get("assumptions") or []:
        limits.append(f"口径假设：{assumption}")

    limits.append("相对时间（如“最近 30 天”）以查询执行时数据库的当前日期为准。")
    return limits


def _compose(
    result_section: str,
    calculations: list[str],
    interpretation: str,
    limitations: list[str],
) -> str:
    parts: list[str] = ["【查询结果】", result_section.strip(), ""]
    parts += ["【计算结果】"]
    parts += [f"- {item}" for item in calculations] or ["- （无）"]
    parts += ["", "【分析解释】", interpretation.strip(), ""]
    parts += ["【假设与限制】"]
    parts += [f"- {item}" for item in limitations] or ["- （无）"]
    return "\n".join(parts)


if __name__ == "__main__":
    # 手动验收：uv run python -m app.agent.nodes.format_answer
    sys.stdout.reconfigure(encoding="utf-8")

    from app.sql.executor import execute

    sql = "SELECT COUNT(*) AS paid_orders, SUM(amount) AS gmv FROM orders WHERE status = 'paid'"
    result = execute(sql)
    state = {
        "user_question": "已支付订单一共多少单、成交额多少？",
        "intent": {"task_type": "aggregation", "metrics": ["订单量", "成交额"]},
        "sql_candidate": {"sql": sql, "assumptions": ["成交额按 orders.amount 计算"]},
        "validation_result": {"ok": True, "sql": sql},
        "execution_result": result.model_dump(mode="json"),
    }
    print(format_answer(state)["final_answer"])
