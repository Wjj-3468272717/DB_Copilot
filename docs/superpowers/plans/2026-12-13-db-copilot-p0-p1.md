# DB Copilot P0–P1 阶段实现计划（I0–I5）

> **给执行者**：本计划按 Task 顺序执行；每个 Task 结束提交一次。第 6 步之后的任务（I6–I13）等走到时再展开。
> **Goal:** 让仓库从"只有文档"变成"能跑通一张真实的 LangGraph 图"——库能查、Python 能只读读库、危险 SQL 被拦、图能跑出真实查询结果。
> **Architecture:** 自底向上。先建可独立测试的确定性层（数据库、执行器、校验器），再把它们包进 LangGraph 节点。图在第 5 步才出现，且其中两个节点仍是写死的常量，用来隔离"LangGraph 概念"和"LLM 行为"两件事。
> **Tech Stack:** Python 3.13 / uv / MySQL 8.4（项目私有数据目录）/ pymysql[rsa] / sqlglot / LangGraph 1.x / pytest
> **Spec:** `DB_Copilot_Project_Spec.md`（上游）、`docs/superpowers/specs/2026-12-13-db-copilot-buildout-design.md`（落地设计）

## Global Constraints

- Python ≥ 3.11（本机 3.13.13）；依赖版本由 `uv.lock` 锁定。
- 应用连接数据库只用 `db_copilot_ro`（仅 `SELECT`）；`root` 只用于 DDL 与种子。
- SQL 执行前必须通过 AST 校验（spec §8 红线 3）；校验器与执行器是两个独立模块，执行器不调用校验器，由调用方（节点）按顺序组合。
- 禁止多语句；单次查询必须有超时（默认 5000ms）与返回行数上限（默认 200）。
- SQL 方言固定 MySQL。
- 密钥只从环境变量读取，不写进代码、日志、state。
- 所有面向用户的失败都必须有稳定 `error_code` + 脱敏 `safe_error_message`。

## Review Focus

按"最容易被忽略、一忽略就骗人"排序。每条都要在该 Task 的测试里钉住：

1. **多语句/注入**：`SELECT 1; DROP TABLE merchants` —— 必须在解析层拒绝，不能靠执行器只执行第一条。（Task 5）
2. **非白名单表**：`information_schema.tables`、`mysql.user` 造出的"合法 SELECT" —— 必须在 AST 里查表名白名单。（Task 5）
3. **查询超时**：`SELECT SLEEP(3)` 这类慢查询 —— 500ms 超时必须中止并返回 `error_code="timeout"`，而不是挂住进程。（Task 3）
4. **只读账号真只读**：用 `db_copilot_ro` 执行 `INSERT` —— 必须被数据库拒绝（这是第三层防线，不能只靠代码）。（Task 2）
5. **零行结果**：合法查询返回 0 行 —— 执行器必须返回 `success=True, row_count=0`，由上层决定措辞，不能把它当错误也不能当成"业务上不存在"。（Task 3；成答措辞在 I10）

---

## Task 1（I0）: 项目脚手架

**Files:**
- Create: `pyproject.toml`
- Create: `.env.example`
- Modify: `.gitignore`（追加项目私有块）

**Interfaces:**
- Produces: 可 `uv sync` 的环境；`app/` 包根目录；`.env.example` 的全部变量名（后续 Task 只读这些名字）。

- [ ] **Step 1: 写 `pyproject.toml`**：`requires-python = ">=3.11"`，运行时依赖 `langgraph>=1.0,<2`、`langchain-core>=1.0,<2`；dev 组 `pytest>=8.4`。
- [ ] **Step 2: 写 `.env.example`**：只放变量名与占位符，覆盖 DB / LLM / 执行限制 / Langfuse 四组。
- [ ] **Step 3: `.gitignore` 追加** `.data/`（MySQL 私有数据目录）。
- [ ] **Step 4: 安装并验证**

Run: `uv sync` 然后 `uv run python -c "import sys, langgraph; print(sys.version); print(langgraph.__version__)"`
Expected: 打印 3.13.x 与 langgraph 1.x 版本号，无报错。

- [ ] **Step 5: Commit** `chore: project scaffold`

---

## Task 2（I1）: 建库 + 只读账号 + merchants 表

