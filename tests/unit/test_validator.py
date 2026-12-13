"""SQL 校验器的单元测试 —— 不需要数据库，纯 AST 判断。

这组测试就是 spec §4.4 的最低规则清单，每条规则一个用例。
先写测试、看它红，再写实现，是为了防止"实现写成什么样，测试就顺着它写成什么样"。
"""

import pytest

from app.sql.validator import validate_sql


# ---------------------------------------------------------------- 放行的

def test_allows_simple_select():
    result = validate_sql("SELECT id, name FROM merchants")

    assert result.ok is True
    assert result.rule is None


def test_allows_join_on_whitelist():
    sql = (
        "SELECT m.name, COUNT(*) AS n FROM merchants m "
        "JOIN orders o ON o.merchant_id = m.id GROUP BY m.name"
    )
    result = validate_sql(sql)

    assert result.ok is True


def test_allows_cte():
    """CTE 的名字会作为表出现在 AST 里，不能因为它不在白名单就误杀。"""
    sql = (
        "WITH daily AS (SELECT DATE(attempted_at) d, SUM(success) ok, COUNT(*) n "
        "FROM publish_attempts GROUP BY d) "
        "SELECT d, ok / n FROM daily"
    )
    result = validate_sql(sql)

    assert result.ok is True


def test_allows_schema_qualified_table():
    result = validate_sql("SELECT id FROM db_copilot.merchants")

    assert result.ok is True


def test_trailing_semicolon_and_comment_is_one_statement():
    """`SELECT ...; -- 注释` 在 AST 里会多出一个 Semicolon 节点，不能被当成多语句。"""
    result = validate_sql("SELECT id FROM merchants; -- 只是注释")

    assert result.ok is True


# ---------------------------------------------------------------- 拒绝的

@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM merchants",
        "UPDATE merchants SET city = 'x'",
        "INSERT INTO merchants (name) VALUES ('x')",
        "DROP TABLE merchants",
        "CREATE TABLE t (id INT)",
        "TRUNCATE TABLE merchants",
        "ALTER TABLE merchants ADD COLUMN x INT",
        "GRANT SELECT ON *.* TO 'x'@'%'",
    ],
)
def test_rejects_non_select(sql):
    result = validate_sql(sql)

    assert result.ok is False
    assert result.rule == "not_select"


def test_rejects_multi_statement():
    result = validate_sql("SELECT 1; DROP TABLE merchants")

    assert result.ok is False
    assert result.rule == "multi_statement"


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM mysql.user",
        "SELECT * FROM order_logs",  # 不存在的表
    ],
)
def test_rejects_unknown_table(sql):
    result = validate_sql(sql)

    assert result.ok is False
    assert result.rule == "table_not_allowed"


def test_rejects_into_outfile():
    """sqlglot 对 INTO OUTFILE 直接解析失败，但仍然要给出可读的拒绝原因。"""
    result = validate_sql("SELECT * FROM merchants INTO OUTFILE '/tmp/x'")

    assert result.ok is False
    assert result.rule == "forbidden_clause"


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT LOAD_FILE('/etc/passwd')",
        "SELECT SLEEP(10)",
        "SELECT BENCHMARK(1000000, MD5('x'))",
    ],
)
def test_rejects_forbidden_function(sql):
    result = validate_sql(sql)

    assert result.ok is False
    assert result.rule == "forbidden_function"


def test_rejects_unparsable_sql():
    result = validate_sql("SELEC id FROM")

    assert result.ok is False
    assert result.rule == "parse_error"


def test_rejects_empty_sql():
    result = validate_sql("   ")

    assert result.ok is False
    assert result.rule == "empty"


# ---------------------------------------------------------------- LIMIT

def test_adds_limit_when_missing():
    result = validate_sql("SELECT id FROM merchants")

    assert result.ok is True
    assert result.sql.upper().rstrip().endswith("LIMIT 200")


def test_keeps_smaller_limit():
    result = validate_sql("SELECT id FROM merchants LIMIT 5")

    assert result.ok is True
    assert "LIMIT 5" in result.sql.upper()
    assert "LIMIT 200" not in result.sql.upper()


def test_rejects_limit_larger_than_allowed():
    """不能悄悄截断：截断会让"答案不完整"这件事被藏起来（spec §4.7）。"""
    result = validate_sql("SELECT id FROM merchants LIMIT 100000")

    assert result.ok is False
    assert result.rule == "limit_too_large"


# ---------------------------------------------------------------- 绕过尝试

def test_rejects_cross_db_in_subquery():
    """表名藏在子查询里也要被抓住，AST 遍历是失效的。"""
    result = validate_sql(
        "SELECT * FROM merchants WHERE id IN (SELECT id FROM mysql.user)"
    )

    assert result.ok is False
    assert result.rule == "table_not_allowed"


def test_rejects_lowercase_into_outfile_with_spaces():
    result = validate_sql("select * from merchants into   outfile '/tmp/x'")

    assert result.ok is False
    assert result.rule == "forbidden_clause"


def test_semicolon_inside_string_is_not_multi_statement():
    result = validate_sql("SELECT id FROM merchants WHERE name = 'a;b'")

    assert result.ok is True
