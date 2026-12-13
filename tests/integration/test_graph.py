"""图的集成测试：真跑一次 invoke，确认 state 流转和"校验不过就不执行"。"""

import pytest

from app.agent.graph import DEMO_QUESTION, execute_sql, graph
from app.core.config import settings


@pytest.fixture(scope="session", autouse=True)
def _require_db():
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
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"MySQL 不可用，先运行 scripts/db_init.ps1：{exc}")


def test_graph_runs_end_to_end():
    """四个节点走完，state 里应该同时有 intent / 校验结果 / 真数据。"""
    final_state = graph.invoke(
        {
            "request_id": "test-request",
            "thread_id": "test-thread",
            "user_question": DEMO_QUESTION,
            "retry_count": 0,
        }
    )

    assert final_state["intent"]["task_type"] == "aggregation"
    assert final_state["validation_result"]["ok"] is True
    assert final_state["validation_result"]["sql"].upper().rstrip().endswith("LIMIT 200")

    execution = final_state["execution_result"]
    assert execution["success"] is True
    assert execution["row_count"] == 30  # 最近 30 天，每天一行
    assert "day" in execution["columns"]


def test_execute_node_refuses_when_validation_failed():
    """校验没过的 SQL，执行节点必须连数据库都不碰。

    I8 会把这个 if 抬到图上变成条件边；在那之前，这条测试就是护栏。
    """
    result = execute_sql({"validation_result": {"ok": False, "rule": "multi_statement"}})

    assert result["execution_result"] is None
    assert "拒绝执行" in result["error"]


def test_execute_node_refuses_when_validation_missing():
    """state 里根本没有校验结果时，也必须拒绝（fail closed）。"""
    result = execute_sql({})

    assert result["execution_result"] is None
    assert result["error"]
