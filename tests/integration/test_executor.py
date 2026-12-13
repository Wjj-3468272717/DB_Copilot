"""执行器的集成测试。需要 I1 的库已经建好并在 3307 上跑着。

这些测试用真实数据库，不是 mock —— 因为要验证的正是"超时会不会真的掐断查询"
这种只有真库才能证明的事。
"""

import pytest

from app.core.config import settings
from app.sql.executor import execute


@pytest.fixture(scope="session", autouse=True)
def _require_db():
    """库不可用时跳过整组测试，并说清楚怎么把库起来。"""
    import pymysql

    try:
        conn = pymysql.connect(
            host=settings.db_host,
            port=settings.db_port,
            user=settings.db_user,
            password=settings.db_password.get_secret_value(),
            database=settings.db_name,
            connect_timeout=2,
        )
        conn.close()
    except Exception as exc:  # noqa: BLE001 - 这里就是要把任何连接失败变成清晰提示
        pytest.skip(f"MySQL 不可用，先运行 scripts/db_init.ps1：{exc}")


def test_select_returns_rows():
    result = execute("SELECT COUNT(*) AS n FROM merchants")

    assert result.success is True
    assert result.row_count == 1
    assert result.rows[0]["n"] == 20
    assert result.columns == ["n"]
    assert result.error_code is None


def test_empty_result_is_success():
    """0 行是合法结果，不是错误 —— 上层要用它区分"没查到"和"查挂了"。"""
    result = execute("SELECT id, name FROM merchants WHERE city = '不存在的城市'")

    assert result.success is True
    assert result.row_count == 0
    assert result.rows == []
    assert result.error_code is None


def test_row_limit_applied():
    result = execute("SELECT id FROM merchants ORDER BY id", limit=5)

    assert result.success is True
    assert result.row_count == 5
    assert [r["id"] for r in result.rows] == [1, 2, 3, 4, 5]


def test_timeout_error():
    """跑不完的查询必须在超时后被中止，而不是让调用方干等。

    为什么不用 SELECT SLEEP(3)：SLEEP 被打断时返回 1 而不是报错，语句会"成功"结束
    （实测 500ms 就返回 success=True）。它证明不了超时链路。
    真正会抛 3024 的是"要老老实实算很久"的查询——这里用 6 路自连接 + DISTINCT，
    20^6 = 6400 万行，不设超时大约要跑十几秒。
    """
    slow_sql = (
        "SELECT COUNT(DISTINCT a.id, b.id, c.id, d.id, e.id, f.id) "
        "FROM merchants a, merchants b, merchants c, "
        "     merchants d, merchants e, merchants f"
    )

    result = execute(slow_sql, timeout_ms=300)

    assert result.success is False
    assert result.error_code == "timeout"
    assert result.elapsed_ms < 2000, "超时没有生效，查询跑完了整个自连接"


def test_syntax_error_is_safe():
    """错误信息要能指导修正，但不能把数据库内部原文整段甩给用户。"""
    result = execute("SELEC id FROM merchants")

    assert result.success is False
    assert result.error_code == "syntax_error"
    assert result.safe_error_message
    assert "You have an error in your SQL syntax" not in result.safe_error_message
