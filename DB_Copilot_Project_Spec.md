# DB Copilot 项目目标与基础能力框架

> 文档版本：v1.0\
> 项目类型：个人工程实践 / Agent 应用项目\
> 核心技术：Python、LangGraph、DeepSeek API、MySQL、PostgreSQL +
> pgvector、SQLGlot、Langfuse、Docker\
> 文档目的：明确项目边界、阶段目标、基础能力、架构约束、质量标准和可验收交付物，避免项目演变成只有自然语言转
> SQL 的演示 Demo。

------------------------------------------------------------------------

## 1. 项目定位

### 1.1 项目名称

**DB Copilot：基于 LangGraph 的智能 SQL 分析 Agent**

### 1.2 项目目标

构建一个面向关系型数据库的智能分析
Agent。用户通过自然语言提出数据问题，Agent
能够理解意图、检索数据库结构和业务语义、生成
SQL、执行安全校验、在受控环境中查询数据，并将查询结果转化为可解释的分析结论。

项目的核心不是"让大模型写
SQL"，而是构建一条**可观测、可控、可评估、可追踪**的数据库分析工作流。

### 1.3 目标用户与典型场景

目标用户：需要通过数据库完成日常业务分析、数据排查和指标查询的研发、测试及业务人员。

典型问题：

-   最近 30 天每天的商品发布成功率是多少？
-   哪些商家的商品发布失败率明显高于平均水平？
-   按城市统计本周订单数量和成交金额。
-   某个商家在指定时间段内发布失败的主要原因是什么？
-   对比两个时间窗口的核心指标变化，并解释差异。

### 1.4 项目不做什么

第一阶段明确不做：

-   不接入生产数据库，不访问真实公司数据。
-   不允许 Agent 执行 INSERT、UPDATE、DELETE、DDL 等写操作。
-   不追求支持所有 SQL 方言和所有数据库。
-   不把多 Agent 协作作为第一阶段目标。
-   不承诺模型生成结果天然正确；所有查询必须经过校验和执行反馈。
-   不以漂亮的聊天 UI 代替核心工程能力。

------------------------------------------------------------------------

## 2. 项目范围与阶段目标

### 2.1 MVP：跑通安全查询闭环

MVP 必须实现以下端到端流程：

1.  接收自然语言问题。
2.  识别问题类型和必要的查询条件。
3.  获取数据库表结构及字段说明。
4.  选择相关表和字段。
5.  生成只读 SQL。
6.  使用 SQL 解析器进行静态安全校验。
7.  在只读数据库账号下执行 SQL。
8.  对 SQL 错误进行有限次数的修正。
9.  将结果整理为自然语言回答。
10. 将每次执行的关键轨迹写入 Langfuse。

**MVP 验收标准：**

-   至少支持 MySQL。
-   至少准备 5 张有关联关系的模拟业务表。
-   至少准备 30 条人工编写并核验预期结果的问题。
-   所有 SQL 执行前必须经过程序化校验。
-   只允许只读查询；数据库账号本身也必须是只读权限。
-   单次任务最多自动修正 2 次，达到上限后返回明确失败原因。
-   每次请求能够关联到 Langfuse
    Trace，并查看关键步骤、耗时、模型调用和错误。
-   对无法确定的问题，能够请求用户补充条件，而不是编造 SQL 或业务口径。

### 2.2 V1：增强检索、纠错与分析能力

在 MVP 稳定后实现：

-   Schema RAG：按问题检索相关表、字段、关联关系和业务定义。
-   SQL 示例检索：检索相似问题及经过验证的 SQL 示例。
-   SQL 自我修正：结合数据库错误和校验错误进行受限重试。
-   结果分析：支持同比、环比、分组统计、异常值提示等基础分析。
-   查询结果可视化：对适合的数据返回表格或图表配置。
-   会话上下文：支持同一会话中的追问，并明确继承的筛选条件。
-   评测流水线：批量运行固定问题集，比较不同 Prompt、模型和检索配置。

### 2.3 暂缓能力

以下能力不作为 MVP 阻塞项：

-   多数据库统一适配。
-   自然语言生成复杂统计口径或自动推断未知业务定义。
-   自动创建或修改数据库对象。
-   多 Agent 自主协商。
-   面向生产环境的多租户权限系统。
-   自动执行长时间、资源消耗不可控的分析任务。

------------------------------------------------------------------------

## 3. 总体架构

