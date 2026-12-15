"""图的集成测试：真跑一次 invoke，确认 state 流转和"校验不过就不执行"。

注意：端到端测试里 `parse_intent` 被换成了假实现（见 `_fake_llm` fixture）。
真实模型调用放在 `test_parse_intent_with_real_llm`，默认跳过（要花钱、且结果不确定），
用 `$env:RUN_LLM_TESTS=1` 才跑。

这不是作弊：图里唯一的外部依赖就是模型，把它换掉之后，
"state 怎么流、边怎么走、校验拦不拦得住" 才能稳定地测。
"""

import os

import pytest

from app.agent.graph import DEMO_QUESTION, execute_sql, graph
from app.agent.nodes import generate_sql as generate_sql_module
from app.agent.nodes import parse_intent as parse_intent_module
from app.core.config import settings
from app.models.schemas import QueryIntent, SQLCandidate
from app.rag.schema_loader import load_schema_text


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


@pytest.fixture
def _fake_llm(monkeypatch):
    """把两个"调用模型"的地方都换成固定返回，图本身一行都不用改。"""

    class _FakeIntent:
        def invoke(self, messages):
            return QueryIntent(
                task_type="aggregation",
                entities=["publish_attempts"],
                metrics=["发布成功率"],
                dimensions=["日期"],
                time_range="最近30天",
            )

    class _FakeSQL:
        def invoke(self, messages):
            return SQLCandidate(
                # 故意不带 CURDATE() 过滤：这张测试只验证"图能跑通、能查出数据"，
                # 不应该因为种子数据放了两天就变红。带日期窗口的问题留给真实模型的手动验收。
                sql=(
                    "SELECT DATE(attempted_at) AS day, COUNT(*) AS attempts "
                    "FROM publish_attempts "
                    "GROUP BY day ORDER BY day"
                ),
                explanation="按天统计发布尝试数",
                tables_used=["publish_attempts"],
            )

    monkeypatch.setattr(parse_intent_module, "_structured_llm", lambda: _FakeIntent())
    monkeypatch.setattr(generate_sql_module, "_structured_llm", lambda: _FakeSQL())


def test_schema_context_comes_from_database_metadata():
    """schema 文本不是手写的，是从 information_schema 读的，5 张表和外键都要在。"""
    text = load_schema_text()

    for table in ("merchants", "products", "publish_attempts", "orders", "order_items"):
        assert f"### {table}" in text
    assert "products.merchant_id → merchants.id" in text
    assert "- city varchar(32) NOT NULL — 所在城市" in text  # 字段注释也进来了


def test_graph_runs_end_to_end(_fake_llm):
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
    assert execution["row_count"] == 30  # 种子覆盖 30 个不同日期，与今天是哪天无关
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


@pytest.mark.skipif(
    os.getenv("RUN_LLM_TESTS") != "1",
    reason="真实模型调用，默认跳过；设 RUN_LLM_TESTS=1 才跑",
)
def test_parse_intent_with_real_llm():
    """真的调一次 DeepSeek，确认 key、base_url、结构化输出整条链路通。"""
    result = parse_intent_module.parse_intent(
        {"user_question": "最近 30 天每天的商品发布成功率是多少？"}
    )

    intent = result["intent"]
    assert intent["task_type"] in {"aggregation", "trend"}
    assert "发布成功率" in "".join(intent["metrics"])
    assert intent["clarification_needed"] is False
