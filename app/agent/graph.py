"""DB Copilot 的工作流图。

形状（I10：成功、校验拒绝、重试到上限都汇到 format_answer 出最终答案）：

                       ┌─ clarification_needed ─→ ask_clarification ─→ END
    START → parse_intent ┤
                       └─ 否则 ─→ generate_sql → validate_sql ─┐
                                                              ├─ ok ─→ execute_sql ─┐
                                                              └─ 不 ok ──────────────┤
                                                                                     ├─ 成功 ─→ format_answer ─→ END
                                                                                     └─ 失败 ─→ analyze_error ─┐
                                                                                                               ├─ 可重试且 <2 次 ─→ revise_sql ─→ validate_sql（回边）
                                                                                                               └─ 否则 ─→ format_answer ─→ END

所有"下一步去哪"的判断都写在**边**上（route_after_*），节点函数里不再藏 if。
看一眼 draw_mermaid 的输出就知道所有可能的路径。

节点们：
    parse_intent  真模型（I6）      generate_sql  真模型（I7）
    validate_sql  AST 校验器        execute_sql   只读执行器
    ask_clarification  纯格式化     analyze_error / revise_sql  错误分类与修复（I9）
    format_answer  四段式成答（I10）
"""

from __future__ import annotations

import sys
import uuid

from langgraph.graph import END, START, StateGraph

from app.agent.nodes.analyze_error import MAX_RETRIES, analyze_error, is_retryable
from app.agent.nodes.clarify import ask_clarification
from app.agent.nodes.format_answer import format_answer
from app.agent.nodes.generate_sql import generate_sql
from app.agent.nodes.parse_intent import parse_intent
from app.agent.nodes.revise_sql import revise_sql
from app.agent.state import CopilotState
from app.sql.executor import execute as run_query
from app.sql.validator import validate_sql as run_validator

DEMO_QUESTION = "最近 30 天每天的商品发布成功率是多少？"


# --------------------------------------------------------------------------
# 节点：入参 state，返回"要改的那几个键"
# --------------------------------------------------------------------------

def validate_sql(state: CopilotState) -> dict:
    """AST 校验。只有这里产出的 `sql` 才允许被执行。

    state 里的分工：sql_candidate 是"模型想执行的"，validation_result.sql 是
    "程序允许执行的"。两者可能不同（校验器会补 LIMIT）。
    """
    candidate = state.get("sql_candidate") or {}
    result = run_validator(candidate.get("sql", ""))

    update: dict = {
        "validation_result": {
            "ok": result.ok,
            "rule": result.rule,
            "message": result.message,
            "sql": result.sql,
        }
    }
    if not result.ok:
        # 只负责把失败原因写进 state，不负责决定去哪——去 END 是由边决定的
        update["error"] = f"SQL 未通过校验（{result.rule}）：{result.message}"
    return update


def execute_sql(state: CopilotState) -> dict:
    """只执行校验通过的那条语句。

    这里没有 if 了：能不能走到这个节点，由 route_after_validate 那条边决定。
    节点只做一件事——执行。
    """
    validation = state["validation_result"]
    result = run_query(validation["sql"])
    # mode="json" 把 datetime/Decimal 转成字符串，state 才能进 JSON / Langfuse
    update = {"execution_result": result.model_dump(mode="json")}
    if result.success:
        update["error"] = None  # 重试成功后，把上一次失败留下的错误描述清掉
    return update


# --------------------------------------------------------------------------
# 路由函数：只读 state、返回"下一步的标签"，不修改 state
# --------------------------------------------------------------------------

def route_after_parse(state: CopilotState) -> str:
    intent = state.get("intent") or {}
    if intent.get("clarification_needed"):
        return "ask_clarification"
    return "generate_sql"


def route_after_validate(state: CopilotState) -> str:
    validation = state.get("validation_result") or {}
    return "execute_sql" if validation.get("ok") else "format_answer"


