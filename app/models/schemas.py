"""业务对象的 Pydantic 定义 —— 也就是"校验边界"。

和 State 的分工：
- State（TypedDict）负责"装得下"，随意、宽容；
- 这里的模型负责"挡得住"，模型输出必须严格符合结构才能进 State。

一个 `with_structured_output(QueryIntent)` 会把这份 JSON Schema 交给 DeepSeek，
字段名、Literal 取值、description 都会变成给模型的指令——所以 description 不是注释，
是 prompt 的一部分。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

TaskType = Literal[
    "aggregation",  # 聚合统计：多少、多少天、成功率
    "filter",       # 条件筛选：哪些、列出
    "comparison",   # 对比：相比、高于、低于
    "trend",        # 趋势：每天、逐月、变化
    "detail",       # 明细：具体某几条记录
    "diagnosis",    # 归因：为什么、主要原因
    "unknown",      # 判断不了
]


class QueryIntent(BaseModel):
    """一次提问的结构化意图（spec §4.1）。"""

    task_type: TaskType = Field(description="问题属于哪一类分析任务")

    entities: list[str] = Field(
        default_factory=list,
        description="问题涉及的业务对象，用库里的表名或业务名，例如 商家、商品、订单",
    )
    metrics: list[str] = Field(
        default_factory=list,
        description="要计算的指标，例如 发布成功率、订单数、成交金额",
    )
    dimensions: list[str] = Field(
        default_factory=list,
        description="分组或对比的维度，例如 日期、城市、商家",
    )
    time_range: str | None = Field(
        default=None,
        description="时间范围的自然语言描述，例如 最近30天、本周、2026-11；没提到就留空",
    )
    filters: dict[str, str] = Field(
        default_factory=dict,
        description="已知的筛选条件，键是字段或业务名，值是字符串，例如 {'city': '上海'}",
    )
    missing_information: list[str] = Field(
        default_factory=list,
        description="要回答这个问题还缺什么关键信息，例如 时间范围不明确、指标口径未定义",
    )
    clarification_needed: bool = Field(
        default=False,
        description="关键条件缺失、直接生成 SQL 会靠猜时为 true",
    )

    @field_validator("time_range", mode="before")
    @classmethod
    def _blank_time_range_to_none(cls, value):
        """模型偶尔会返回空字符串而不是 null；归一成 None，下游少一个空字段。"""
        if isinstance(value, str) and not value.strip():
            return None
        return value


class SQLCandidate(BaseModel):
    """SQL 生成节点的输出（spec §4.3）。

    `sql` 是候选，不是命令：它必须再经过 validator 才能被执行。
    """

    sql: str = Field(description="一条 MySQL 只读 SELECT；信息不足时留空字符串")
    explanation: str = Field(default="", description="这条 SQL 在算什么，一句中文")
    tables_used: list[str] = Field(
        default_factory=list,
        description="实际用到的表名，只能来自给定的表结构",
    )
    assumptions: list[str] = Field(
        default_factory=list,
        description="为了把问题写清楚而做的口径假设",
    )
    needs_clarification: bool = Field(
        default=False,
        description="信息不足、无法写出可靠 SQL 时为 true",
    )


class AnswerDraft(BaseModel):
    """结论文本草稿（spec §4.7）。

    模型只负责"计算结果 / 分析解释 / 假设与限制"三段；
    "查询结果"那一段由程序直接从 execution_result 渲染，模型碰不到——
    这样"编造查询结果"在结构上就不可能发生。
    """

    calculations: list[str] = Field(
        default_factory=list,
        description="基于查询结果做的确定性计算（求和、平均、占比、排序、极值等），每条一句，只引用结果里真实出现的数字",
    )
    interpretation: str = Field(
        default="",
        description="分析解释：数据说明了什么。区分数据事实与可能原因，不得把相关性说成因果",
    )
    limitations: list[str] = Field(
        default_factory=list,
        description="数据范围、口径、缺失字段等限制",
    )