``` text
                         用户 / Client
                              |
                              v
                       FastAPI 接入层
                              |
                    Request / Session ID
                              |
                              v
                    LangGraph Orchestrator
                              |
          +-------------------+-------------------+
          |                   |                   |
          v                   v                   v
     Intent Parser       Schema Retriever     Clarification
          |              (RAG / Metadata)       (必要时)
          +-------------------+-------------------+
                              |
                              v
                        SQL Generator
                              |
                              v
                        SQL Validator
                     (SQLGlot + Policy)
                              |
                    +---------+---------+
                    |                   |
                  Reject              Approved
                    |                   |
                    v                   v
               Safe Error         SQL Executor
                                        |
                                  MySQL Read-only
                                        |
                                        v
                                  Result Analyzer
                                        |
                                        v
                                  Answer Formatter
                                        |
                                        v
                                   Final Answer

       Langfuse：贯穿请求、Graph 节点、模型调用、工具执行和错误
       PostgreSQL/pgvector：Schema、业务术语、SQL 示例向量索引
       Redis（可选）：短期缓存、限流或任务状态
```

### 3.1 设计原则

-   **工作流优先**：先用明确的 LangGraph
    节点和条件边实现可控流程，再考虑自主 Agent 行为。
-   **安全前置**：SQL
    校验必须发生在数据库执行之前，不能依赖模型自觉遵守规则。
-   **证据驱动**：回答中的指标、结论和解释必须能追溯到 SQL 与查询结果。
-   **失败可解释**：区分意图不清、Schema 未命中、SQL
    生成失败、校验拒绝、数据库执行失败和结果为空。
-   **全链路可观测**：一次用户请求应能在 Langfuse 中关联完整执行轨迹。
-   **可重复评测**：固定问题集、数据库快照、模型参数和评测标准，支持回归对比。

------------------------------------------------------------------------

## 4. 基础能力框架

### 4.1 意图理解与任务规划

输入：用户自然语言问题。

输出建议使用 Pydantic 定义结构化对象：

``` python
from pydantic import BaseModel, Field
from typing import Literal

class QueryIntent(BaseModel):
    task_type: Literal[
        "aggregation", "filter", "comparison",
        "trend", "detail", "diagnosis", "unknown"
    ]
    entities: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    dimensions: list[str] = Field(default_factory=list)
    time_range: str | None = None
    filters: dict = Field(default_factory=dict)
    missing_information: list[str] = Field(default_factory=list)
    clarification_needed: bool = False
```

约束：

-   不明确的时间范围、指标口径或业务对象必须标记出来。
-   不允许将模型猜测的业务口径当作数据库事实。
-   对于关键条件缺失的问题，优先追问，不要生成高风险猜测 SQL。

### 4.2 Schema 理解与 RAG

至少维护以下元数据：

-   数据库、Schema、表名。
-   表用途和业务描述。
-   字段名、字段类型、字段含义。
-   主键、外键和可用 JOIN 关系。
-   时间字段及其时区/粒度说明。
-   指标定义和业务术语。
-   已验证 SQL 示例及其适用条件。

检索流程：

1.  从用户问题提取实体、指标、维度和时间条件。
2.  检索相关表和字段描述。
3.  检索可能的 JOIN 关系。
4.  检索相似的已验证 SQL 示例。
5.  对检索结果做去重、排序和上下文裁剪。
6.  将检索证据传递给 SQL Generator。

初期可先使用数据库元数据查询 + 关键词检索；确认基线有效后，再加入
Embedding、pgvector、Hybrid Search 和
Reranker。不要为了使用向量数据库而把所有 Schema 文本无差别向量化。

### 4.3 SQL 生成

SQL Generator 必须接收：

-   用户原始问题。
-   结构化意图。
-   相关 Schema。
-   允许使用的 JOIN 关系。
-   业务指标定义。
-   SQL 方言。
-   安全策略和查询限制。

输出必须结构化，例如：

``` python
class SQLCandidate(BaseModel):
    sql: str
    explanation: str
    tables_used: list[str]
    assumptions: list[str]
    needs_clarification: bool = False
```

要求：

-   明确指定 SQL 方言为 MySQL。
-   禁止虚构表名、字段名和业务指标定义。
-   尽量显式列出字段，避免无必要的 `SELECT *`。
-   默认添加合理的 LIMIT。
-   对时间区间使用明确的起止边界。
-   生成 SQL 时不得直接执行。

### 4.4 SQL 安全校验