def route_after_execute(state: CopilotState) -> str:
    """执行成功去成答；失败先去分类。"""
    execution = state.get("execution_result") or {}
    return "format_answer" if execution.get("success") else "analyze_error"


def route_after_error(state: CopilotState) -> str:
    """这是环的"闸门"：错误可修、且还没到上限，才允许回头再试一次。

    回边 revise_sql → validate_sql 本身会让图无限转下去，
    真正终止循环的是这里对 retry_count 的检查（每次 revise_sql 都会 +1）。
    """
    execution = state.get("execution_result") or {}
    retries = state.get("retry_count", 0)
    if is_retryable(execution.get("error_code")) and retries < MAX_RETRIES:
        return "revise_sql"
    return "format_answer"


# --------------------------------------------------------------------------
# 组图
# --------------------------------------------------------------------------

def build_graph():
    builder = StateGraph(CopilotState)

    builder.add_node("parse_intent", parse_intent)
    builder.add_node("ask_clarification", ask_clarification)
    builder.add_node("generate_sql", generate_sql)
    builder.add_node("validate_sql", validate_sql)
    builder.add_node("execute_sql", execute_sql)
    builder.add_node("analyze_error", analyze_error)
    builder.add_node("revise_sql", revise_sql)
    builder.add_node("format_answer", format_answer)

    builder.add_edge(START, "parse_intent")

    # 条件边：第三个参数是"标签 → 节点"的映射表。
    # 路由函数返回标签，LangGraph 查表决定去哪；"end" 映射到 END 就是收工。
    builder.add_conditional_edges(
        "parse_intent",
        route_after_parse,
        {"ask_clarification": "ask_clarification", "generate_sql": "generate_sql"},
    )
    builder.add_edge("ask_clarification", END)

    builder.add_edge("generate_sql", "validate_sql")
    builder.add_conditional_edges(
        "validate_sql",
        route_after_validate,
        {"execute_sql": "execute_sql", "format_answer": "format_answer"},
    )
    builder.add_conditional_edges(
        "execute_sql",
        route_after_execute,
        {"format_answer": "format_answer", "analyze_error": "analyze_error"},
    )
    builder.add_conditional_edges(
        "analyze_error",
        route_after_error,
        {"revise_sql": "revise_sql", "format_answer": "format_answer"},
    )
    # 回边：改写完的 SQL 必须重新走完整校验，不能直接执行
    builder.add_edge("revise_sql", "validate_sql")
    builder.add_edge("format_answer", END)

    # name 会出现在 LangSmith/Langfuse 的轨迹里，起个稳定的名字，别以后改
    return builder.compile(name="db-copilot")


graph = build_graph()


# --------------------------------------------------------------------------

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")

    print("=== 图的结构（Mermaid）===")
    print(graph.get_graph().draw_mermaid())

    questions = [
        ("正常路径", DEMO_QUESTION),
        ("追问路径", "最近的情况怎么样？"),
    ]

    for label, question in questions:
        print("\n" + "=" * 72)
        print(f"[{label}] 问：{question}")

        final_state = graph.invoke(
            {
                "request_id": uuid.uuid4().hex,
                "thread_id": "demo-thread",
                "user_question": question,
                "retry_count": 0,
            }
        )

        print("state 里非空的键:", sorted(k for k in final_state if final_state[k] is not None))
        print("intent.task_type:", final_state["intent"]["task_type"],
              " clarification_needed:", final_state["intent"]["clarification_needed"])

        if final_state.get("final_answer"):
            print("final_answer:\n" + final_state["final_answer"])
        if final_state.get("validation_result"):
            validation = final_state["validation_result"]
            print(f"校验: ok={validation['ok']} rule={validation['rule']}")
        if final_state.get("execution_result"):
            execution = final_state["execution_result"]
            print(f"执行: 成功={execution['success']} 行数={execution['row_count']} 耗时={execution['elapsed_ms']}ms")
            for row in execution["rows"][:3]:
                print("  ", row)
