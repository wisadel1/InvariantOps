"""W02-14. Change summary inputs only, leaving stored observations untouched."""
import argparse
import asyncio
import json
from pathlib import Path

from dotenv import dotenv_values
from app.evaluation.context_pair import ROOT
from app.evaluation.direction import CASES, run

from app.agent.stock_context import DEFINITIONS, name_flow, named_facts


def variant(messages, group):
    if group == "A":
        return messages
    if group not in ("B","C","D"):
        raise ValueError("Unknown trial")
    body = json.loads(messages[1]["content"])
    for obs in body["observations"]:
        obs["facts"] = named_facts(obs["evidence_type"], obs["facts"])
    name_flow(body)
    if group in ("C","D"):
        body["definitions"] = DEFINITIONS
    if group == "D":
        snap = next(o["facts"] for o in body["observations"] if o["evidence_type"]=="STOCK_SNAPSHOT")
        gap = snap["redis_remaining_stock"] - snap["db_remaining_by_issued_rows"]
        if gap != snap["redis_minus_db_remaining"]:
            raise ValueError("Inconsistent snapshot")
        impact = {f["event"]:f["delta_redis_remaining"]-f["delta_db_remaining"]
                  for f in body["claim_flow"]["facts"] if isinstance(f["delta_redis_remaining"],int)
                  and isinstance(f["delta_db_remaining"],int)}
        body["direction_check"] = {
            "redis_minus_db_remaining":gap, "step_delta_of_gap":impact,
            "assumption":"假设初始一致，仅考虑正常预扣后尚未提交且未回补的请求，无并发其他变化。",
            "compatible_with_pending_reservations_alone":gap*impact["reserve"]>0,
            "limit":"仅核对当前净差方向，不能证明事件发生或排除历史波动和多因素抵消。",
        }
    return [messages[0], dict(messages[1],content=json.dumps(body,ensure_ascii=False))]


def jobs():
    return [(case,"ABCD"[(i+j+2*repeat)%4]) for repeat in range(2)
            for i,case in enumerate(CASES) for j in range(4)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live",type=Path,required=True)
    args = parser.parse_args()
    key = (dotenv_values(ROOT/"invariant-ops/.env",interpolate=False).get("SILICONFLOW_API_KEY") or "").strip()
    if not key:
        parser.error("Missing key")
    results = asyncio.run(run(args.live,key,groups=jobs(),transform=variant))
    raise SystemExit(int(len(results)!=len(jobs())))