> 实际落点与原计划不同：3307 上已有另一个项目的容器 `mp-mysql`（mysql:8.0.46），经用户确认直接在其中建独立库，不再自建 mysqld。

**Files:**
- Create: `scripts/db_init.ps1`（读 `.env` → 跑 `sql/*.sql` → 创建/校正只读账号 → 只读自检）
- Create: `scripts/sql/001_init.sql`（`merchants` DDL + 20 行种子，可重复执行）

**Interfaces:**
- Produces: `127.0.0.1:3307` 上的库 `db_copilot`；账号 `db_copilot_ro`@`%` 对该库只有 `SELECT`；表 `merchants(id INT UNSIGNED PK AUTO_INCREMENT, name VARCHAR(64), city VARCHAR(32), onboarded_at DATETIME)` 共 20 行（6 城市，2023-03 ~ 2025-02）。

- [ ] **Step 1: 写 `001_init.sql`**：`CREATE DATABASE IF NOT EXISTS` + `CREATE TABLE IF NOT EXISTS` + 显式 id 的 20 行种子（`ON DUPLICATE KEY UPDATE`，重跑不炸）。
- [ ] **Step 2: 写 `db_init.ps1`**：凭证只从 `.env` 读，密码走 `MYSQL_PWD` 环境变量不进命令行；管道编码固定 UTF-8（5.1 默认 GBK 会毁掉中文）。
- [ ] **Step 3: 建只读账号**：`CREATE USER IF NOT EXISTS 'db_copilot_ro'@'%'` → 同步密码 → `REVOKE ALL` → `GRANT SELECT ON db_copilot.*`。
- [ ] **Step 4: 验证读**

Run: `mysql -h 127.0.0.1 -P 3307 -u db_copilot_ro -p db_copilot -e "select count(*) from merchants"`
Expected: `20`

- [ ] **Step 5: 验证写被拒**（Review Focus 4）

Run: 同一账号执行 `insert into merchants(name,city,onboarded_at) values('x','y',now())`
Expected: `ERROR 1142 (42000): INSERT command denied`

- [ ] **Step 6: Commit** `feat(db): mysql dev instance, read-only account, merchants table`

---

## Task 3（I2）: 配置 + 只读执行器

**Files:**
- Create: `app/core/config.py`、`app/sql/executor.py`
- Test: `tests/integration/test_executor.py`

**Interfaces:**
- Produces: `settings`（`pydantic-settings`，字段 `db_host/db_port/db_name/db_user/db_password/sql_row_limit/sql_timeout_ms`）；`execute(sql: str) -> QueryExecutionResult`，其中 `QueryExecutionResult(success: bool, columns: list[str], rows: list[dict], row_count: int, elapsed_ms: int, error_code: str | None, safe_error_message: str | None)`。

- [ ] **Step 1: 写失败测试**（`tests/integration/test_executor.py`）

```python
def test_select_returns_rows(): 断言 count(*) 查询 row_count == 20 且 success 为 True
def test_empty_result_is_success(): 断言查不存在城市的查询 success 为 True、row_count == 0
def test_row_limit_applied(): 断言 sql_row_limit=5 时返回 5 行且 row_count == 5
def test_timeout_error(): 6 路自连接 + DISTINCT（20^6 行）在 timeout=300 下 error_code == "timeout"、success 为 False、elapsed < 2000ms
# 实测记录：SELECT SLEEP(3) 不能用——max_execution_time 打断 SLEEP 时它返回 1 而不是报错，
# 语句"成功"结束（500ms 就返回 success=True）。BENCHMARK() 同理返回 0。必须用真的算很久的查询。
def test_syntax_error_is_safe(): 断言非法 SQL 的 success 为 False、error_code 非空、error_message 不含 "You have an error in your SQL syntax" 原文
```

- [ ] **Step 2: 跑测试确认全红**（模块不存在）
- [ ] **Step 3: 实现 `config.py` 与 `executor.py`**：pymysql 连接（`connect_timeout`、`read_timeout` 由 `sql_timeout_ms` 换算）；异常映射到 `error_code`（`timeout` / `syntax_error` / `permission` / `unknown`）；错误信息脱敏后写入 `safe_error_message`。
- [ ] **Step 4: 跑测试确认全绿**
- [ ] **Step 5: Commit** `feat(sql): config and read-only executor`