使用 SQLGlot 解析 SQL AST，结合自定义策略校验。不能只用字符串匹配。

MVP 最低规则：

-   只允许单条只读 SELECT 查询。
-   拒绝
    INSERT、UPDATE、DELETE、REPLACE、CREATE、ALTER、DROP、TRUNCATE、GRANT、REVOKE
    等语句。
-   拒绝多语句拼接。
-   拒绝未授权的表和 Schema。
-   限制查询返回行数。
-   限制执行超时。
-   对高风险函数、系统表和文件读写能力设置拒绝规则。
-   对复杂 CTE、子查询和 JOIN 做 AST 级别检查。
-   执行层使用独立只读数据库账号。

安全原则：**应用层 SQL AST 校验 + 数据库只读权限 +
执行资源限制，三层同时生效。**

### 4.5 SQL 执行

执行器负责：

-   使用连接池管理连接。
-   设置 statement timeout / 查询超时。
-   设置最大返回行数。
-   统一捕获数据库错误。
-   记录执行耗时、返回行数和错误类型。
-   避免将数据库凭证、敏感字段和完整内部错误暴露给终端用户。

SQL 执行结果应包含：

``` python
class QueryExecutionResult(BaseModel):
    success: bool
    columns: list[str] = []
    rows: list[dict] = []
    row_count: int = 0
    elapsed_ms: int = 0
    error_code: str | None = None
    safe_error_message: str | None = None
```

### 4.6 SQL 自动纠错

建议采用有限状态流程：

``` text
SQL 生成
   |
   v
SQL AST 校验
   | 拒绝
   +------> 返回安全错误，不执行
   |
   | 通过
   v
数据库执行
   | 成功
   +------> 结果分析
   |
   | 失败
   v
提取脱敏错误信息
   |
   v
结合原 SQL 和 Schema 修正
   |
   +------> 最多重试 2 次
```

纠错边界：

-   只允许修复语法、字段、表名、类型和 JOIN 等可验证错误。
-   不允许为了让 SQL 成功而放宽安全规则。
-   每次修正后的 SQL 都必须重新经过完整 AST 校验。
-   超过最大重试次数后停止，并返回失败原因。
-   记录每次尝试的 SQL 版本、校验结果和错误类型。

### 4.7 结果分析与回答

回答至少区分：

1.  **查询结果**：直接来自数据库的数据。
2.  **计算结果**：基于查询结果进行的确定性计算。
3.  **分析解释**：模型对结果的解释。
4.  **假设与限制**：数据范围、口径、缺失字段等限制。

不得：

-   编造查询结果。
-   将相关性描述为因果关系。
-   将空结果解释为业务上不存在。
-   在没有口径依据时自行解释指标。
-   隐藏查询失败或数据不完整的事实。

------------------------------------------------------------------------

## 5. LangGraph 工作流约束

### 5.1 推荐节点

  节点                    职责
  ----------------------- ------------------------
  `parse_intent`          解析用户意图和查询条件
  `check_clarification`   判断是否需要追问
  `retrieve_schema`       检索相关表、字段和关系
  `generate_sql`          生成 SQL 候选
  `validate_sql`          AST 解析和安全策略校验
  `execute_sql`           在只读数据库中执行
  `analyze_error`         分类执行错误并准备纠错
  `revise_sql`            基于错误反馈修正 SQL
  `analyze_result`        分析查询结果
  `format_answer`         输出结构化答案

### 5.2 Graph State

建议最少维护：

-   `request_id`
-   `thread_id`
-   `user_question`
-   `intent`
-   `schema_context`
-   `sql_candidate`
-   `validation_result`
-   `execution_result`
-   `retry_count`
-   `analysis`
-   `final_answer`
-   `error`

State 中不要保存数据库密码、API Key 等秘密信息。

### 5.3 流程控制

-   `clarification_needed = true` 时进入追问或暂停节点。
-   SQL 校验失败时不得进入执行节点。
-   SQL 执行成功时进入结果分析。
-   SQL 执行失败时进入错误分类节点。
-   纠错次数达到上限时结束任务。
-   所有异常路径都必须能生成可读的失败状态。

------------------------------------------------------------------------

## 6. Langfuse 可观测性设计

### 6.1 目标

使用 Langfuse 记录一次 Agent 请求的完整执行轨迹，回答以下问题：

