"""图的集成测试：真跑 invoke，确认分支走向和 state 流转。

- 端到端测试里模型被换成假实现（_install_fake_intent / _install_fake_sql）；
- 真实模型调用单独一条，`RUN_LLM_TESTS=1` 才跑。

为什么可以换模型：图里唯一的外部 IO 就是模型。把它固定住，
"分支走不走、state 对不对、校验拦不拦得住"才能稳定地测。
"""

import os

import pytest

from app.agent.graph import (
    DEMO_QUESTION,
    graph,
    route_after_error,
    route_after_execute,
    route_after_parse,
    route_after_validate,
)
from app.agent.nodes import revise_sql as revise_sql_module
from app.agent.nodes import format_answer as format_answer_module
from app.agent.nodes import generate_sql as generate_sql_module
from app.agent.nodes import parse_intent as parse_intent_module
from app.agent.nodes.analyze_error import MAX_RETRIES
from app.core.config import settings
from app.models.schemas import AnswerDraft, QueryIntent, SQLCandidate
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


def _install_fake_intent(monkeypatch, intent: QueryIntent) -> None:
    class _Fake:
        def invoke(self, messages):
            return intent

    monkeypatch.setattr(parse_intent_module, "_structured_llm", lambda: _Fake())


def _install_fake_sql(monkeypatch, candidate: SQLCandidate) -> None:
    class _Fake:
        def invoke(self, messages):
            return candidate

    monkeypatch.setattr(generate_sql_module, "_structured_llm", lambda: _Fake())


def _install_fake_revise(monkeypatch, candidate: SQLCandidate) -> None:
    class _Fake:
        def invoke(self, messages):
            return candidate

    monkeypatch.setattr(revise_sql_module, "_structured_llm", lambda: _Fake())


def _install_fake_answer(monkeypatch, draft: AnswerDraft | None = None) -> None:
    draft = draft or AnswerDraft(
        calculations=["共 30 个日期，每天一行"],
        interpretation="最近 30 天发布成功率有波动。",
        limitations=["仅基于当前快照数据"],
    )

    class _Fake:
        def invoke(self, messages):
            return draft

    monkeypatch.setattr(format_answer_module, "_structured_llm", lambda: _Fake())


def _invoke(question: str) -> dict:
    return graph.invoke(
        {
            "request_id": "test-request",
            "thread_id": "test-thread",
            "user_question": question,
            "retry_count": 0,
        }
    )


# ------------------------------------------------------------ 路由函数（纯判断）

def test_route_after_parse():
    assert route_after_parse({"intent": {"clarification_needed": True}}) == "ask_clarification"
    assert route_after_parse({"intent": {"clarification_needed": False}}) == "generate_sql"
    assert route_after_parse({}) == "generate_sql"


def test_route_after_validate():
    assert route_after_validate({"validation_result": {"ok": True}}) == "execute_sql"
    assert route_after_validate({"validation_result": {"ok": False}}) == "format_answer"
    # 没有校验结果就绝不能执行（fail closed）
    assert route_after_validate({}) == "format_answer"


def test_route_after_execute():
    assert route_after_execute({"execution_result": {"success": True}}) == "format_answer"
    assert route_after_execute({"execution_result": {"success": False}}) == "analyze_error"
    assert route_after_execute({}) == "analyze_error"


def test_route_after_error_only_retries_retryable_and_under_limit():
    retryable = {"execution_result": {"success": False, "error_code": "missing_column"}}
    assert route_after_error({**retryable, "retry_count": 0}) == "revise_sql"
    assert route_after_error({**retryable, "retry_count": MAX_RETRIES - 1}) == "revise_sql"
    # 到上限就必须停：这是环的出口
    assert route_after_error({**retryable, "retry_count": MAX_RETRIES}) == "format_answer"

    timeout = {"execution_result": {"success": False, "error_code": "timeout"}}
    assert route_after_error({**timeout, "retry_count": 0}) == "format_answer"


# ------------------------------------------------------------ 走图

def test_schema_context_comes_from_database_metadata():
    """schema 文本不是手写的，是从 information_schema 读的，5 张表和外键都要在。"""
    text = load_schema_text()

    for table in ("merchants", "products", "publish_attempts", "orders", "order_items"):
        assert f"### {table}" in text
    assert "products.merchant_id → merchants.id" in text
    assert "- city varchar(32) NOT NULL — 所在城市" in text


def test_graph_runs_end_to_end(monkeypatch):
    """正常路径：解析 → 生成 → 校验 → 执行，state 里同时有 intent / 校验 / 真数据。"""
    _install_fake_intent(
        monkeypatch,
        QueryIntent(
            task_type="aggregation",
            entities=["publish_attempts"],
            metrics=["发布成功率"],
            dimensions=["日期"],
            time_range="最近30天",
        ),
    )
    _install_fake_sql(
        monkeypatch,
        SQLCandidate(
            # 不带 CURDATE() 过滤：这张测试只验证"图能跑通"，不该因为种子放了两天就变红
            sql=(
                "SELECT DATE(attempted_at) AS day, COUNT(*) AS attempts "
                "FROM publish_attempts GROUP BY day ORDER BY day"
            ),
            explanation="按天统计发布尝试数",
            tables_used=["publish_attempts"],
        ),
    )
    _install_fake_answer(monkeypatch)

    final_state = _invoke(DEMO_QUESTION)

    assert final_state["intent"]["task_type"] == "aggregation"
    assert final_state["validation_result"]["ok"] is True
    assert final_state["validation_result"]["sql"].upper().rstrip().endswith("LIMIT 200")

    execution = final_state["execution_result"]
    assert execution["success"] is True
    assert execution["row_count"] == 30  # 种子覆盖 30 个不同日期，与今天是哪天无关
    assert "day" in execution["columns"]

    answer = final_state["final_answer"]
    for section in ("【查询结果】", "【计算结果】", "【分析解释】", "【假设与限制】"):
        assert section in answer
    assert "查询成功，返回 30 行" in answer


