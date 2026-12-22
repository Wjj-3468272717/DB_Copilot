"""HTTP 层的请求/响应模型。

这是"对外合同"：只暴露调用方真的需要的东西。
内部的 `schema_context`、`sql_candidate`、`validation_result`、`retry_count`
以及完整的 `CopilotState` 不进入响应——它们属于观测/调试数据，不是接口。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Status = Literal["answered", "needs_clarification", "failed"]


class QueryRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000, description="自然语言数据问题")
    thread_id: str | None = Field(
        default=None, max_length=64, description="会话标识；不传则由服务器生成"
    )


class QueryResponse(BaseModel):
    request_id: str
    thread_id: str
    status: Status
    final_answer: str | None = None
    sql: str | None = None
    columns: list[str] = Field(default_factory=list)
    rows: list[dict] = Field(default_factory=list)
    row_count: int = 0
    error: str | None = None
