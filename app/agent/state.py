"""图的状态定义。

LangGraph 的 State 就是一个"在节点之间传递的字典"。节点函数的返回值不是新 state，
而是**要改的那几个键**，LangGraph 负责合并进旧 state。

为什么用 TypedDict 而不是 Pydantic：
- 节点里写 `state["sql_candidate"]`，直觉、和字典一致；
- Pydantic 类也能当 State，但节点里要写 `state.sql_candidate`，
  而返回值又必须是 dict，两种写法混着最容易写出"改了但没生效"的节点。

Pydantic 留给边界对象（QueryIntent / SQLCandidate / QueryExecutionResult），
它们需要校验；State 不需要校验，只需要"装得下"。
"""

from __future__ import annotations

from typing import Any, TypedDict


class CopilotState(TypedDict, total=False):
    """一次请求从进入到出答案的全部中间态。

    total=False：所有键都可以缺。节点只返回自己改的键，
    没被碰过的键保持原样——这是 LangGraph 默认的合并语义。
    """

    # ---- 输入（调用方给）----
    request_id: str          # 一次请求的标识，用于 Langfuse 关联
    thread_id: str           # 会话标识（I9 讲追问时用）
    user_question: str       # 用户原话

    # ---- 各节点的中间产物 ----
    intent: dict[str, Any] | None              # parse_intent 的输出
    schema_context: str | None                 # I7 起：相关表结构文本
    sql_candidate: dict[str, Any] | None       # generate_sql 的输出
    validation_result: dict[str, Any] | None   # validate_sql 的输出
    execution_result: dict[str, Any] | None    # execute_sql 的输出
    retry_count: int                           # I9 起：已重试次数

    # ---- 收尾 ----
    analysis: str | None
    final_answer: str | None
    error: str | None
