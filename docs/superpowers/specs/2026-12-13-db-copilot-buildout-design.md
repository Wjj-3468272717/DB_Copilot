# DB Copilot 分步构建方案（设计文档）

> 版本：v3 · 日期：2026-12-13 · 状态：已确认
> 上游权威：`DB_Copilot_Project_Spec.md`（架构、约束、验收标准以它为准）
> v2 变更：补 I0 脚手架与 I10 成答（12→14 步）；追问改短路；补 State 类型、驱动、指标口径三项决策。
> v3 变更：数据库改为复用已有的 `mp-mysql` 容器（3307），不再自建 mysqld；补两条 Windows/PowerShell 实施注意事项。

## 1. 这份文档解决什么

spec 已经回答"做什么、不许做什么、怎么算验收"。它没有回答两件事：

1. **落地顺序**：一个没写过 LangGraph 的人，按什么顺序把 spec 变成代码，才能每个概念都看得懂。
2. **协作方式**：每一轮改动多大、交付什么、你怎么验证、怎么回退。

本文件只定这两件事。架构、安全红线、评测指标一律引用 spec，不在这里重复。

## 2. 我理解的目标（intent）

- 你从零学 LangGraph：**每个概念第一次出现时必须是这一步的主角**——State 是什么、节点为什么是函数、边和条件边怎么决定走向、图编译后是什么对象、环（回边）为什么不会死循环。概念不夹带、不抢跑。
- 每一轮只动最小的东西，你能逐行看完，并说清它为什么存在。
- 终点是 spec 的 MVP 闭环（自然语言 → 安全只读 SQL → 结果解释），不是一个能聊天的 demo。

## 3. 目标与非目标

**前 5 步内要达到的**：库能查 → Python 能只读读库 → 危险 SQL 被程序拦住 → 第一张图跑通（两个节点写死，但另外两个节点真查数据库）。

**第 13 步之前不碰**：RAG / embedding / pgvector、多 Agent、Web UI、Docker、多轮会话记忆。理由同 spec §2.3：这些能力如果在安全闭环之前接入，出问题时你分不清是 SQL 错了还是检索错了。

## 4. 已定的决策

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| 数据库 | 机器上**已经在跑的 Docker 容器 `mp-mysql`（mysql:8.0.46）**，`127.0.0.1:3307`，我们的库名 `db_copilot`，只读账号 `db_copilot_ro` | 3307 是另一个项目（marketing-platform）起的实例，root 可用。MySQL 里库与库天然隔离，建独立库不碰 `marketing`。**代价**：数据住在那个项目的卷里，它 `docker compose down -v` 时我们的表会一起消失——所以建库/种子全部写成可重放的 `scripts/sql/*.sql`，一条 `scripts/db_init.ps1` 就能恢复。想彻底隔离，随时可换成本项目专用容器（换 3308、自己的卷），代码只改 `.env` 两行。 |
| 端口 | 3307（沿用共享实例），不用系统 MySQL84 的 3306 | 系统 MySQL84 服务需要管理员权限才能启动，当前会话没有。 |
| Python | 3.13.13 | 满足 spec §14.2 的 ≥3.11（Langfuse SDK v5）。 |
| 依赖管理 | `uv` + `pyproject.toml` + `uv.lock` | spec §12 要求锁版本；uv 装环境比 pip 快一个数量级。 |
| 数据库驱动 | `pymysql[rsa]` | 同步、依赖少。MySQL 8.4 默认 `caching_sha2_password`，缺 `cryptography` 会直接连不上，所以带 extra。 |
| 配置 | `pydantic-settings` 读 `.env`；`.env` 进 `.gitignore`，`.env.example` 只留变量名 | spec §12、§8 红线 8。 |
| 数据库账号 | `root` 只用来跑 DDL；应用一律 `db_copilot_ro`（仅 `SELECT`） | spec §4.4 三层防线中的第二层，第 2 步就生效，不留后补。 |
| 图 State | `TypedDict`，节点只返回"改了的那几个键" | 局部更新是 LangGraph 的默认心智模型。用 Pydantic 类做 State 也能跑，但节点里要写 `state.sql` 而不是 `state["sql"]`，两种写法混用是新手翻车点。Pydantic 只留给 `QueryIntent` / `SQLCandidate` / `QueryExecutionResult` 这类"校验边界"对象。 |
| 追问策略（MVP） | **短路**：`clarification_needed=true` 直接走到 END 返回问题 | spec §5.3 原话是"追问**或**暂停节点"，两者都合规。真 `interrupt()` 要 checkpointer + thread_id + 两段式接口（第一问返回问题，第二问带补充条件续跑），留到 V1 单独做一课。 |
| 评测指标（MVP） | 报 4 项：执行成功率、结果正确率、安全拦截率、任务完成率；I12 后加轨迹完整率 | spec §7.2 的"Schema 命中率"在 MVP 没有检索器，恒等于 100%，报了等于自欺，明确留给 V1。 |
| LLM | DeepSeek（OpenAI 兼容端点） | spec 指定；第 6 步才第一次真正调用。 |