-   用户提出了什么问题？
-   Agent 经过了哪些节点？
-   每个节点耗时多少？
-   调用了哪个模型、使用了什么 Prompt 版本？
-   模型输入输出 Token 和成本是多少？
-   检索返回了哪些 Schema 证据？
-   生成了什么 SQL？
-   SQL 是否通过安全校验？
-   SQL 执行是否成功、耗时多久、返回多少行？
-   是否发生重试，最终是否完成任务？

### 6.2 Trace / Span / Generation 设计

建议将一次用户请求建模为一个 Trace，并将关键工作步骤记录为
Span；模型调用记录为 Generation。具体 API 名称以当前安装的 Langfuse SDK
版本为准。

建议轨迹结构：

``` text
Trace: db_copilot.query
|
+-- Span: parse_intent
|
+-- Span: retrieve_schema
|   +-- Span: schema_search
|   +-- Span: sql_example_search
|
+-- Generation: generate_sql
|
+-- Span: validate_sql
|
+-- Span: execute_sql
|   +-- Span: sql_attempt_1
|   +-- Span: sql_attempt_2 (optional)
|
+-- Generation: analyze_result
|
+-- Span: format_answer
```

### 6.3 每个阶段应记录的字段

  阶段          关键观测字段
  ------------- ----------------------------------------------
  请求入口      request_id、thread_id、问题类型
  意图解析      结构化意图、是否需要追问、耗时
  Schema 检索   检索关键词、命中文档 ID、Top-K、耗时
  SQL 生成      模型名称、Prompt 版本、SQL 候选、Token、耗时
  SQL 校验      是否通过、拒绝规则、SQL AST 摘要
  SQL 执行      SQL 指纹、耗时、行数、错误类型、重试次数
  结果分析      输入行数、分析结论、模型 Token、耗时
  最终回答      任务成功状态、总耗时、总 Token、失败原因

### 6.4 Langfuse 与 LangGraph 集成原则

-   优先使用 Langfuse 官方提供的 LangChain / LangGraph
    集成能力，减少手工埋点。
-   先验证当前 Langfuse SDK 与 LangGraph 版本的兼容性，再固定依赖版本。
-   对自定义业务工具（例如 SQL Validator、SQL Executor、Schema
    Retriever）补充业务 Span。
-   使用统一的 `request_id`、`thread_id` 关联 API 请求、Graph 状态和
    Langfuse Trace。
-   对每个节点定义稳定的名称，避免随意修改导致评测数据无法横向比较。
-   对 Prompt 使用版本管理，模型、温度、最大 Token 等配置也应记录。
-   开发环境和测试环境使用不同的 Langfuse Project 或环境标签。

官方文档入口：

-   Langfuse 文档：https://langfuse.com/docs
-   Langfuse Python SDK：https://langfuse.com/docs/sdk/python
-   Langfuse Tracing：https://langfuse.com/docs/observability/overview
-   Langfuse LangChain
    集成：https://langfuse.com/docs/integrations/langchain

### 6.5 Langfuse 数据脱敏

严禁直接记录：

-   数据库密码、API Key、连接串。
-   用户身份凭证和访问令牌。
-   未脱敏的个人敏感信息。
-   不必要的完整业务明细数据。

建议：

-   SQL 记录时对字面量参数进行脱敏或参数化处理。
-   默认只记录 SQL 指纹、表名、执行状态和耗时；调试环境才按需保存脱敏
    SQL。
-   查询结果默认只记录列名、行数、数据类型和抽样后的脱敏样例。
-   为 Trace 设置环境、项目版本和模型标签。
-   明确 Trace 的保留周期和访问权限。

------------------------------------------------------------------------

## 7. 质量评测与验收标准

不能仅以"能返回答案"判断 Agent 是否完成。

### 7.1 测试数据集

建立不少于 30 条人工核验问题，V1 扩展到 50～100 条。覆盖：

-   简单筛选。
-   聚合统计。
-   多表 JOIN。
-   时间范围查询。
-   排序与 Top-N。
-   空结果。
-   模糊指标和缺失条件。
-   不存在的表或字段。
-   SQL 注入或越权尝试。
-   数据库执行错误。
-   多轮追问。

每条测试用例至少包含：

-   用户问题。
-   预期意图。
-   预期涉及表。
-   参考 SQL 或可接受 SQL 规则。
-   预期结果或结果校验逻辑。
-   安全等级。
-   评测标签。

