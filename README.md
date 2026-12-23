# DB_Copilot

用户用自然语言提问，系统判断信息是否充分。条件不足时先追问，条件充分时生成 SQL，通过校验后只读查询 MySQL，再解释结果。

## 第一课 · 一句话怎样变成一次追问

从项目根目录运行。已有虚拟环境可以跳过第一条命令。

```powershell
uv sync --locked
.\.venv\Scripts\python.exe -m scripts.lesson_01
```

[练习脚本](scripts/lesson_01.py) 固定了模型返回值，走项目实际的追问分支，无需启动 MySQL 或配置模型密钥。先猜一下，最后还能看到用户原话吗？

| 时机 | State 中的字段 | 对应源码 |
| --- | --- | --- |
| 刚收到问题 | `user_question` | [状态定义](app/agent/state.py) |
| 解析意图后 | 再加 `intent` | [解析节点](app/agent/nodes/parse_intent.py) |
| 生成追问后 | 再加 `final_answer` | [追问节点](app/agent/nodes/clarify.py) |

打开 [graph.py](app/agent/graph.py)，找到 `route_after_parse`。它读取 `clarification_needed` 来决定下一个节点。追问节点返回后，图走到 END，本次请求结束。

**动手练习**　把脚本中的 `missing_information` 改成空列表，保留 `clarification_needed=True`。先预测哪些字段和文字会变，再运行验证。读一遍追问节点，解释为什么字段名没有变化。

## 学习路线与验收

1. 从 State、节点和条件边入手，能画出追问与正常查询两条路径。
2. 跟踪一次真实查询，能解释模型输出、表结构、SQL 校验和只读账号各自的职责。
3. 用测试重现执行错误，能说明重试如何终止、改写后为什么要重新校验，以及接口如何报告失败。
4. 接入 Langfuse，能用请求 ID 定位失败节点，验证敏感信息处理和观测服务故障时的行为。
5. 建立至少 30 道人工核验题，分别衡量 SQL 执行成功率、结果正确率、安全拦截率和任务完成率。把失败样例加入回归测试。

项目已有 `POST /query` 接口。后续按[分步方案](docs/superpowers/specs/2026-12-13-db-copilot-buildout-design.md)推进 I12 和 I13，按[项目规格](DB_Copilot_Project_Spec.md)验收。

运行 `.\.venv\Scripts\python.exe -m pytest -q -rs` 查看通过和跳过的用例。集成测试依赖已初始化的 MySQL，真实模型测试默认跳过。当前开发配置复用其他项目的 `mp-mysql` 容器，连接失败时先检查容器状态。
