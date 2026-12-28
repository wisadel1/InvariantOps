"""Initial investigation only. Never suppress independent reverification."""
import hashlib
import json

from pydantic import ValidationError

from app.schemas import tool_args

MAX_REPLANS = 2
WINDOW_SECONDS = 10
HYPOTHESES = ("重复补偿", "消费延迟", "初始化错误", "人工修改", "发券计数异常", "数据源异常")
TOOL_ARGS = {
    "audit_issuance": tool_args.AuditIssuanceArgs,
    "audit_orders": tool_args.AuditOrdersArgs,
    "get_stock_snapshot": tool_args.GetStockSnapshotArgs,
    "verify_invariants": tool_args.VerifyInvariantsArgs,
    "list_invariants": tool_args.ListInvariantsArgs,
    "search_logs": tool_args.SearchLogsArgs,
}


def fingerprint(spec):
    args = TOOL_ARGS[spec["name"]].model_validate(spec["args"]).model_dump(mode="json")
    raw = json.dumps([spec["name"], args], sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def select_tools(tools, template_no, successes, now, remaining):
    accepted, rejected, seen = [], {}, set()
    for spec in tools:
        name = spec["name"]
        try:
            key = fingerprint(spec)
        except (KeyError, ValidationError):
            rejected[name] = "invalid_arguments"
            continue
        if spec["args"].get("template_no", template_no) != template_no:
            rejected[name] = "wrong_template"
        elif key in seen:
            rejected[name] = "duplicate_in_batch"
        elif key in successes and now - successes[key] < WINDOW_SECONDS:
            rejected[name] = "recent_success"
        else:
            seen.add(key)
            accepted.append({"name": name, "args": spec["args"]})
            if len(accepted) == remaining:
                break
    return accepted, rejected
