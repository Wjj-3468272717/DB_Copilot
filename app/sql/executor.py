"""只读 SQL 执行器。

分工要清楚：
- validator 决定"这条 SQL 允不允许跑"；
- executor 只管"跑，而且跑不飞"。

executor 不调用 validator，也不信任调用方——它自己只做三件事：
1. 用只读账号连库；
2. 在超时和行数上限内执行一条 SQL；
3. 把结果或错误翻译成 QueryExecutionResult，错误不泄露连接信息。
"""

from __future__ import annotations

import re
import time

import pymysql
from pymysql.cursors import SSDictCursor
from pydantic import BaseModel, Field

from app.core.config import settings


class QueryExecutionResult(BaseModel):
    """一次执行的完整结果。成功和失败用同一张表，调用方只看 success。"""

    success: bool
    columns: list[str] = Field(default_factory=list)
    rows: list[dict] = Field(default_factory=list)
    row_count: int = 0
    elapsed_ms: int = 0
    error_code: str | None = None
    safe_error_message: str | None = None


# MySQL 错误码 → 我们自己的稳定错误码。
# 稳定码用于"要不要重试、怎么重试"的判断和 Langfuse 统计，不随 MySQL 版本或文案变化。
_ERROR_CODES: dict[int, str] = {
    3024: "timeout",        # max_execution_time 到点
    2013: "timeout",        # 连接被 socket 读超时掐断
    1064: "syntax_error",
    1146: "missing_table",
    1054: "missing_column",
    1053: "timeout",        # server shutdown in progress
    1142: "permission",
    1044: "permission",
    1045: "permission",
}


def execute(
    sql: str,
    *,
    limit: int | None = None,
    timeout_ms: int | None = None,
) -> QueryExecutionResult:
    """执行一条只读 SQL。调用方应先过 validator。

    超时有两道：
    - 服务端 SET SESSION max_execution_time（毫秒，只对 SELECT 生效）——主要防线；
    - 客户端 socket read_timeout = 超时 + 1 秒——兜底，防止服务端不理会。
    """
    limit = settings.sql_row_limit if limit is None else limit
    timeout_ms = settings.sql_timeout_ms if timeout_ms is None else timeout_ms
    started = time.perf_counter()

    conn = None
    try:
        conn = pymysql.connect(
            host=settings.db_host,
            port=settings.db_port,
            user=settings.db_user,
            password=settings.db_password.get_secret_value(),
            database=settings.db_name,
            charset="utf8mb4",
            # SSDictCursor 是流式游标：只把 fetchmany 要的那几行读进来，
            # 不会像默认游标那样先把整张结果集缓存到内存。
            cursorclass=SSDictCursor,
            autocommit=True,                       # 只读查询不需要事务，别留悬挂事务占锁
            connect_timeout=5,
            read_timeout=timeout_ms / 1000 + 1,
            write_timeout=timeout_ms / 1000 + 1,
        )

        with conn.cursor() as cur:
            cur.execute("SET SESSION max_execution_time = %s", (timeout_ms,))
            cur.execute(sql)

            if cur.description is None:  # 防御分支：validator 只放 SELECT 进来，理论上到不了这里
                return QueryExecutionResult(
                    success=False,
                    elapsed_ms=_elapsed_ms(started),
                    error_code="not_a_select",
                    safe_error_message="这条语句没有返回结果集。",
                )

            columns = [col[0] for col in cur.description]
            rows = [dict(row) for row in cur.fetchmany(limit)]

        return QueryExecutionResult(
            success=True,
            columns=columns,
            rows=rows,
            row_count=len(rows),
            elapsed_ms=_elapsed_ms(started),
        )

    except pymysql.MySQLError as exc:
        code, message = _classify(exc, timeout_ms)
        return QueryExecutionResult(
            success=False,
            elapsed_ms=_elapsed_ms(started),
            error_code=code,
            safe_error_message=message,
        )
    except Exception:  # noqa: BLE001 - 兜底，避免把堆栈抛给上层
        return QueryExecutionResult(
            success=False,
            elapsed_ms=_elapsed_ms(started),
            error_code="internal",
            safe_error_message="执行器内部错误，请查看服务端日志。",
        )
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _classify(exc: pymysql.MySQLError, timeout_ms: int) -> tuple[str, str]:
    """把 MySQL 异常翻译成（稳定错误码, 可给用户看的说明）。

    说明要"够用但不漏"：重试时模型需要知道是哪个字段/哪张表错了，
    所以保留 SQL 语义信息；但连接串、账号、内部堆栈一律不出现。
    """
    errno = int(exc.args[0]) if exc.args else 0
    raw = str(exc.args[1]) if len(exc.args) > 1 else str(exc)
    code = _ERROR_CODES.get(errno, "unknown")

    if code == "timeout":
        return code, f"查询超过 {timeout_ms} ms 被中止，请缩小时间范围或减少 JOIN。"

    if code == "syntax_error":
        near = re.search(r"near '(.+?)' at line", raw)
        hint = f"，出问题的地方靠近 {near.group(1)!r}" if near else ""
        return code, f"SQL 语法错误{hint}。请检查关键字拼写、括号和引号。"

    if code == "missing_table":
        return code, "引用了不存在的表，请只用提供的 schema 里的表。"

    if code == "missing_column":
        col = re.search(r"Unknown column '(.+?)'", raw)
        return code, f"字段不存在：{col.group(1)}。" if col else "引用了不存在的字段。"

    if code == "permission":
        return code, "没有访问该对象的权限。"

    return code, f"数据库拒绝了查询（错误码 {errno}）：{raw[:200]}"


if __name__ == "__main__":
    # 手动验收：uv run python -m app.sql.executor
    # Windows 上 Python 往管道写中文时默认用系统代码页（cp936），这里统一成 UTF-8，
    # 免得控制台显示成乱码。只影响这个演示入口，不影响库代码。
    import sys

    sys.stdout.reconfigure(encoding="utf-8")

    print("== 正常查询 ==")
    print(execute("SELECT id, name, city FROM merchants ORDER BY id LIMIT 3").model_dump_json(indent=2))
    print("== 超时查询（应被中止） ==")
    print(
        execute(
            "SELECT COUNT(DISTINCT a.id, b.id, c.id, d.id, e.id) "
            "FROM merchants a, merchants b, merchants c, merchants d, merchants e",
            timeout_ms=300,
        ).model_dump_json(indent=2)
    )
