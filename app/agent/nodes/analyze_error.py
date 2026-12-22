"""节点：错误分类。

执行失败后，判断这个错误"值不值得修"：
- syntax_error / missing_column / missing_table → 模型有可能改对，进入重试；
- timeout / permission / internal 等 → 不修，直接结束。

这个节点只负责把分析结论写进 `error`（给人看的文案）；
"要不要继续重试"由边上的 `route_after_error` 决定——它读的是同一个
`is_retryable()` 和 `retry_count`，不依赖文案措辞。
"""

from __future__ import annotations

from app.agent.state import CopilotState

# spec §2.1：单次任务最多自动修正 2 次，达到上限后返回明确失败原因
MAX_RETRIES = 2

# 只修复"可验证的错误"（spec §4.6），超时/权限问题重试也没有意义
RETRYABLE_CODES = frozenset({"syntax_error", "missing_column", "missing_table"})


def is_retryable(error_code: str | None) -> bool:
    return error_code in RETRYABLE_CODES


def analyze_error(state: CopilotState) -> dict:
    execution = state.get("execution_result") or {}
    code = execution.get("error_code") or "unknown"
    message = execution.get("safe_error_message") or "数据库执行失败"
    retries = state.get("retry_count", 0)

    if not is_retryable(code):
        text = f"查询失败（{code}）：{message}。这个错误不适合自动修正，任务结束。"
    elif retries < MAX_RETRIES:
        text = f"查询失败（{code}）：{message}。准备进行第 {retries + 1}/{MAX_RETRIES} 次修正。"
    else:
        text = f"查询失败（{code}）：{message}。已自动修正 {MAX_RETRIES} 次仍未成功，任务结束。"

    return {"error": text}
