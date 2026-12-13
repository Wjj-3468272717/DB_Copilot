"""LLM 客户端。

只做一件事：产出一个配置好的 chat model 对象。
所有节点都从这里拿，不各自 new —— 否则模型名、温度、超时会散落在十几个文件里，
换模型时你永远改不全。

故意写成懒加载（get_llm），而不是模块级 `llm = ...`：
- 没有 key 时，import 这个模块不会炸，只有真正要调用时才报错；
- 单元测试可以 import 图，而不需要网络和密钥。
"""

from __future__ import annotations

from functools import lru_cache

from langchain_deepseek import ChatDeepSeek

from app.core.config import settings


@lru_cache(maxsize=1)
def get_llm() -> ChatDeepSeek:
    """返回唯一的 LLM 实例（首次调用时创建，之后复用）。"""
    api_key = settings.deepseek_api_key.get_secret_value()
    if not api_key:
        raise RuntimeError(
            "DEEPSEEK_API_KEY 没有配置。把 key 填进 .env 再重试。"
        )

    return ChatDeepSeek(
        model=settings.deepseek_model,
        api_key=api_key,
        api_base=settings.deepseek_base_url,
        temperature=0,      # 生成 SQL / 做结构化抽取，需要可重复，不要发散
        max_tokens=1024,
        timeout=60,
    )
