# 人工修复 Redis 库存

领券消息还在排队时，Redis 已经扣了库存，MySQL 可能还没有发券记录。先让消费追上来，再看差额是否还在。[一千张券的误判案例](../reports/stock-guard.md)记录了这种情况。

如果诊断结果为 `REDIS_PRE_DEDUCT_LEAK`，排除在途请求后 Redis 余量仍偏低，且提案要求执行 `ALIGN_REDIS_STOCK`，按下文操作。管理员审批，运维人员修改库存并登记结果，Agent 负责复验。

## 先判断是否可以对齐库存

| 现场情况 | 处理方式 |
|---|---|
| Redis 余量与发券明细相符，只有 `issued_quantity` 不符 | 核查数据库计数，保留 Redis 原值。 |
| 出现 `COUPON_OVERSOLD` 或 `REDIS_OVER_ALLOCATED_RISK` | 暂停受影响的领券，按高风险事件排查超发或超额预扣。 |
| 多种异常同时存在，或提案要求 `NO_ACTION`、`FIX_DB_ISSUED_COUNTER`、`INVESTIGATE_ORDER_COUPON` | 按对应异常继续调查，停止本次对齐。 |
| 消息尚未排空、仍有未结预扣，或有领券结果待核查 | 先查明每笔请求的去向。不能据此补库存，也不要手动给单个券号加回库存。 |
| 库存、批次或未结索引缺失，或核查记录写入失败 | 保持停流，转到文末的[异常恢复](#recovery)。 |

## 1. 暂停写入，核对发券明细

从入口关闭受影响模板的领券和调量，停止新的消息投递和重投。让消费者处理完已有消息，在 [RabbitMQ 管理台](http://localhost:15672)确认 `coupon.claim.queue` 的 `Ready` 和 `Unacked` 都为 0。隔离死信和旧批次消息，保留消息记录。

暂停消费及其他库存写入，等在途事务结束。确认没有自动重启的旧实例。保留审批、查询和复验所需的服务。**从核对主库到复验完成，全程保持业务写入暂停。** 领券脚本没有维修开关，低峰时段也可能有新请求。

下面的 SQL 在 MySQL 主库的 UTC 会话中执行。将尖括号内的占位符连同尖括号一起替换。下文的 `<APPROVED_HASH>` 始终使用本次核对的 `proposalHash`。模板编号 `template_no` 用于查库，数值主键 `id` 用于拼接 Redis 键。

```sql
SELECT t.id, t.template_no, t.total_quantity, t.issued_quantity,
       COUNT(u.id) AS actual_issued_count,
       t.total_quantity - COUNT(u.id) AS actual_remaining
FROM coupon_template t
LEFT JOIN user_coupon u ON u.template_id = t.id
WHERE t.template_no = '<TEMPLATE_NO>'
GROUP BY t.id, t.template_no, t.total_quantity, t.issued_quantity;
```

记下发起调查时返回的 `diagnosisId`。从调查响应或 `GET /investigations/<DIAGNOSIS_ID>` 读取 `proposalId` 和 `proposalHash`。待审批时还没有终态报告。用这三个值在主库查提案原件。

```sql
SELECT status, action_type, root_cause_codes_json, observed_redis_remaining,
       recommended_target_value, precheck_checklist_json, expires_at
FROM repair_proposal
WHERE diagnosis_id = '<DIAGNOSIS_ID>'
  AND proposal_id = '<PROPOSAL_ID>'
  AND proposal_hash = '<APPROVED_HASH>'
  AND template_no = '<TEMPLATE_NO>';
```

两次查询都应只返回一行。核对根因和动作符合本手册的适用范围，再检查以下三项。

- `issued_quantity` 与实际发券数 `actual_issued_count` 相等。
- 提案的目标值 `recommended_target_value` 等于 `actual_remaining`，且高于本次核实的 Redis 余量。
- 该模板没有未处理的 `claim_review` 记录。按主库发券明细逐一核对已领用户集合 `coupon:claimed:users:<ID>`。如需重建，由负责人在停流期间按有效用户记录恢复，并保留模板有效期。

## 2. 审批提案

在 Java 管理端按模板查询提案，核对 `diagnosisId`、`proposalId`、`templateNo`、`actionType` 和 `proposalHash`。保存审批原件和哈希，后续步骤都使用同一份。

下列 Bash 示例使用默认本机端口。将审批密钥和调查密钥分别放入环境变量 `ADMIN_API_KEY` 和 `INVARIANTOPS_API_KEY`。HTTP 请求失败时先查当前状态，不要继续执行下一步。

```bash
curl -fsS --get 'http://localhost:8080/api/admin/repairs/proposals' \
  -H "X-Admin-Api-Key: $ADMIN_API_KEY" \
  --data-urlencode 'templateNo=<TEMPLATE_NO>'
```

只有 `PENDING_REVIEW` 的提案需要提交审批。若已是 `APPROVED_AWAITING_EXECUTION`，核对审批原件后查看调查进度，跳过重复审批。已拒绝、过期或内容发生变化的提案不能执行。

```bash
curl -fsS -X POST 'http://localhost:8080/api/admin/repairs/proposals/<PROPOSAL_ID>/decision' \
  -H 'Content-Type: application/json' \
  -H "X-Admin-Api-Key: $ADMIN_API_KEY" \
  -d '{
    "idempotencyKey": "apr-<PROPOSAL_ID>-01",
    "decision": "APPROVE",
    "expectedProposalHash": "<APPROVED_HASH>",
    "approver": "<APPROVER>",
    "comment": "已核对发券明细和目标余量，队列已排空，写入已暂停"
  }'
```

确认 Java 端状态已变为 `APPROVED_AWAITING_EXECUTION`。如果调查还在等待审批，调用一次 `resume`。通过 `GET /investigations/<DIAGNOSIS_ID>` 查询进度，等 `status` 变为 `WAITING_FOR_HUMAN_EXECUTION` 再执行。

```bash
curl -fsS -X POST 'http://localhost:8000/investigations/<DIAGNOSIS_ID>/resume' \
  -H 'Content-Type: application/json' \
  -H "X-Api-Key: $INVARIANTOPS_API_KEY" -d '{}'
```

## 3. 复核审批原件，执行库存对齐

再次确认队列为空、主库事务已结束、业务写入仍暂停。Lua 只能核对 Redis 内的数据，审批是否有效、主库余量是否变化要在执行前查明。

```sql
SELECT t.id, p.precheck_checklist_json, p.observed_redis_remaining,
       p.recommended_target_value,
       FLOOR(UNIX_TIMESTAMP(p.expires_at)) AS deadline
FROM repair_proposal p
JOIN coupon_template t ON t.template_no = p.template_no
WHERE p.proposal_id = '<PROPOSAL_ID>'
  AND p.diagnosis_id = '<DIAGNOSIS_ID>'
  AND p.proposal_hash = '<APPROVED_HASH>'
  AND p.template_no = '<TEMPLATE_NO>'
  AND p.status = 'APPROVED_AWAITING_EXECUTION'
  AND p.action_type = 'ALIGN_REDIS_STOCK'
  AND p.expires_at > UTC_TIMESTAMP()
  AND t.issued_quantity = (
      SELECT COUNT(*) FROM user_coupon u WHERE u.template_id = t.id
  )
  AND t.total_quantity - t.issued_quantity = p.recommended_target_value;
```

只接受一行结果。从 `precheck_checklist_json` 中提取唯一以 `STOCK_GUARD:` 开头的字符串，原样使用。提案缺少这条记录、查询结果不符或审批已过期时，停止执行并重新诊断。不能用 Redis 当前版本补写旧提案。

| 脚本参数 | 取值 |
|---|---|
| `<ID>` | 查询结果中的模板主键 `id` |
| `<STOCK_GUARD>` | 审批原件中含模板主键、批次和版本的完整字符串 |
| `<BEFORE>` | `observed_redis_remaining`，须与当前库存相同 |
| `<TARGET>` | `recommended_target_value` |
| `<NEW_UUID>` | 从未使用过的新批次号，执行前记入工单 |
| `<DEADLINE>` | 查询返回的 `deadline`，单位为秒 |

在仓库根目录运行 [align_stock.lua](align_stock.lua)。示例使用 redis-cli 默认连接，执行前确认连接的是目标单机 Redis 实例和数据库。

```bash
redis-cli --eval docs/runbooks/align_stock.lua \
  "coupon:stock:<ID>" "coupon:stock:epoch:<ID>" "coupon:pending:<ID>" , \
  "<STOCK_GUARD>" "<BEFORE>" "<TARGET>" "<NEW_UUID>" "<DEADLINE>"
```

返回 `1` 后，核对库存等于目标值，批次键与未结索引的 `epoch` 都等于新批次，索引只有 `epoch` 和 `rev` 两项，且 `rev` 为 0。再核对已领用户集合。旧批次的补偿凭据不能用于新批次。

**返回 0 时停止。** 保留原参数并检查提案有效期、批次、版本和未结请求。若连接中断或脚本报错，先查库存和批次确认写入结果。不要改参数重试，也不要直接执行 `SET`。

## 4. 登记执行结果

回填接口只记录操作。下面是已确认成功的示例，`executedAt` 填实际执行时间，使用 UTC 格式。中止填 `ABORTED`，已确认失败填 `FAILED`，并据实修改摘要和快照。结果仍不清楚时，保持停流，先核查再登记。

```bash
curl -fsS -X POST 'http://localhost:8080/api/admin/repairs/proposals/<PROPOSAL_ID>/execution' \
  -H 'Content-Type: application/json' \
  -H "X-Admin-Api-Key: $ADMIN_API_KEY" \
  -d '{
    "idempotencyKey": "exe-<PROPOSAL_ID>-01",
    "expectedProposalHash": "<APPROVED_HASH>",
    "executor": "<EXECUTOR>",
    "executionChannel": "OPS_RUNBOOK",
    "externalTicketId": "<TICKET_ID>",
    "reportedStatus": "SUCCESS",
    "executedActionSummary": "已核对库存、批次、未结索引和已领用户集合",
    "beforeSnapshotNote": "redis=<BEFORE>",
    "afterSnapshotNote": "redis=<TARGET>, epoch=<NEW_UUID>",
    "executedAt": "<UTC_ISO_8601>"
  }'
```

审批或回填响应丢失时，先查询提案状态。重发同一请求要复用原幂等键和原请求内容。若库存已经改动但回填被拒，保留操作记录并交负责人核查，不要再次执行库存脚本。

## 5. 复验后恢复服务

确认回填已受理，再次调用 `resume`。等调查完成后再读取报告。若报告接口返回 409 并提示尚未生成终态报告，查询调查进度，稍后再读报告。成功回报会触发一次独立复验，使用新的追踪编号重新取证。失败或中止会留下审计记录，跳过成功复验。

```bash
curl -fsS -X POST 'http://localhost:8000/investigations/<DIAGNOSIS_ID>/resume' \
  -H 'Content-Type: application/json' \
  -H "X-Api-Key: $INVARIANTOPS_API_KEY" -d '{}'

curl -fsS 'http://localhost:8000/investigations/<DIAGNOSIS_ID>/report' \
  -H "X-Api-Key: $INVARIANTOPS_API_KEY"
```

| 复验结果 | 下一步 |
|---|---|
| `VERIFIED_RECOVERED` | 核对复验已回写 Java、待核查事项已清零。先恢复消费，观察无异常后再开放领券和调量。 |
| `VERIFIED_STILL_FAILING` | 保持停流。检查未消费消息、并发写入和模板键，保留工单继续排查。 |
| `VERIFIED_INCONCLUSIVE` | 保持停流。检查采样和基础设施，待数据稳定后重新调查。 |

<a id="recovery"></a>
## 异常恢复

以下操作由项目负责人单独执行。正常对齐流程不需要重建索引。

### 库存或批次缺失

停止领券和调量，保存主库、队列、日志和备份。库存或批次缺失、不可读时，两个 Lua 脚本都不能使用。先按灾备流程离线恢复可信备份，再逐笔核对发券、补偿记录和已领用户集合。确认一致后才能迁移索引并复验。

如果主库、日志卷和 Redis 暂停标志同时不可信，从服务外关闭入口，禁用自动重启，停止所有 Java 消费实例并隔离队列。单机演练可用 `docker compose stop campus-coupon`。确认没有其他写入进程。恢复内部服务时保持外部入口关闭，核查所有受影响模板，不能只凭暂停键消失就恢复流量。

### 核查记录未能写入主库

检查 `java_logs` 卷中的 `/app/logs/claim-review-pending.jsonl`。保留审计副本，按以下顺序处理。

1. 按 `eventId` 在独立事务中写入 `claim_review_event`。仅首次插入时更新 `claim_review`，确认事务提交后再处理死信。
2. 逐笔核对主库，登记 `operator_name` 和 `evidence`，核查完成后将 `state` 更新为 `RESOLVED`。证据缺失、日志不可写或事务未决时保持停流。
3. 待核查事项清零且库存复验通过后，将日志归档并移出原路径。保持入口关闭，由负责人清除本次暂停标志 `coupon:claim:paused`，重启应用。先恢复消费，复核无异常后再开放领券。

### 迁移或重建未结索引

[rebuild_pending.lua](rebuild_pending.lua) 会删除旧索引并切换批次，保留当前库存值。每个模板只执行一次。执行前逐项确认以下条件。

- 所有写入已暂停，旧版写入端已停用，主库事务已结束。
- 队列已清空，死信已隔离，所有待核查事项已处理，能证明没有在途请求。
- 已归档旧索引和票据，Redis 已启用无淘汰策略。

```bash
redis-cli --eval docs/runbooks/rebuild_pending.lua \
  "coupon:stock:<ID>" "coupon:stock:epoch:<ID>" "coupon:pending:<ID>" , \
  "<OLD_EPOCH>" "<CURRENT_STOCK>" "<NEW_UUID>"
```

使用已核实的原批次、当前库存和全新的批次号。确认脚本返回 `1`，库存未变，索引 `HLEN` 为 2，`epoch` 等于新批次，`rev` 为 0。检查不通过时保持停流。重建后重新诊断，如需调整库存，重新申请提案。