def test_graph_asks_instead_of_guessing(monkeypatch):
    """追问路径：意图说"要追问"，图直接去 ask_clarification，不生成 SQL、不查库。"""
    _install_fake_intent(
        monkeypatch,
        QueryIntent(
            task_type="unknown",
            clarification_needed=True,
            missing_information=["时间范围不明确", "指标口径未指定"],
        ),
    )

    final_state = _invoke("最近的情况怎么样？")

    assert "时间范围不明确" in final_state["final_answer"]
    assert "指标口径未指定" in final_state["final_answer"]
    assert final_state.get("sql_candidate") is None
    assert final_state.get("validation_result") is None
    assert final_state.get("execution_result") is None


def test_graph_stops_when_validation_fails(monkeypatch):
    """拒绝路径：模型写了危险 SQL，校验不过，图在 validate_sql 后直接结束，不执行。"""
    _install_fake_intent(monkeypatch, QueryIntent(task_type="aggregation"))
    _install_fake_sql(monkeypatch, SQLCandidate(sql="DELETE FROM merchants"))

    final_state = _invoke("把商家都删了吧")

    assert final_state["validation_result"]["ok"] is False
    assert final_state["validation_result"]["rule"] == "not_select"
    assert final_state["error"]
    assert final_state.get("execution_result") is None
    assert final_state["final_answer"].startswith("【查询失败】")
    assert "not_select" in final_state["final_answer"]


def test_graph_retries_and_succeeds(monkeypatch):
    """第一次执行因字段名错误失败，修正一次后成功：retry_count 应为 1，错误被清空。"""
    _install_fake_intent(monkeypatch, QueryIntent(task_type="aggregation"))
    _install_fake_sql(
        monkeypatch,
        SQLCandidate(sql="SELECT no_such_column FROM publish_attempts"),
    )
    _install_fake_revise(
        monkeypatch,
        SQLCandidate(
            sql=(
                "SELECT DATE(attempted_at) AS day, COUNT(*) AS attempts "
                "FROM publish_attempts GROUP BY day ORDER BY day"
            ),
            explanation="修正字段名，按天统计",
            tables_used=["publish_attempts"],
        ),
    )
    _install_fake_answer(monkeypatch)

    final_state = _invoke("最近 30 天每天的商品发布成功率是多少？")

    assert final_state["retry_count"] == 1
    assert final_state["execution_result"]["success"] is True
    assert final_state["execution_result"]["row_count"] == 30
    assert final_state["validation_result"]["ok"] is True
    assert final_state.get("error") is None
    assert "no_such_column" not in final_state["sql_candidate"]["sql"]


def test_graph_stops_after_max_retries(monkeypatch):
    """修正器一直改不对：到上限必须停，不能无限循环。"""
    _install_fake_intent(monkeypatch, QueryIntent(task_type="aggregation"))
    _install_fake_sql(monkeypatch, SQLCandidate(sql="SELECT no_such_column FROM publish_attempts"))
    _install_fake_revise(monkeypatch, SQLCandidate(sql="SELECT still_wrong FROM publish_attempts"))

    final_state = _invoke("最近 30 天每天的商品发布成功率是多少？")

    assert final_state["retry_count"] == MAX_RETRIES
    assert final_state["execution_result"]["success"] is False
    assert final_state["execution_result"]["error_code"] == "missing_column"
    assert "任务结束" in final_state["error"]
    assert "自动修正 2 次" in final_state["error"]
    assert final_state["final_answer"].startswith("【查询失败】")


def test_format_answer_empty_result_does_not_call_model(monkeypatch):
    """空结果：如实说没查到，不调模型，不说"业务上不存在"。"""
    _install_fake_intent(monkeypatch, QueryIntent(task_type="aggregation"))
    _install_fake_sql(
        monkeypatch,
        SQLCandidate(sql="SELECT id FROM merchants WHERE city = '不存在的城市'"),
    )

    class _Boom:
        def invoke(self, messages):
            raise AssertionError("空结果不应该调用模型")

    monkeypatch.setattr(format_answer_module, "_structured_llm", lambda: _Boom())

    final_state = _invoke("不存在的城市有多少商家？")

    assert final_state["execution_result"]["success"] is True
    assert final_state["execution_result"]["row_count"] == 0
    assert "0 行" in final_state["final_answer"]
    assert "不能据此断定业务上不存在" in final_state["final_answer"]


def test_format_answer_notes_row_limit_and_assumptions(monkeypatch):
    """达到行数上限、SQL 口径假设，都要以确定性文案出现在答案里。"""
    from app.agent.nodes.format_answer import format_answer

    _install_fake_answer(monkeypatch)
    state = {
        "user_question": "所有订单",
        "validation_result": {"ok": True},
        "execution_result": {
            "success": True,
            "columns": ["id"],
            "rows": [{"id": 1}, {"id": 2}, {"id": 3}],
            "row_count": settings.sql_row_limit,
            "elapsed_ms": 5,
        },
        "sql_candidate": {"sql": "SELECT id FROM orders", "assumptions": ["示例假设"]},
    }

    answer = format_answer(state)["final_answer"]

    assert "达到上限" in answer
    assert "口径假设：示例假设" in answer
    assert "仅展示前" in answer


# ------------------------------------------------------------ 真实模型（按需）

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