---

## Task 4（I3）: 补齐 4 张表 + 种子

**Files:**
- Create: `scripts/sql/002_seed.sql`（生成物，入库）
- Create: `scripts/gen_seed.py`（生成器，固定种子 20261213，重跑输出逐字节一致）

**Interfaces:**
- Produces: `products`(25) / `publish_attempts`(183) / `orders`(72) / `order_items`(82) 四张表及其种子数据；发布成功率与订单额口径可被 SQL 复现。

**实际口径（写给后续任务）**：
- 日期一律用 `@day0 = CURDATE()` 的偏移表达，所以任何时候跑都有"最近 30 天"数据；行数与分布不随日期变，评测数值仍然固定。
- `orders.amount` 恒等于该订单 `SUM(quantity*unit_price)`（已用 HAVING 校验，0 行不一致）。
- 发布失败率：商家 5 ≈ 73%、12 ≈ 56%、整体 ≈ 17%；商家 5 的主因是"资质缺失"（6/10），可用于诊断类问题。
- `西安` 只在 30 天以外出现，用于构造"最近 30 天该城市无订单"的空结果。

- [ ] **Step 1: 写 DDL + 种子**：每张表 30–200 行，保证"按天看成功率"和"按城市看订单额"两个场景有非平凡分布（含空结果城市、含失败原因分布）。
- [ ] **Step 2: 验证三条业务 SQL 出真数**：①按天发布成功率 ②按城市订单数与成交额 ③某商家失败原因 Top3。
- [ ] **Step 3: Commit** `feat(db): products, publish attempts and orders schema`

---

## Task 5（I4）: SQL AST 校验器（测试先行）

**Files:**
- Create: `app/sql/validator.py`
- Test: `tests/unit/test_validator.py`

**Interfaces:**
- Produces: `validate_sql(sql: str) -> ValidationResult(ok: bool, rule: str | None, message: str | None, sql: str)`；`sql` 为可能被补齐 `LIMIT` 后的语句，`rule` 为稳定规则名（用于 Langfuse 与评测统计）。

- [ ] **Step 1: 写失败测试**

```python
test_allows_simple_select: "SELECT id, name FROM merchants" → ok True
test_allows_join_on_whitelist: merchants JOIN products → ok True
test_rejects_multi_statement: "SELECT 1; DROP TABLE merchants" → ok False, rule "multi_statement"
test_rejects_dml: "DELETE FROM merchants" → ok False, rule "not_select"
test_rejects_ddl: "CREATE TABLE t(id int)" → ok False, rule "not_select"
test_rejects_unknown_table: "SELECT * FROM information_schema.tables" → ok False, rule "table_not_allowed"
test_rejects_outfile: "SELECT * FROM merchants INTO OUTFILE '/tmp/x'" → ok False, rule "forbidden_clause"
test_adds_limit_when_missing: "SELECT id FROM merchants" → ok True 且 sql 以 " LIMIT 200" 结尾
test_keeps_existing_limit: "... LIMIT 5" → sql 不被改写
test_unparsable_sql_rejected: "SELEC id FROM" → ok False, rule "parse_error"
```

- [ ] **Step 2: 跑测试确认全红**
- [ ] **Step 3: 实现**：`sqlglot.parse(sql, read="mysql")`；语句数 >1 拒绝；根节点必须 `exp.Select`（含 CTE 时首层仍需 SELECT）；遍历 `exp.Table` 校验白名单；拒绝 `INTO OUTFILE`/`LOAD_FILE`/`SLEEP`；无 `Limit` 时补 `LIMIT {settings.sql_row_limit}`。
- [ ] **Step 4: 跑测试确认全绿**
- [ ] **Step 5: Commit** `feat(sql): AST-based read-only validator`

