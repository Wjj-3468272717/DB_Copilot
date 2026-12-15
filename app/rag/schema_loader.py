"""把数据库的结构读成一段文本，给 SQL 生成器当上下文。

为什么从 information_schema 读，而不是在 prompt 里手写一份：
- 手写的那份一定会和真实表结构漂移（加了个字段没人去改 prompt）；
- 读元数据只需要只读账号，不需要任何新权限；
- 以后做 Schema RAG（V1）时，替换的是这个函数的内部实现，上层节点不用动。

这一轮还没有检索：5 张表全给。表多了才需要"先检索再给"。
"""

from __future__ import annotations

from functools import lru_cache

from app.core.config import settings
from app.sql.executor import execute

_TABLES_SQL = """
SELECT TABLE_NAME AS table_name, TABLE_COMMENT AS table_comment
FROM information_schema.TABLES
WHERE TABLE_SCHEMA = '{schema}'
ORDER BY TABLE_NAME
"""

_COLUMNS_SQL = """
SELECT TABLE_NAME AS table_name,
       COLUMN_NAME AS column_name,
       COLUMN_TYPE AS column_type,
       IS_NULLABLE AS is_nullable,
       COLUMN_KEY AS column_key,
       COLUMN_COMMENT AS column_comment
FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA = '{schema}'
ORDER BY TABLE_NAME, ORDINAL_POSITION
"""

_FK_SQL = """
SELECT TABLE_NAME AS table_name,
       COLUMN_NAME AS column_name,
       REFERENCED_TABLE_NAME AS ref_table,
       REFERENCED_COLUMN_NAME AS ref_column
FROM information_schema.KEY_COLUMN_USAGE
WHERE TABLE_SCHEMA = '{schema}' AND REFERENCED_TABLE_NAME IS NOT NULL
ORDER BY TABLE_NAME, COLUMN_NAME
"""


@lru_cache(maxsize=1)
def load_schema_text() -> str:
    """返回渲染好的 schema 文本。进程内缓存：表结构在一次运行里不会变。"""
    schema = settings.db_name  # 来自 .env 的配置，不是用户输入

    tables = execute(_TABLES_SQL.format(schema=schema))
    columns = execute(_COLUMNS_SQL.format(schema=schema))
    fks = execute(_FK_SQL.format(schema=schema))

    for label, result in (("tables", tables), ("columns", columns), ("fks", fks)):
        if not result.success:
            raise RuntimeError(f"读取数据库元数据失败（{label}）：{result.safe_error_message}")

    lines: list[str] = ["表结构（实时从数据库元数据读取）："]
    for table in tables.rows:
        name = table["table_name"]
        comment = table["table_comment"] or ""
        lines.append(f"\n### {name}" + (f"（{comment}）" if comment else ""))
        for col in columns.rows:
            if col["table_name"] != name:
                continue
            parts = [col["column_type"], "NULL" if col["is_nullable"] == "YES" else "NOT NULL"]
            if col["column_key"] == "PRI":
                parts.append("PK")
            desc = col["column_comment"]
            lines.append(f"- {col['column_name']} " + " ".join(parts) + (f" — {desc}" if desc else ""))

    lines.append("\n可用的 JOIN 关系（外键）：")
    for fk in fks.rows:
        lines.append(f"- {fk['table_name']}.{fk['column_name']} → {fk['ref_table']}.{fk['ref_column']}")

    return "\n".join(lines)
