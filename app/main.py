"""FastAPI 应用入口。

启动：uv run uvicorn app.main:app --reload --port 8000
然后：POST http://127.0.0.1:8000/query  {"question": "最近 30 天每天的商品发布成功率是多少？"}
"""

from fastapi import FastAPI

from app.api.routes import router

app = FastAPI(title="DB Copilot", version="0.1.0")
app.include_router(router)