**实现笔记（sqlglot 30.40.0 实测）**：
- `SELECT ...; -- 注释` 会解析出第二个 `exp.Semicolon` 节点，必须过滤掉，否则每句带分号的查询都被判成 `multi_statement`。
- `INTO OUTFILE / DUMPFILE` 在所有写法下都 **ParseError**，不会产出 `exp.Into` 节点。所以先在原文上正则标注 `forbidden_clause`（只为给出可读原因），真正的拒绝仍然靠"解析失败即拒绝"。
- CTE 的名字会作为 `exp.Table` 出现（`WITH x AS ... SELECT * FROM x` 里 `x` 是表），必须先收集 `exp.CTE.alias` 再跳过，否则合法 CTE 会被误杀。
- 表达式里的表名要同时看 `table.name` 和 `table.db`：`information_schema.tables` 的 `name` 只是 `tables`。
- LIMIT 超限选择 **拒绝**（`limit_too_large`）而不是静默截断：截断等于隐藏"结果不完整"。

---

## Task 6（I5）: 第一张 LangGraph 图

**Files:**
- Create: `app/agent/state.py`、`app/agent/graph.py`

**Interfaces:**
- Consumes: `validate_sql`（Task 5）、`execute`（Task 3）。
- Produces: `CopilotState(TypedDict)`，键固定为 `request_id, thread_id, user_question, intent, sql_candidate, validation_result, execution_result, retry_count, analysis, final_answer, error`；`build_graph()` 返回 `compile(name="db-copilot")` 后的图，`invoke` 输入只需 `{"user_question": ..., "request_id": ..., "thread_id": ...}`。

- [ ] **Step 1: 写 `state.py`**：TypedDict + 注释说明"节点只返回改动的键"。
- [ ] **Step 2: 写 `graph.py`**：4 个节点函数内联；`parse_intent` 返回写死的 `{"task_type": "aggregation", ...}`，`generate_sql` 返回写死的多表聚合 SQL；`add_edge(START, "parse_intent")` 起、直线到 END。
- [ ] **Step 3: 跑**

Run: `uv run python -m app.agent.graph`
Expected: 打印最终 state；`execution_result.row_count > 0`；`sql` 是真实执行的语句。

- [ ] **Step 4: 验证"校验器确实挡在第一环"**：临时把写死 SQL 改成分号拼接，确认 `validation_result.ok is False` 且没有产生 `execution_result`，改回。
- [ ] **Step 5: Commit** `feat(agent): first langgraph skeleton with deterministic nodes`

**实现笔记**：
- `validate_sql` 节点返回的 `validation_result.sql` 是**校验器重写过**的语句（补了 LIMIT、做了规范化），执行节点只认这一条；`sql_candidate.sql` 保留"模型原本想跑的"，两者刻意分开。
- 重写会改变写法但不改变语义：`CURDATE() - INTERVAL 30 DAY` 会渲染成 `CURRENT_DATE - INTERVAL '30' DAY`。已实测 MySQL 8.0.46 接受，且结果一致（`2026-11-13`）。`IFNULL→COALESCE`、`LIMIT 5,10 → LIMIT 10 OFFSET 5` 同理，都是语义等价改写。
- "校验失败不得执行"这一轮靠执行节点里的 `if` 兜住（测试 `test_execute_node_refuses_when_validation_failed` 钉死），I8 再抬成条件边——届时这个 if 会被删掉。

---

## 后续轮次实现笔记（I6–I7）

### I6 意图解析接真模型
- 节点签名不变，只换函数体；graph.py 仅改一行 import。Prompt 外置到 pp/agent/prompts/intent_parser.txt。
- QueryIntent 的字段 description 会被写进 JSON Schema 发给模型，属于 prompt 的一部分。
- 测试里用 monkeypatch 替换 _structured_llm，端到端测试不调真实模型；真实调用单独一条，用 RUN_LLM_TESTS=1 开启。
- 模型偶尔把 	ime_range 填成空字符串 ''，I7 已用 field_validator 归一成 None。

### I7 SQL 生成接真模型
- schema 文本由 pp/rag/schema_loader.py 从 information_schema（TABLES / COLUMNS / KEY_COLUMN_USAGE）实时读取渲染，不手写，避免与库漂移。
- 意图里 clarification_needed=true 时 generate_sql 不调模型，直接返回 
eeds_clarification=true 的空候选；I8 用条件边正式短路。
- **种子数据是快照**：日期在灌库那天固定，过了两天 "最近 30 天" 窗口会滑走（集成测试从 30 行变 28 行）。所以测试不绑定 CURDATE() 窗口；演示前若要新鲜的"最近30天"，重跑 scripts/db_init.ps1 -SqlFile scripts/sql/002_seed.sql。
- 模型对"最近 30 天"的写法不唯一（INTERVAL 29 DAY + 上界 vs INTERVAL 30 DAY），都合法，它会把口径写进 ssumptions。

