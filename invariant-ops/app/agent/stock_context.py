"""Names and arithmetic for model inputs only."""
from app.claim_knowledge import claim_context

NAMES = {"redis_stock":"redis_remaining_stock", "actual_remaining":"db_remaining_by_issued_rows",
         "issued":"db_issued_counter", "actual_issued":"db_user_coupon_count"}
DELTA = {"redis":"delta_redis_remaining", "actual":"delta_db_remaining", "evidence":"available_log_type"}
DEFINITIONS = {
    "redis_remaining_stock":"Redis 中可供预扣的剩余量",
    "db_remaining_by_issued_rows":"模板总量减已提交的发券明细数，不扣除尚未入库的预扣请求",
    "db_issued_counter":"模板表记录的已发数量",
    "db_user_coupon_count":"已提交的 user_coupon 明细行数",
    "issued_rows_minus_counter":"已提交明细数减模板表已发计数",
    "redis_minus_db_remaining":"Redis 剩余减按发券明细计算的数据库剩余，正数表示 Redis 更高",
    "delta_redis_remaining":"单步操作对 Redis 剩余的增量，非快照值",
    "delta_db_remaining":"单步操作对按发券明细计算的数据库剩余的增量，非快照值",
    "available_log_type":"该步骤可能具备的日志类型，不是本次事故的实际日志",
}


def named_facts(kind, facts):
    names = dict(NAMES)
    if "difference" in facts:
        names["difference"] = {"ISSUANCE_AUDIT": "issued_rows_minus_counter",
                               "STOCK_SNAPSHOT": "redis_minus_db_remaining"}[kind]
    return {names.get(k, k): v for k, v in facts.items()}


def name_flow(body):
    flow = body["claim_flow"]
    flow["facts"] = [{DELTA.get(k,k):v for k,v in f.items()} for f in flow["facts"]]
    flow["scope"] = (flow["scope"].replace("每步对 redis 库存和 actual 实际剩余量的增量",
                                          "每步库存和实际剩余量的增量分别为 delta_redis_remaining 和 delta_db_remaining")
                     .replace("actual=", "db_remaining_by_issued_rows=")
                     .replace("evidence描述", "available_log_type描述"))


def stock_context(facts, memory, state, refs):
    body = {"definitions": DEFINITIONS, **claim_context(facts)}
    if not facts:
        return body
    name_flow(body)
    # An invalid or omitted newer snapshot must not resurrect an old observation.
    latest = next((r for r in reversed(state.get("evidence") or [])
                   if isinstance(r, dict) and r.get("evidence_type") == "STOCK_SNAPSHOT"), None)
    if not latest or latest.get("evidence_id") not in refs:
        return body
    snap = next(o for o in memory.evidence if o.evidence_id == latest["evidence_id"])
    data = snap.facts
    redis = data["redis_remaining_stock"]
    db = data["db_remaining_by_issued_rows"]
    if any(type(n) is not int or n < 0 for n in (redis, db)):
        return body
    gap = redis - db
    impact = {f["event"]: f["redis"] - f["actual"] for f in facts
              if type(f.get("redis")) is int and type(f.get("actual")) is int}
    if gap != data["redis_minus_db_remaining"] or impact.get("reserve") != -1:
        return body
    body["claim_flow"]["direction_check"] = {
        "evidence_id": snap.evidence_id, "redis_minus_db_remaining": gap,
        "step_delta_of_gap": impact,
        "assumption": "初始一致，仅有一笔或多笔正常预扣尚未提交且未回补，无其他变化。",
        "compatible_with_pending_reservations_alone": gap < 0,
        "limit": "仅核对当前净差方向，不能证明事件发生或排除历史波动和多因素抵消。",
    }
    return body
