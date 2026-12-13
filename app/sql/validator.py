"""SQL 安全校验器 —— 三层防线的第一层。

它只做一件事：把 SQL 解析成 AST，判断"这是不是一条允许执行的只读查询"。
不连库、不执行、不看数据；执行是 executor 的事。

为什么必须是 AST 而不是字符串匹配：
    "SELECT 1; DROP TABLE merchants"      用关键字过滤很容易漏
    "SELECT * FROM information_schema.x"  表名藏在 schema 前缀里
    "select 1 into outfile '/tmp/x'"      大小写、空格、注释都能绕过正则
AST 拿到的是语法结构，绕不过去。
"""

from __future__ import annotations

import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from pydantic import BaseModel

from app.core.config import settings

# 允许访问的表。白名单是"默认拒绝"：新表要显式加进来才能查。
ALLOWED_TABLES = frozenset(
    {"merchants", "products", "publish_attempts", "orders", "order_items"}
)

ALLOWED_SCHEMA = "db_copilot"

# 能读文件、能拖时间、能操作锁的函数，一律不准出现在分析查询里。
FORBIDDEN_FUNCTIONS = frozenset(
    {"load_file", "sleep", "benchmark", "get_lock", "release_lock", "sys_exec", "sys_eval"}
)

# sqlglot 遇到 INTO OUTFILE / DUMPFILE 会直接抛 ParseError。为了给调用方一个
# 可读的拒绝原因（而不是笼统的"解析失败"），这条规则单独用正则做标注。
_FILE_CLAUSE = re.compile(r"\binto\s+(out|dump)file\b", re.IGNORECASE)


class ValidationResult(BaseModel):
    """校验结果。rule 是稳定规则名，会进 Langfuse 和评测统计，不随措辞变。"""

    ok: bool
    rule: str | None = None
    message: str | None = None
    sql: str = ""


def validate_sql(sql: str, *, limit: int | None = None) -> ValidationResult:
    """校验并规范化一条 SQL。

    通过时返回的 sql 是**规范化后的语句**：没写 LIMIT 会补上，写了过大的会被拒。
    调用方应该执行 result.sql，而不是自己传进来的原文。
    """
    max_rows = settings.sql_row_limit if limit is None else limit
    text = (sql or "").strip()

    if not text:
        return _reject("empty", "SQL 为空。")

    if _FILE_CLAUSE.search(text):
        return _reject("forbidden_clause", "不允许使用 INTO OUTFILE / DUMPFILE 写文件。")

    try:
        statements = [
            stmt
            for stmt in sqlglot.parse(text, read="mysql")
            # 结尾的 `;` 或 `; -- 注释` 会被解析成一个空的 Semicolon 节点，不算多语句
            if stmt is not None and not isinstance(stmt, exp.Semicolon)
        ]
    except SqlglotError as exc:
        return _reject("parse_error", f"SQL 无法解析：{_first_line(str(exc))}")

    if not statements:
        return _reject("empty", "SQL 为空。")

    if len(statements) > 1:
        return _reject("multi_statement", f"只允许单条语句，这条里出现了 {len(statements)} 条。")

    stmt = statements[0]

    if not isinstance(stmt, exp.Select):
        return _reject(
            "not_select",
            f"只允许 SELECT 查询，这条是 {type(stmt).__name__.upper()}。",
        )

    # CTE 的名字会作为"表"出现在 AST 里，它不是真实表，不能按白名单拒绝。
    cte_names = {cte.alias.lower() for cte in stmt.find_all(exp.CTE) if cte.alias}

    for table in stmt.find_all(exp.Table):
        name = (table.name or "").lower()
        schema = (table.db or "").lower()

        if not schema and name in cte_names:
            continue
        if schema and schema != ALLOWED_SCHEMA:
            return _reject("table_not_allowed", f"不允许访问库 {schema}。")
        if name not in ALLOWED_TABLES:
            return _reject("table_not_allowed", f"表 {name} 不在允许清单里。")

    for func in stmt.find_all(exp.Func):
        name = (func.name or "").lower()
        if name in FORBIDDEN_FUNCTIONS:
            return _reject("forbidden_function", f"不允许使用函数 {name.upper()}。")

    existing_limit = stmt.args.get("limit")
    if existing_limit is None:
        stmt = stmt.limit(max_rows, copy=False)
    else:
        requested = _literal_int(existing_limit.expression)
        if requested is None or requested > max_rows:
            # 刻意不悄悄截断：截断会把"答案不完整"藏起来（spec §4.7）
            return _reject(
                "limit_too_large",
                f"单次查询最多返回 {max_rows} 行，请把 LIMIT 改成 {max_rows} 或更小。",
            )

    return ValidationResult(ok=True, sql=stmt.sql(dialect="mysql"))


def _reject(rule: str, message: str) -> ValidationResult:
    return ValidationResult(ok=False, rule=rule, message=message)


def _literal_int(node: exp.Expression | None) -> int | None:
    """LIMIT 后面必须是一个字面整数；`LIMIT @n` 这种动态写法不接受。"""
    if isinstance(node, exp.Literal) and node.is_int:
        return int(node.this)
    return None


def _first_line(text: str) -> str:
    return text.strip().splitlines()[0] if text.strip() else "未知错误"
