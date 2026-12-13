"""第一张 LangGraph 图。

形状（这一轮是直线，没有分支、没有环）：

    START → parse_intent → generate_sql → validate_sql → execute_sql → END

四个节点里，`parse_intent` 和 `generate_sql` 现在是**写死的常量**；`validate_sql` 和
`execute_sql` 调的是前两轮做好的真模块。这样这一轮只考一件事：图怎么跑、state 怎么流。

后面几轮各自替换一个零件：
    I6 → parse_intent 换成真模型     I7 → generate_sql 换成真模型
    I8 → 把节点里那个 if 抬到图上，变成条件边     I9 → 加回边和重试上限
"""

from __future__ import annotations

import sys
import uuid

from langgraph.graph import END, START, StateGraph

from app.agent.state import CopilotState
from app.sql.executor import execute as run_query
from app.sql.validator import validate_sql as run_validator

DEMO_QUESTION = "最近 30 天每天的商品发布成功率是多少？"


# --------------------------------------------------------------------------
# 节点：一个个普通函数。入参是当前 state，返回"要改的那几个键"。
# --------------------------------------------------------------------------

def parse_intent(state: CopilotState) -> dict:
    """① 自然语言 → 结构化意图。

    I5 里写死：任务是聚合、指标是发布成功率、维度是日期、范围是最近 30 天。
    I6 会把函数体换成一次真实的 LLM 结构化输出调用，输入的 user_question 不变。
    """
    return {
        "intent": {
            "task_type": "aggregation",
            "entities": ["publish_attempts"],
            "metrics": ["发布成功率"],
            "dimensions": ["日期"],
            "time_range": "last_30_days",
            "clarification_needed": False,
        }
    }


def generate_sql(state: CopilotState) -> dict:
    """② 意图 → SQL 候选。

    I5 里写死这条 SQL；I7 会让模型根据 intent + schema 生成它。
    注意 SQL 里没用 LIMIT：校验器会补上 200。
    """
    return {
        "sql_candidate": {
            "sql": (
                "SELECT DATE(attempted_at) AS day, "
                "       COUNT(*) AS attempts, "
                "       SUM(success) AS success_count, "
                "       ROUND(AVG(success) * 100, 1) AS success_rate_pct "
                "FROM publish_attempts "
                "WHERE attempted_at >= CURDATE() - INTERVAL 30 DAY "
                "GROUP BY day "
                "ORDER BY day"
            ),
            "explanation": "按天统计发布尝试总数、成功数与成功率",
            "tables_used": ["publish_attempts"],
            "assumptions": ["成功率的分子是 success=1 的尝试次数"],
        }
    }


def validate_sql(state: CopilotState) -> dict:
    """③ AST 校验。只有这里产出的 `sql` 才允许被执行。

    注意 state 里的分工：sql_candidate 是"模型想执行的"，validation_result.sql 是
    "程序允许执行的"。两者是有可能不一样的（校验器会补 LIMIT）。
    """
    candidate = state.get("sql_candidate") or {}
    result = run_validator(candidate.get("sql", ""))
    return {
        "validation_result": {
            "ok": result.ok,
            "rule": result.rule,
            "message": result.message,
            "sql": result.sql,
        }
    }


def execute_sql(state: CopilotState) -> dict:
    """④ 只执行校验通过的那条语句。

    这里有个 if：校验没过就直接返回错误，不去碰数据库。

    这个 if 是"藏在节点里的控制流"——图上看不出有分支，只有读代码才知道。
    I8 会把它抬到图上，变成一条真正的条件边（校验失败 → END），
    那时候连"要不要进执行节点"都由图的形状决定，而不是由函数里的 if 决定。
    """
    validation = state.get("validation_result") or {}
    if not validation.get("ok"):
        return {
            "error": f"SQL 未通过校验（{validation.get('rule')}），拒绝执行。",
            "execution_result": None,
        }

    result = run_query(validation["sql"])
    # mode="json" 把 datetime/Decimal 转成字符串，state 才能进 JSON / Langfuse
    return {"execution_result": result.model_dump(mode="json")}


# --------------------------------------------------------------------------
# 组图
# --------------------------------------------------------------------------

def build_graph():
    builder = StateGraph(CopilotState)

    builder.add_node("parse_intent", parse_intent)
    builder.add_node("generate_sql", generate_sql)
    builder.add_node("validate_sql", validate_sql)
    builder.add_node("execute_sql", execute_sql)

    builder.add_edge(START, "parse_intent")
    builder.add_edge("parse_intent", "generate_sql")
    builder.add_edge("generate_sql", "validate_sql")
    builder.add_edge("validate_sql", "execute_sql")
    builder.add_edge("execute_sql", END)

    # name 会出现在 LangSmith/Langfuse 的轨迹里，起个稳定的名字，别以后改
    return builder.compile(name="db-copilot")


graph = build_graph()


# --------------------------------------------------------------------------

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")

    print("=== 图的结构（Mermaid，可以直接粘到支持 mermaid 的地方看）===")
    print(graph.get_graph().draw_mermaid())

    initial_state = {
        "request_id": uuid.uuid4().hex,
        "thread_id": "demo-thread",
        "user_question": DEMO_QUESTION,
        "retry_count": 0,
    }

    print("\n=== 输入 ===")
    print(f"user_question: {initial_state['user_question']}")

    final_state = graph.invoke(initial_state)

    print("\n=== 输出：state 里有什么 ===")
    print("keys:", sorted(k for k in final_state if final_state[k] is not None))
    print("\nintent:", final_state["intent"])

    validation = final_state["validation_result"]
    print(f"\n校验: ok={validation['ok']} rule={validation['rule']}")
    print("执行用的 SQL（校验器补过 LIMIT）:")
    print("  " + validation["sql"].replace("\n", "\n  "))

    execution = final_state["execution_result"]
    print(f"\n执行: 成功={execution['success']} 行数={execution['row_count']} 耗时={execution['elapsed_ms']}ms")
    print("前 5 行:")
    for row in execution["rows"][:5]:
        print("  ", row)
