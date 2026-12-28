# InvariantOps

InvariantOps 用来排查优惠券库存差异。它把 Redis 预扣记录、MySQL 发券明细和业务日志放在一起核对，帮助值班人员判断是否需要修库存。

一次测试中，1,000 人领取同一批优惠券。Redis 余量从 10,000 张降到 9,000 张，MySQL 里却还没有发券记录。连续采样三次，差额始终是 1,000 张。

当时消费者已暂停，1,000 条消息都在 RabbitMQ 里排队。系统查到这批预扣尚未结清，暂缓生成修复提案。恢复消费后，两边的余量都变成了 9,000 张。要是在消息排队时补库存，Redis 就会多出 1,000 张可领额度。

[运行演示](#quickstart) · [查看架构](#system) · [实验结果](#results) · [部署和测试](#setup)

<a id="quickstart"></a>
## 运行演示

准备 Python 3.12 和 Docker Desktop，切换到 Linux 容器。在仓库根目录运行下列命令。首次构建需要联网下载依赖，演示会自动生成测试凭据，关闭外部模型调用。

先领一张券，检查从预扣到入库的完整流程。

```powershell
python docs/runbooks/day1.py
```

初始库存为 100 张。脚本会核对 Redis 余量为 99、MySQL 新增一条发券明细，并向 Agent 请求调查报告。成功时最后一行显示 `PASS: HEALTHY, verify_invariants SUCCESS`。

等第一个脚本退出，再复现开头的消息积压。

```powershell
python docs/runbooks/day2.py
```

| 消费状态 | Redis 余量 | 按发券明细计算的余量 | 未结预扣 | 诊断结果 |
|---|---:|---:|---:|---|
| 暂停 | 9,000 | 10,000 | 1,000 | `INCONCLUSIVE`，暂缓对齐 |
| 恢复并排空 | 9,000 | 9,000 | 0 | `HEALTHY`，用户和券号逐一匹配 |

两个脚本分别创建独立的 Compose 项目，共用本机端口。退出时会停止服务，保留容器和数据卷。遇到端口冲突时，检查 `28480`、`28481`、`23406`、`26479`、`25773` 和 `25774`。

<a id="system"></a>
## 系统架构

![Java 服务负责领券和审批，Python Agent 通过 HTTP 获取证据。](docs/diagrams/system.svg)

[Java 服务](campus-coupon/src/main/java/com/campus/coupon/)处理领券、发券和审批。它按券模板核对三项数据，分别是 Redis 剩余量、MySQL 已发计数和实际发券明细。即使计数有误，只要 Redis 余量与发券明细相符，调整库存也解决不了计数问题。

[Python 服务](invariant-ops/app/main.py)用 FastAPI 接收告警和调查请求，用 LangGraph 记录调查进度。Agent 通过 Java 接口取证、提交提案和发起复验。Compose 没有给它分配业务数据库、Redis、RabbitMQ 或管理员的凭据。

<a id="agent"></a>
### 什么时候需要模型

[调查流程](invariant-ops/app/agent/graph.py)先调用 Java 校验库存、发券和订单。如果校验通过，直接生成健康报告。如果 Redis 可领数已超过实际余量，系统发出高风险提示，不生成自动调整库存的指令。

校验结果未决时，[规划节点](invariant-ops/app/agent/nodes/plan.py)根据已收集的证据选择下一步，例如查询库存快照或审计发券明细。未配置模型时，服务按规则选择工具。

![从不变量校验到补充取证、人工审批和独立复验的调查流程。](docs/diagrams/investigation.svg)

模型只能引用本轮可见的证据编号。[规划检查](invariant-ops/app/agent/plan_guard.py)拒绝跨模板和重复请求，最多允许两次重规划。[工具执行层](invariant-ops/app/harness/)检查权限、超时和调用次数。找不到新的取证动作时，报告会列出尚待核实的假设。

需要修库存时，管理员审批提案，运维人员按[修复手册](docs/runbooks/redis-stock-manual-repair.md)操作并回填结果。回填接口只登记执行情况。收到成功回报后，系统发起一次独立复验，重新读取业务数据。

<a id="claim"></a>
### 如何识别未结预扣

![从 Lua 预扣到异步发券，再到确认预扣和应答消息的时序。](docs/diagrams/claim-sequence.svg)

[预扣脚本](campus-coupon/src/main/resources/lua/coupon_deduct.lua)在同一次 Lua 调用中完成去重、扣减和券号登记。[消费者](campus-coupon/src/main/java/com/campus/coupon/coupon/mq/CouponClaimConsumer.java)把发券明细和已发计数放在同一个 MySQL 事务中更新。确认入库或完成补偿后，[状态转换脚本](campus-coupon/src/main/resources/lua/claim_transition.lua)才移除未结标记。

未结记录还包括投递或提交结果不明、需要人工核查的请求。即使消息队列已空，仍要检查这些记录。创建和批准库存对齐提案时，Java 会重新核对主库余量和 [Redis 中的批次、版本与未结索引](campus-coupon/src/main/resources/lua/claim_guard.lua)。即使余量又变回原值，期间发生的领券也会改变版本，旧提案无法通过审批。

[查看旧版误判和修复过程](docs/reports/stock-guard.md)

<a id="results"></a>
## 实验结果

### 接口返回后，发券还要多久

在单机 Docker Desktop 环境下，64 个线程用 5.66 秒提交了 15,000 次领券请求。接口每秒受理 2,650 次，P99 为 74.24 毫秒。同一轮中，MySQL 平均每秒入库约 230 张。最后一个请求返回后，又过了 59.63 秒才观察到全部入库。

把并发提高到 128 个线程后，受理和入库速度都下降了。[压测报告](docs/reports/load-test.md)列出了各档耗时、连接池和消费者参数对照，也记录了 RabbitMQ 发布数与确认数相差 9,126 条的情况。

### 约束输出格式能解决什么

用同一组合成观测分两批调用模型。第一批 6 次请求中，4 次返回了至少一条通过校验的假设。加入严格的 [JSON Schema](invariant-ops/app/agent/structured.py) 后，第二批 6 次都通过了校验，平均耗时从 3.48 秒增至 4.38 秒。

格式合格的假设也可能缺少依据。一次调查中，模型还没查 Redis 快照，就判断 Redis 库存偏高。[评测报告](docs/reports/agent-evaluation.md)记录了当时模型看到了什么，以及调整工具提示后的复测结果。

<a id="setup"></a>
## 部署和测试

<details>
<summary>启动常驻服务</summary>

在仓库根目录用 Bash 创建本地配置。已有的 `.env` 会保留。

```bash
if [ ! -e .env ]; then cp .env.example .env; fi
```

按 [.env.example](.env.example) 填写 MySQL 和 RabbitMQ 凭据，RabbitMQ 使用非 guest 用户。为下列三个变量分别生成不同的随机密钥。

| 变量 | 请求头 | 用途 |
|---|---|---|
| `AGENT_API_KEY` | `X-Agent-Api-Key` | Agent 调用 Java 诊断接口，Java 向 Agent 发送告警 |
| `ADMIN_API_KEY` | `X-Admin-Api-Key` | 管理员审批及登记执行结果 |
| `INVARIANTOPS_API_KEY` | `X-Api-Key` | 发起调查、读取报告和查看案例 |

启用模型时，设置 `LLM_PROVIDER`、`LLM_MODEL` 和相应的密钥。支持 `gemini` 和 `openai_compatible`。

**沿用旧数据卷时，请先完成迁移。** 先停止写入、备份并排空在途消息。旧数据库需要执行 [W01 增量 SQL](campus-coupon/db/W01-claim-review.sql)，再按[修复手册](docs/runbooks/redis-stock-manual-repair.md)校准各模板库存并初始化批次。对于已有的单机 Redis，先在原实例启用 AOF 并确认持久化成功，再切换容器，以免从空 AOF 启动。新建空环境使用 schema.sql 初始化。

```bash
docker compose config --quiet
docker compose up --build -d --wait
docker compose ps
curl http://localhost:8000/health
curl http://localhost:8000/health/java
```

Docker 使用 `application-example.yml`，Compose 注入凭据。独立运行 JAR 时可用 `SPRING_CONFIG_NAME=application-example` 加载模板，或指定外部配置。重新打包使用 `mvn clean package`。

各服务使用 UTC。Python 将工单和报告索引保存在 `/app/data/invariant_ops.db`，将调查检查点保存在 `/app/data/checkpoints.db`。

</details>

<details>
<summary>常用接口</summary>

| 请求 | 用途 |
|---|---|
| `POST /alerts/webhook` | 接收 Java 告警 |
| `POST /investigations` | 发起调查 |
| `GET /investigations/{diagnosis_id}` | 查询进度 |
| `POST /investigations/{diagnosis_id}/resume` | 恢复调查 |
| `GET /investigations/{diagnosis_id}/report` | 获取报告 |
| `GET /alerts/incidents`、`GET /alerts/incidents/{incident_id}` | 查询告警工单 |
| `GET /cases` | 按不变量、根因或关键词检索案例 |
| `GET /api/admin/repairs/proposals` | 查看提案 |
| `POST /api/admin/repairs/proposals/{proposalId}/decision` | 审批提案 |
| `POST /api/admin/repairs/proposals/{proposalId}/execution` | 登记执行结果 |

</details>

<details>
<summary>运行 Java 和 Python 测试</summary>

准备 Java 17、Maven 和 Python 3.12。在仓库根目录打开 PowerShell。

```powershell
mvn -B -f campus-coupon/pom.xml test
Set-Location invariant-ops
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q -m "not integration" --ignore=tests/test_mysql.py --ignore=tests/test_redis.py --ignore=tests/test_llm_client.py --ignore=tests/test_intent.py
Set-Location ..
```

[CI 配置](.github/workflows/ci.yml)包含离线回归、JAR 配置检查和 Compose 校验。单独运行调查轨迹评测时，在 `invariant-ops` 目录执行以下命令。

```powershell
.\.venv\Scripts\python.exe -m pytest -s tests/evaluation/test_trajectory_eval.py
```

开发环境的 `requirements.txt` 包含旧版 MCP 和直连适配器的测试依赖。运行镜像只安装 `requirements-runtime.txt`，构建时排除旧模块。

</details>

<details>
<summary>联调 Java 和 Python</summary>

契约测试会创建提案。请选择隔离环境，启动服务并初始化测试模板，再在 `invariant-ops` 目录运行以下命令。

```powershell
$env:RUN_LIVE_JAVA_CONTRACT="1"
$env:JAVA_API_BASE_URL="http://localhost:8080"
$env:JAVA_AGENT_API_KEY="<AGENT_API_KEY>"
$env:JAVA_TEST_TEMPLATE_NO="<已初始化的模板编号>"
.\.venv\Scripts\python.exe -m pytest -m integration tests/integration/test_java_contract.py
```

</details>
