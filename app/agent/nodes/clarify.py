"""节点：追问。

当意图解析判定"信息不够、再猜就是编"时，图会走到这里，把模型列出的
missing_information 变成一句给用户看的话，然后结束——不生成 SQL、不查库。

为什么单独做成一个节点，而不是在路由函数里顺手拼字符串：
- 路由函数（route_after_parse）应当是纯判断，只回答"下一步去哪"，不该改 state；
- 这个节点只改 `final_answer`，职责单一，以后换措辞、加多轮追问都只动它。
"""

from __future__ import annotations

from app.agent.state import CopilotState


def ask_clarification(state: CopilotState) -> dict:
    intent = state.get("intent") or {}
    missing = [item for item in (intent.get("missing_information") or []) if item]

    if missing:
        bullets = "\n".join(f"- {item}" for item in missing)
        answer = f"要回答这个问题，还需要你补充以下信息：\n{bullets}\n\n补充后我再继续查询。"
    else:
        answer = "这个问题还需要补充一些条件（例如时间范围、指标口径）才能查询，能再说详细一点吗？"

    return {"final_answer": answer}
