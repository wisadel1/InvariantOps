"""Isolated read-only graph rehearsal. Only --live contacts SiliconFlow."""
import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx
from dotenv import dotenv_values
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_openai import ChatOpenAI
from pydantic import TypeAdapter

from app.agent.graph import build_diagnosis_graph
from app.claim_knowledge import Fact
from app.clients.campus_coupon import CampusCouponClient
from app.clients.campus_coupon.schemas import (
    InvariantVerificationDTO, IssuanceAuditDTO, OrderAuditDTO, StockSnapshotDTO,
)
from app.evaluation.context_pair import FACTS, ROOT, state
from app.evaluation.siliconflow_pair import MODEL
from app.harness.registry import ToolRegistry
from app.harness.runner import HarnessRunner
from app.invariants.registry import create_default_invariant_registry
from app.services.diagnosis_service import DiagnosisService
from app.tools.http_register import register_http_diagnosis_tools


class Record(BaseCallbackHandler):
    def __init__(self, events):
        self.events = events

    def on_llm_end(self, response, **kwargs):
        msg = response.generations[0][0].message
        try:
            data = json.loads(msg.content)
        except (ValueError, TypeError):
            data = None
        self.events.append(dict(model_output=data, usage=msg.usage_metadata))

    def on_llm_error(self, error, **kwargs):
        self.events.append(dict(model_error=type(error).__name__))


async def run(live, explicit=False, steps=3):
    request_text = ("排查 T900001 库存不一致。若缺库存快照，请立即在 next_tools 中调用 get_stock_snapshot；"
                    "取得快照后，若缺发券明细审计，请调用 audit_issuance。只依据已有结果总结。"
                    if explicit else "排查 T900001 库存不一致，先确定差值方向，再核查发券明细。")
    events = []
    fixture = state()
    paths = ("invariants/verify", "audit/issuance", "audit/orders", "stock")
    schemas = (InvariantVerificationDTO, IssuanceAuditDTO, OrderAuditDTO, StockSnapshotDTO)
    replies = {
        f"/api/agent/{path}/T900001": schema.model_validate(row["content"]).model_dump(
            mode="json", by_alias=True)
        for path, schema, row in zip(paths, schemas, fixture["evidence"], strict=True)
    }
    replies["/api/agent/logs"] = {
        "traceId": "trial", "from": "2026-12-23T06:00:00Z", "to": "2026-12-23T06:31:00Z",
        "total": 0, "logs": [], "hasMore": False, "truncated": False,
    }

    def handler(request):
        path = request.url.path
        events.append(dict(method=request.method, path=path, params=dict(request.url.params)))
        if request.method != "GET" or path not in replies:
            return httpx.Response(403)
        return httpx.Response(200, json=replies[path])

    if live:
        key = dotenv_values(ROOT / "invariant-ops/.env", interpolate=False)["SILICONFLOW_API_KEY"]
        if not key:
            raise ValueError("Missing key")
        model = ChatOpenAI(model=MODEL, api_key=key, base_url="https://api.siliconflow.cn/v1",
                           temperature=0, max_tokens=1024, max_retries=0, timeout=18,
                           extra_body={"enable_thinking": False}, callbacks=[Record(events)])
    else:
        model = FakeListChatModel(responses=[
            json.dumps({"next_tools": [{"name": name, "args": {"template_no": "T900001"}}]})
            for name in ("get_stock_snapshot", "audit_issuance")
        ] + ['{"hypotheses":[]}'], callbacks=[Record(events)])
    facts = TypeAdapter(list[Fact]).validate_json(FACTS.read_bytes())
    start = time.monotonic()
    async with CampusCouponClient("http://java.test", "synthetic", transport=httpx.MockTransport(handler),
                                  retry_delays=()) as client:
        registry = ToolRegistry()
        register_http_diagnosis_tools(registry, client, create_default_invariant_registry())
        graph = build_diagnosis_graph(
            harness_runner=HarnessRunner(registry), chat_model=model, max_tool_calls=4,
            claim_facts=[f.model_dump(exclude={"source", "anchor"}) for f in facts])
        result = await DiagnosisService(graph).start_diagnosis(
            user_request=request_text,
            template_no="T900001", trace_id="trial", diagnosis_id="diag_w0219", max_steps=steps)
    return dict(live=live, request=request_text, max_steps=steps, seconds=round(time.monotonic()-start, 3), events=events,
                **{key: result.get(key) for key in (
                    "step_count", "diagnosis_plan", "execution_trace", "evidence", "hypotheses",
                    "final_status", "error_message", "final_report")})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--explicit", action="store_true")
    parser.add_argument("--steps", type=int, choices=(2, 3), default=3)
    args = parser.parse_args()
    with args.out.open("x", encoding="utf8") as out:
        record = asyncio.run(run(args.live, args.explicit, args.steps))
        json.dump(record, out, ensure_ascii=False, indent=2)
    print(record["final_status"], record["seconds"], bool(record["final_report"]))
    print([(t["tool_name"], t["status"]) for t in record["execution_trace"]])