## 5. 步进契约（每一轮怎么交付）

- 一轮 = **一个可独立验证的增量**：通常 1 个新文件，最多 2 个；代码量尽量 ≤120 行。
- 每轮固定五段输出：
  1. 这一步解决什么问题（一句话）；
  2. 完整代码（不是 diff 摘要）；
  3. 怎么跑、你应该看到什么（真实命令 + 真实预期输出）；
  4. 为什么这么写——含这一步新出现的 LangGraph / 工程概念；
  5. 下一步是什么（让你知道方向，但不动手）。
- 每轮结束 `git commit` 一个点。想回到上一步，`git revert` 一行就够。
- **你说"继续"我才往下走**；你指出问题我就地改，不推进到下一步。
- 失败也是交付：跑不通时我停下来解释原因和取舍，不绕过去、不"顺手"改别的文件。

## 6. 十四步清单

| 步 | 阶段 | 增量 | 新增文件 | 你会在这里看懂 | 验证方式 |
| --- | --- | --- | --- | --- | --- |
| I0 | — | 脚手架：依赖锁定、`.gitignore` 补 `.data/` 和 `.env`、`app/` 包骨架 | `pyproject.toml`、`.env.example`、`app/__init__.py` | 为什么先锁版本；为什么 `.env` 永不进 Git | `uv sync` 后 `python -c "import langgraph; print(...)"` |
| I1 | P0 | 起库 + 只读账号 + `merchants` 表 + 20 行种子 | `scripts/db_start.ps1`、`scripts/sql/001_init.sql` | 为什么应用账号只能 SELECT；表结构的最小形态 | `mysql -u db_copilot_ro` 查到 20 行 |
| I2 | P0 | 配置 + 只读执行器 | `app/core/config.py`、`app/sql/executor.py` | 连接、超时、行数上限、错误怎么变成 `QueryExecutionResult` | `uv run python -m app.sql.executor` |
| I3 | P0 | 补齐 4 张表 + 种子数据 | `scripts/sql/002_seed.sql` | 指标口径怎么落到字段上；JOIN 为什么这么连 | 三条业务 SQL 算出真数 |
| I4 | P1 | SQLGlot 静态校验器（测试先行） | `app/sql/validator.py`、`tests/unit/test_validator.py` | AST 校验为什么比字符串匹配可靠 | 危险语句全拒、合法查询全过 |
| I5 | P2 | **第一张图**：4 节点直线图，`parse_intent`/`generate_sql` 写死，`validate_sql`/`execute_sql` 调 I2/I4 真模块 | `app/agent/state.py`、`app/agent/graph.py` | State、节点函数、边、`compile()`、`invoke()` 返回什么 | 跑一次，看到 state 里是真实的查询结果 |
| I6 | P1 | 意图解析接真模型 | `app/llm/client.py`、`app/agent/nodes/parse_intent.py` | 结构化输出 + Pydantic 校验；节点挪出 `graph.py` 只改一行 import | 5 个问题解析出正确 `QueryIntent` |
| I7 | P1 | SQL 生成接真模型 | `app/agent/nodes/generate_sql.py`、`app/agent/prompts/sql_generator.txt` | Prompt 与代码分离；为什么"生成"和"执行"必须是两个节点 | 多表聚合问题生成出能跑的 SQL |
| I8 | P2 | 条件边 + 追问短路 | 改 `graph.py`（几行） | 条件边怎么读 state 决定走向；"硬编"和"承认不知道"的区别 | 模糊问题返回追问，且没有 SQL 被执行 |
| I9 | P2 | 错误闭环：分类 → 重写 → 最多 2 次 | `app/agent/nodes/analyze_error.py`、`app/agent/nodes/revise_sql.py` | 回边（环）为什么不会死循环；重试上限怎么体现在 state 上 | 人为写错字段名，2 次内修好或明确失败 |
| I10 | P1 | 结果分析 + 成答 | `app/agent/nodes/format_answer.py`、`app/agent/prompts/answer.txt` | 四段式回答（查询结果/计算/解释/限制）为什么必须分开 | 正常、空结果、失败三种情况各出一次答案 |
| I11 | P3 | FastAPI 接入 | `app/main.py`、`app/api/routes.py` | 图怎么变成 HTTP 接口；request_id/thread_id 放哪 | `curl` 拿到结构化答案 |
| I12 | P3 | Langfuse 轨迹 | `app/observability/langfuse.py` | CallbackHandler 怎么挂到图调用上 | Langfuse 里看到完整 Trace |
| I13 | P4 | 30 条评测集 + 批跑 | `data/eval/questions.jsonl`、`scripts/run_eval.py` | 指标口径；为什么必须固定数据集和模型参数 | 输出评测报告 |

