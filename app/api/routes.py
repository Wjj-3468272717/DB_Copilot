"""HTTP 路由：把一次请求交给 LangGraph 图，再把 state 映射成对外响应。

这一层的职责只有三件：
1. 生成/接收 request_id 与 thread_id；
2. 调用 `graph.invoke(initial_state)`；
3. 把 state 里"对外有用"的字段挑出来（QueryResponse），其余留在内部。

注意两点：
- endpoint 是同步 `def`：FastAPI 会把它放进线程池执行，不阻塞事件循环
  （图里有同步的数据库 IO 和同步的模型调用）。
- 图里的异常不能让 HTTP 连接裸奔：统一捕获，记日志，返回脱敏后的失败响应。
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter

from app.agent.graph import graph
from app.api.schemas import QueryRequest, QueryResponse

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/query", response_model=QueryResponse)
def query(request: QueryRequest) -> QueryResponse:
    request_id = uuid.uuid4().hex
    thread_id = request.thread_id or uuid.uuid4().hex

    initial_state = {
        "request_id": request_id,
        "thread_id": thread_id,
        "user_question": request.question,
        "retry_count": 0,
    }

    try:
        state = graph.invoke(initial_state)
    except Exception:  # noqa: BLE001 - 任何内部异常都不能把堆栈/连接信息抛给调用方
        logger.exception("graph.invoke failed, request_id=%s", request_id)
        return QueryResponse(
            request_id=request_id,
            thread_id=thread_id,
            status="failed",
            final_answer="处理查询时出现内部错误，请稍后重试。",
            error="internal_error",
        )

    return _to_response(state, request_id, thread_id)


def _to_response(state: dict, request_id: str, thread_id: str) -> QueryResponse:
    intent = state.get("intent") or {}
    validation = state.get("validation_result") or {}
    execution = state.get("execution_result") or {}

    if execution.get("success"):
        status = "answered"
    elif intent.get("clarification_needed"):
        status = "needs_clarification"
    else:
        status = "failed"

    answered = status == "answered"
    return QueryResponse(
        request_id=request_id,
        thread_id=thread_id,
        status=status,
        final_answer=state.get("final_answer"),
        sql=validation.get("sql") if validation.get("ok") else None,
        columns=execution.get("columns") or [] if answered else [],
        rows=execution.get("rows") or [] if answered else [],
        row_count=execution.get("row_count", 0) if answered else 0,
        error=state.get("error"),
    )
