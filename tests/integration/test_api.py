"""HTTP 接口的集成测试：用 FastAPI TestClient 在进程内打 /query，不需要真的起 uvicorn。

模型同样被换成假实现——这里测的是"HTTP 边界"：状态码、字段映射、
哪些内部字段不泄露、参数校验。
"""

import pytest
from fastapi.testclient import TestClient

from app.agent.nodes import format_answer as format_answer_module
from app.agent.nodes import generate_sql as generate_sql_module
from app.agent.nodes import parse_intent as parse_intent_module
from app.core.config import settings
from app.main import app
from app.models.schemas import AnswerDraft, QueryIntent, SQLCandidate

client = TestClient(app)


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


def _fake_intent(monkeypatch, intent: QueryIntent) -> None:
    class _Fake:
        def invoke(self, messages):
            return intent

    monkeypatch.setattr(parse_intent_module, "_structured_llm", lambda: _Fake())


def _fake_sql(monkeypatch, candidate: SQLCandidate) -> None:
    class _Fake:
        def invoke(self, messages):
            return candidate

    monkeypatch.setattr(generate_sql_module, "_structured_llm", lambda: _Fake())


def _fake_answer(monkeypatch) -> None:
    class _Fake:
        def invoke(self, messages):
            return AnswerDraft(
                calculations=["30 天，每天一行"],
                interpretation="发布成功率有波动。",
                limitations=["示例限制"],
            )

    monkeypatch.setattr(format_answer_module, "_structured_llm", lambda: _Fake())


def test_query_returns_structured_answer(monkeypatch):
    _fake_intent(monkeypatch, QueryIntent(task_type="aggregation"))
    _fake_sql(
        monkeypatch,
        SQLCandidate(
            sql=(
                "SELECT DATE(attempted_at) AS day, COUNT(*) AS attempts "
                "FROM publish_attempts GROUP BY day ORDER BY day"
            )
        ),
    )
    _fake_answer(monkeypatch)

    resp = client.post("/query", json={"question": "每天发布情况", "thread_id": "t-001"})
    body = resp.json()

    assert resp.status_code == 200
    assert body["status"] == "answered"
    assert body["thread_id"] == "t-001"
    assert body["request_id"]
    assert body["row_count"] == 30
    assert len(body["rows"]) == 30
    assert "LIMIT 200" in body["sql"].upper()
    assert "【查询结果】" in body["final_answer"]
    # 内部字段不进入响应
    assert "schema_context" not in body
    assert "sql_candidate" not in body
    assert "validation_result" not in body


def test_clarification_returns_needs_clarification(monkeypatch):
    _fake_intent(
        monkeypatch,
        QueryIntent(
            task_type="unknown",
            clarification_needed=True,
            missing_information=["时间范围不明确"],
        ),
    )

    resp = client.post("/query", json={"question": "最近怎么样"})
    body = resp.json()

    assert resp.status_code == 200
    assert body["status"] == "needs_clarification"
    assert body["thread_id"]  # 没传就自动生成
    assert "时间范围不明确" in body["final_answer"]
    assert body["sql"] is None
    assert body["rows"] == []
    assert body["row_count"] == 0


def test_failed_validation_returns_failed(monkeypatch):
    _fake_intent(monkeypatch, QueryIntent(task_type="aggregation"))
    _fake_sql(monkeypatch, SQLCandidate(sql="DELETE FROM merchants"))

    resp = client.post("/query", json={"question": "把商家都删了"})
    body = resp.json()

    assert resp.status_code == 200
    assert body["status"] == "failed"
    assert body["error"] and "not_select" in body["error"]
    assert body["final_answer"].startswith("【查询失败】")
    assert body["sql"] is None
    assert body["row_count"] == 0


def test_empty_question_is_rejected_by_request_validation():
    resp = client.post("/query", json={"question": ""})

    assert resp.status_code == 422