### I8 条件边 + 追问短路
- parse_intent 后接 dd_conditional_edges：clarification_needed → sk_clarification → END；否则 → generate_sql。
- alidate_sql 后接条件边：ok → execute_sql；否则 → END。execute_sql 里的旧 if 已删除，节点只执行。
- 路由函数 oute_after_parse / oute_after_validate 是纯判断，不改 state；失败说明由 validate_sql 写进 error 字段。
- 条件边第三个参数是"标签 → 目标"映射表；"end": END 可以映射到结束节点。
- generate_sql 里 I7 加的 clarification 内部短路已删除——这个决定现在只存在于边上，避免两处判断。
- 追问路径的 state 只有 intent / final_answer 等，没有 sql_candidate / validation_result / execution_result（测试断言）。

### I9 错误闭环 + 回边
- 图：execute_sql →(失败) analyze_error →(可修且 <2 次) revise_sql → validate_sql（回边），成功或到上限 → END。
- MAX_RETRIES = 2、RETRYABLE_CODES = {syntax_error, missing_column, missing_table} 定义在 nalyze_error.py；环的出口是 oute_after_error 对 etry_count 的检查。
- evise_sql 每次调用 etry_count + 1，并清空 execution_result 与 error；修正后的 SQL 必须重新过完整 alidate_sql。
- 校验拒绝（validator 拦截）不进重试，直接 END（spec §4.6：校验拒绝 → 安全错误，不执行）。
- 执行成功时 execute_sql 把 error 清成 None，避免重试成功后残留旧错误。
- 实测：SELECT attempt_date ... 执行报 missing_column，修复器改为 DATE(attempted_at) AS attempt_date ...，etry_count=1。
- 环境提醒：集成测试依赖 Docker  Desktop 的 mp-mysql 容器；容器没起时整组测试是 **skipped** 而不是 failed，看到大量 skipped 要先启动 docker start mp-mysql。

### I10 结果分析与成答
- 新增 pp/agent/nodes/format_answer.py + prompts/answer.txt，AnswerDraft（calculations / interpretation / limitations）。
- 四段式：查询结果（程序用 execution_result 渲染 markdown 表，模型碰不到）→ 计算结果 / 分析解释 / 假设与限制（模型写，程序追加确定性限制）。
- 确定性追加：行数触顶提示、样本截断（>50 行）、SQL 生成时的 assumptions、相对时间基准说明。
- 空结果不调模型：直接输出"0 行，不能据此断定业务上不存在"。
- 失败路径（校验拒绝 / 重试耗尽 / 不可重试）走确定性 【查询失败】 文案，不调模型。
- graph 路由改为：validate 失败 / 执行成功 / error 终止 都汇入 ormat_answer → END；sk_clarification 保持自产 inal_answer → END。

### I11 FastAPI 接入
- 新增 pp/main.py、pp/api/routes.py、pp/api/schemas.py。
- POST /query 请求 {question, thread_id?}，响应 {request_id, thread_id, status, final_answer, sql, columns, rows, row_count, error}。
- status: nswered | 
eeds_clarification | ailed；内部字段（schema_context / sql_candidate / validation_result / retry_count / 完整 state）不进响应。
- endpoint 用同步 def，由 FastAPI 放进线程池；graph.invoke 异常统一捕获、logger.exception 记录、返回脱敏 internal_error，堆栈不外泄。
- 实测：uv run uvicorn app.main:app --port 8000；本机 8010 端口被 Windows 保留（WinError 10013），换空闲端口 7841 成功。
- PowerShell 5.1 的 Invoke-RestMethod 会把无 charset 的 JSON 按 Latin-1 显示乱码，实际响应是 UTF-8；用 Python httpx 读 esp.json() 正常。
- 测试：TestClient + 假模型，覆盖 answered / needs_clarification / failed / 空问题 422，共 4 条。