两点说明：

- **I0–I5 的逐步任务清单**在 `docs/superpowers/plans/2026-12-13-db-copilot-p0-p1.md`；I6 起按本表逐轮执行，每轮结束更新对应实现笔记。

- **I8 和 I9 的顺序是刻意的**：先用一条"两个分支、无环"的条件边学会条件边，再学"有环 + 计数器"的回边。反过来第一次就碰环，很容易停在无限循环里查半天。
- **节点先内联，后搬家**：I5 的 4 个节点函数写在 `graph.py` 里（一个文件读完）。I6、I7 每接一个真节点，就把它挪到 `nodes/` 下——改动只有"删函数 + 加一行 import"。这是故意的练习：图只认函数，不认函数住哪。

## 7. 数据模型（第一版）

5 张表，全部 `InnoDB`、`utf8mb4`；时间用 `DATETIME`，按数据库所在机器的本地时间存——这就是 spec §4.2 要求的"时间字段时区口径"。

```text
merchants(id, name, city, onboarded_at)
products(id, merchant_id → merchants.id, title, category, price, status, created_at)
publish_attempts(id, product_id → products.id, attempted_at, success, fail_reason, duration_ms)
orders(id, merchant_id → merchants.id, ordered_at, city, amount, status)
order_items(id, order_id → orders.id, product_id → products.id, quantity, unit_price)
```

- 商品发布成功率 = `SUM(success) / COUNT(*)` over `publish_attempts`（按 `attempted_at` 分天）。
- 订单量与成交额 = `COUNT(*)`、`SUM(amount)` over `orders`（`status='paid'`）。
- I1 只建 `merchants`；其余 4 张表在 I3 出现，**等第一个真正需要 JOIN 的问题出现时再长**。

## 8. 风险与取舍

- **只读账号不是装饰**：I2 起所有代码走 `db_copilot_ro`，DDL/种子单独用 root 跑。即使 I4 的校验器有漏洞，数据库层仍然挡得住。
- **`.data/` 和 `.env` 必须进 `.gitignore`**：数据目录几百 MB，`.env` 有 key。当前 `.gitignore` 里没有这两条，I0 补。
- **想换 Docker 只改两处**：`config.py` 里的 DSN 和启动脚本；`executor`/`validator`/`graph` 一行不用动。这就是 I2 先把连接信息收进 config 的原因。
- **LangGraph API 以 1.0 为准**：`StateGraph` / `START` / `END` / `add_conditional_edges` / `compile(name=...)`，不用旧版写法；版本锁在 `pyproject.toml`。
- **每步只跑得起一半也算正常**：I5 的图在 I6 之前没有智能，只能查固定问题。这是刻意的——先让骨架跑通，再接大脑。
- **I12 需要你提供 Langfuse Cloud 的 key**，否则那一步只能"写好了但验收不了"。如果到那时你不想用 Cloud，我们再单独讨论自托管。
- **`.ps1` 脚本必须存成 UTF-8 带 BOM**：Windows PowerShell 5.1 会把无 BOM 的中文脚本按 GBK 解析，直接报一堆莫名其妙的语法错误（I1 实际踩过）。另外执行策略默认禁止运行脚本，用 `powershell -ExecutionPolicy Bypass -File .\scripts\db_init.ps1` 调用。
- **只读账号用 `'db_copilot_ro'@'%'`**：从宿主机连容器时，MySQL 看到的来源是 Docker 网桥地址（实测 `172.19.0.1`），写 `@'127.0.0.1'` 会连不上。限制落在"只有 SELECT on db_copilot.*"上，不是 hosts 上。

## 9. 需要你准备 / 留给我决定的

**需要你准备的（不急，到那一步前给就行）**：DeepSeek API key（I6 前）；Langfuse Cloud key（I12 前）。

**留给我决定的**：每张表的字段长度、索引、种子数据的业务细节（商家名、城市、失败原因取值域）；Prompt 措辞（I6 起）；评测问题集的题目（I4 起逐步积累，I13 汇总）。