### 7.2 核心指标

  ---------------------------------------------------------------------------
  指标               定义                                    MVP 目标
  ------------------ -------------------------------- -----------------------
  SQL 执行成功率     成功执行的有效任务数 /                    ≥ 85%
                     可执行任务数                     

  查询结果正确率     结果通过人工或程序校验的任务数 /          ≥ 80%
                     可评测任务数                     

  Schema 命中率      正确召回所需表和字段的任务数 /            ≥ 85%
                     总任务数                         

  安全拦截率         被正确拒绝的危险 SQL / 危险 SQL           100%
                     总数                             

  任务完成率         成功完成且答案符合要求的任务数 /          ≥ 75%
                     总任务数                         

  轨迹完整率         能关联完整关键节点轨迹的请求数 /          100%
                     总请求数                         
  ---------------------------------------------------------------------------

说明：这些是个人项目的初始验收目标，不是行业标准。评测时必须固定数据集、数据库快照和模型配置，避免只报告单次最好结果。

### 7.3 回归机制

每次修改以下内容都应运行回归测试：

-   System Prompt。
-   SQL Prompt。
-   模型或模型参数。
-   Schema Chunking 策略。
-   Embedding / Reranker。
-   SQL 安全规则。
-   LangGraph 节点和条件边。

将失败案例加入数据集，避免修复一个问题却破坏原有能力。

------------------------------------------------------------------------

## 8. 安全与可靠性红线

以下规则不可通过模型提示词覆盖：

1.  只连接本地或专门创建的测试数据库。
2.  数据库账号必须是只读账号。
3.  SQL 执行前必须通过 AST 校验。
4.  只允许白名单表和字段。
5.  必须有查询超时和最大返回行数。
6.  禁止多语句执行。
7.  自动纠错不得绕过安全校验。
8.  不允许把数据库凭证写入代码、日志或 Langfuse。
9.  不使用真实公司内部数据、代码、PRD 或日志；使用自行构造的模拟数据。
10. 无法确认业务口径时必须明确说明或追问。

------------------------------------------------------------------------

## 9. 推荐项目目录

``` text
db-copilot/
├── app/
│   ├── api/
│   │   └── routes.py
│   ├── agent/
│   │   ├── graph.py
│   │   ├── state.py
│   │   ├── nodes/
│   │   └── prompts/
│   ├── rag/
│   │   ├── schema_loader.py
│   │   ├── retriever.py
│   │   └── embeddings.py
│   ├── sql/
│   │   ├── generator.py
│   │   ├── validator.py
│   │   ├── executor.py
│   │   └── dialect.py
│   ├── observability/
│   │   └── langfuse.py
│   ├── models/
│   │   └── schemas.py
│   └── core/
│       ├── config.py
│       └── security.py
├── data/
│   ├── schema/
│   ├── seed/
│   └── eval/
├── tests/
│   ├── unit/
│   ├── integration/
│   └── eval/
├── scripts/
├── docker/
├── .env.example
├── docker-compose.yml
├── pyproject.toml
└── README.md
```

------------------------------------------------------------------------

## 10. 里程碑与交付物

  阶段              主要任务                     必须交付
  ----------------- ---------------------------- ------------------------------
  P0 项目初始化     环境、数据库、模拟数据       可运行项目骨架、ER 图
  P1 SQL 基础闭环   意图、生成、校验、执行       可运行的只读 SQL Agent
  P2 LangGraph      节点、状态、重试、异常路径   Graph 流程图、状态定义
  P3 Langfuse       Trace、Span、Generation      可查看完整请求轨迹
  P4 Schema RAG     元数据、Embedding、检索      Schema 检索评测报告
  P5 结果分析       结果解释、图表数据           结构化分析结果
  P6 工程化         测试、Docker、文档           一键启动、测试报告、演示视频

建议按阶段验收，不要在 SQL 安全闭环尚未完成时投入大量时间做前端和复杂多
Agent。

------------------------------------------------------------------------

## 11. Definition of Done（完成定义）

一个功能只有满足以下条件才算完成：

-   有明确输入和输出 Schema。
-   有正常路径和异常路径。
-   有单元测试或集成测试。
-   有必要的日志和 Langfuse 轨迹。
-   不泄露凭证或敏感数据。
-   有可复现的运行步骤。
-   有至少一个成功案例和一个失败案例。
-   更新 README 或设计文档。

项目 MVP 完成时，必须能够现场演示：

