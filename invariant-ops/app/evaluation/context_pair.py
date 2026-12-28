"""Replay one synthetic evidence set through the existing terminal node."""
import argparse
import asyncio
import hashlib
import json
import secrets
import time
from pathlib import Path

from pydantic import TypeAdapter

from app.agent.nodes.inconclusive import make_inconclusive_node
from app.agent.nodes.plan import parse_json_response
from app.claim_knowledge import Fact
from app.services.evidence_service import EvidenceService

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "docs/reports/W02-06-live/blind.json"
FACTS = ROOT / "invariant-ops/knowledge/claim.json"
TOOLS = ("verify_invariants", "audit_issuance", "audit_orders", "get_stock_snapshot")


def state():
    cards = json.loads(FIXTURE.read_text(encoding="utf8"))
    evidence = next(c["evidence"] for c in cards if c["id"] == "44466e8847")
    items = []
    for n, tool in enumerate(TOOLS, 1):
        item, _ = EvidenceService.create_from_tool_output(
            diagnosis_id="pair", trace_id="trial", template_no="T900001", tool_name=tool,
            content=evidence[f"E{n:03}"], existing_evidence=items,
        )
        items.append(item)
    rows = [dict(item.model_dump(mode="json"), collected_at="2026-12-23T06:30:04Z") for item in items]
    return dict(diagnosis_id="pair", trace_id="trial", template_no="T900001", evidence=rows,
                diagnosis_result=evidence["E001"], diagnosis_plan={"started_at": time.time()})


class Recorder:
    def __init__(self, model, row):
        self.model = model
        self.row = row

    async def ainvoke(self, messages):
        body = json.loads(messages[-1].content)
        data = json.dumps(body["observations"], sort_keys=True).encode()
        self.row["observations_sha256"] = hashlib.sha256(data).hexdigest()
        if len(body["observations"]) != 4 or ("claim_flow" in body) != (self.row["group"] == "B"):
            raise ValueError("Unexpected inputs")
        try:
            response = await self.model.ainvoke(messages, max_retries=1)
            usage = response.usage_metadata or {}
            self.row.update(tokens=usage.get("total_tokens"), input_tokens=usage.get("input_tokens"),
                            output_tokens=usage.get("output_tokens"))
            raw = parse_json_response(response)
            self.row["status"] = "abstained" if raw == {"hypotheses": []} else "rejected"
            return response
        except asyncio.CancelledError:
            self.row["status"] = "TimeoutError"
            raise
        except Exception as exc:
            self.row["status"] = type(exc).__name__
            raise


async def run_pairs(model, out):
    facts = TypeAdapter(list[Fact]).validate_json(FACTS.read_bytes())
    context = [f.model_dump(exclude={"source", "anchor"}) for f in facts]
    rows, cards = [], []
    for index, group in enumerate("ABBAABBA"):
        row = dict(id=secrets.token_hex(5), pair=index//2+1, group=group, tokens=None, status="skipped")
        node = make_inconclusive_node(Recorder(model, row), max_tool_calls=6,
                                      claim_facts=context if group == "B" else None)
        sample = state()
        start = time.perf_counter()
        result = await node(sample)
        row["seconds"] = round(time.perf_counter()-start, 3)
        if result["hypotheses"]:
            row["status"] = "accepted"
        row["count"] = len(result["hypotheses"])
        cards.append(dict(id=row["id"], hypotheses=result["hypotheses"]))
        rows.append(row)
        if row["status"] == "HTTPStatusError":
            break
    secrets.SystemRandom().shuffle(cards)
    for name, data in [("blind", cards), ("key", rows)]:
        with (out / f"{name}.json").open("x", encoding="utf8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
    return rows


if __name__ == "__main__":
    from app.config import settings
    from app.llm.factory import create_chat_model

    parser = argparse.ArgumentParser()
    parser.add_argument("--live", required=True, type=Path)
    args = parser.parse_args()
    if settings.llm_provider != "gemini":
        parser.error("This replay expects Gemini")
    args.live.mkdir(parents=True, exist_ok=False)
    results = asyncio.run(run_pairs(create_chat_model(settings), args.live))
    print([r["status"] for r in results])
