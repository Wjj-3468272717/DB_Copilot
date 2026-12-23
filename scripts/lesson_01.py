"""第一课：观察一次追问中 State 的变化。"""

from unittest.mock import patch

from app.agent.graph import graph
from app.models.schemas import QueryIntent


def main():
    initial = {"user_question": "最近的情况怎么样？"}
    intent = QueryIntent(
        task_type="unknown",
        clarification_needed=True,
        missing_information=["想看哪个指标？", "想看最近几天？"],
    )

    # 只替换模型调用，保留项目里的意图解析节点、路由和追问节点。
    with patch("app.agent.nodes.parse_intent._structured_llm") as model:
        model.return_value.invoke.return_value = intent
        for state in graph.stream(initial, stream_mode="values"):
            print("当前字段", sorted(state))
            print("用户原话", state["user_question"])
            if "final_answer" in state:
                print(state["final_answer"])


if __name__ == "__main__":
    main()