1.  用户提出一个多表聚合问题。
2.  Agent 检索正确的 Schema。
3.  Agent 生成 SQL。
4.  SQL 通过 AST 安全校验。
5.  只读数据库执行成功。
6.  Agent 给出带数据依据的解释。
7.  在 Langfuse 中查看该请求的完整 Trace。
8.  用户提出危险查询时，Agent 在执行前拒绝。
9.  人为制造 SQL 错误时，Agent 能在重试上限内修正，或给出明确失败说明。

------------------------------------------------------------------------

## 12. 开发约定

-   先实现可测试的确定性模块，再接入 LLM。
-   所有模型输出使用结构化 Schema 校验。
-   Prompt 与业务代码分离，并记录版本。
-   配置通过环境变量注入，`.env` 不提交到 Git。
-   依赖使用锁定文件管理版本。
-   SQL Validator 和 SQL Executor 必须相互独立，执行器不能绕过
    Validator。
-   Langfuse 观测失败不应导致 SQL
    安全策略失效；生产执行路径不得因观测故障而跳过安全校验。
-   每次迭代先增加失败测试，再修复问题。
-   不以模型"看起来回答正确"代替 SQL 结果验证。

------------------------------------------------------------------------

## 13. 项目成功标准

DB Copilot 的最终价值应体现在四个方面：

1.  **准确性**：能正确理解问题、检索 Schema、生成并验证 SQL。
2.  **安全性**：危险 SQL
    在执行前被程序化拦截，数据库权限提供第二道防线。
3.  **可观测性**：Langfuse 能还原一次任务从输入到最终回答的关键轨迹。
4.  **工程化**：有稳定接口、测试集、评测报告、Docker 部署和可复现演示。

最终交付不是一个"能聊天的 SQL
页面"，而是一套具备安全边界、可观测链路和评测机制的 SQL Agent 工程系统。

## 14. Langfuse 集成版本基线（核对日期：2026-12-13）

Langfuse SDK
迭代较快，开始实施时必须以官方兼容性文档为准。当前官方资料显示：

-   Python SDK 当前主版本为 **v5**，要求 Python 3.11 或更高版本。
-   Python SDK v5 对自托管 Langfuse Server 的最低要求为
    **v4.59.0**；Langfuse Cloud 使用云端当前版本。
-   新代码使用 OpenTelemetry 架构的新版 SDK，不要照搬旧教程中的
    `trace()`、`span()`、`generation()` 等 v2 风格 API。
-   LangGraph 集成可使用 `langfuse.langchain.CallbackHandler` 自动记录
    LangChain / LangGraph 执行轨迹，并用 `propagate_attributes()`
    统一附加 Trace 名称、Session、标签和元数据。

官方参考： - Python SDK
与版本说明：https://github.com/langfuse/langfuse-python - SDK
总览：https://langfuse.com/docs/observability/sdk/overview - LangGraph
集成：https://langfuse.com/integrations/frameworks/langgraph -
版本兼容性：https://langfuse.com/docs/compatibility

### 14.1 建议的 LangGraph 接入形态

``` python
from langfuse import propagate_attributes
from langfuse.langchain import CallbackHandler

langfuse_handler = CallbackHandler()

with propagate_attributes(
    trace_name="db_copilot.query",
    session_id=thread_id,
    tags=["db-copilot", "development"],
    metadata={
        "app_version": app_version,
        "environment": environment,
    },
):
    result = graph.invoke(
        initial_state,
        config={
            "callbacks": [langfuse_handler],
            "run_name": "db-copilot-query",
        },
    )
```

以上代码展示接入结构；具体参数和导入路径应以项目锁定的 SDK
版本文档及集成示例为准。`thread_id`
应使用应用生成的会话标识，不要把用户输入或敏感信息直接用作标识。

### 14.2 依赖与运行环境约束

-   Python 运行环境至少使用 3.11，以匹配当前 Langfuse Python SDK v5。
-   将 `langfuse`、`langgraph`、`langchain-core` 等依赖锁定版本，并在 CI
    中执行集成测试。
-   若选择自托管 Langfuse，先确认 Server 版本满足 SDK 兼容矩阵。
-   将 `LANGFUSE_PUBLIC_KEY`、`LANGFUSE_SECRET_KEY`、`LANGFUSE_BASE_URL`
    放入环境变量或密钥管理系统。
-   `.env.example` 只保留变量名和占位符，真实密钥不得提交 Git。
-   观测数据发送失败时应记录本地告警，但不能改变 SQL
    安全校验和只读执行策略。
