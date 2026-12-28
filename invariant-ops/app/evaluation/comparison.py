"""Read-only first-diagnosis pilot. Model calls require explicit --live."""
import argparse
import asyncio
import json
import secrets
import time
from pathlib import Path
from types import SimpleNamespace

import httpx

from app.agent.nodes.collect import make_collect_evidence_node
from app.agent.nodes.inconclusive import make_inconclusive_node, mark_inconclusive_node
from app.agent.nodes.plan import make_plan_investigation_node, parse_plan_response
from app.agent.routing import route_after_analyze
from app.evaluation.datasets.coupon_scenarios import (
    _empty_issuance_audit, _empty_order_audit, build_coupon_scenarios,
)
from app.evaluation.evaluator import (
    CampusCouponClient, HarnessRunner, ToolRegistry, _ScenarioFakeJava,
    create_default_invariant_registry, register_http_diagnosis_tools,
)


def cases():
    healthy, leak = build_coupon_scenarios()[:2]
    for name, base, values in [
        ("healthy", healthy, [80]*3), ("leak", leak, [75]*3),
        ("stale_restore", healthy, [80, 85, 85]),
    ]:
        spec = base.model_copy(deep=True)
        spec.reverify_payload = None
        spec.template_no = "T900001"
        spec.issuance_audit_payload = _empty_issuance_audit(spec.template_no)
        spec.order_audit_payload = _empty_order_audit(spec.template_no)
        payload = spec.initial_verify_payload
        payload.update(templateNo=spec.template_no, verificationId="v1", traceId="trial")
        sample = payload["samplesDetail"][0]
        payload["samplesDetail"] = [
            dict(sample, sampleIndex=i, redisRemaining=n, difference=n-80,
                 collectedAt=f"2026-12-23T06:30:0{i}Z", comparisonStatus="MATCH" if n == 80 else "MISMATCH")
            for i, n in enumerate(values, 1)
        ]
        if name == "stale_restore":
            payload.update(overallStatus="INCONCLUSIVE", rootCauseCodes=["SAMPLING_INCONCLUSIVE"])
            payload["stability"].update(status="INCONCLUSIVE", mismatchCount=2)
        yield name, spec


def scripted(prompt):
    facts = prompt["memory"]["evidence"]
    kinds = {e["evidence_type"]: e for e in facts}
    if "INVARIANT_RESULT" not in kinds:
        tool = "verify_invariants"
    elif "STOCK_SNAPSHOT" not in kinds:
        tool = "get_stock_snapshot"
    else:
        return {"next_tools": [], "hypothesis": {
            "category": "OTHER", "description": "库存缓存可能被旧值覆盖",
            "supporting_evidence_ids": [kinds["STOCK_SNAPSHOT"]["evidence_id"]],
            "missing_evidence": ["缓存写入时序"],
        }}
    return {"next_tools": [{"name": tool, "args": {"template_no": prompt["template_no"]}}]}


class Meter:
    def __init__(self, model):
        self.model = model
        self.calls = 0
        self.tokens = 0 if model else None
        self.errors = []
        self.outputs = []
        self.summary_calls = 0
        self.summary_tokens = 0

    async def ainvoke(self, messages):
        self.summary_calls += 1
        if self.model is None:
            return SimpleNamespace(content='{"hypotheses":[]}')
        try:
            options = {"max_retries": 1} if type(self.model).__module__.startswith("langchain_google_genai") else {}
            response = await self.model.ainvoke(messages, **options)
            self.summary_tokens = (response.usage_metadata or {}).get("total_tokens")
            return response
        except (Exception, asyncio.CancelledError) as exc:
            self.summary_tokens = None
            self.errors.append(type(exc).__name__)
            raise

    def invoke(self, messages):
        self.calls += 1
        if self.model is None:
            return SimpleNamespace(content=json.dumps(scripted(json.loads(messages[-1].content))))
        try:
            response = self.model.invoke(messages)
            usage = (response.usage_metadata or {}).get("total_tokens")
            self.tokens = self.tokens + usage if self.tokens is not None and usage is not None else None
            parsed = parse_plan_response(response)
            self.outputs.append({"hypothesis_type": type(parsed.get("hypothesis")).__name__,
                                 "actions": len(parsed["next_tools"])})
            return response
        except Exception as exc:
            self.errors.append(type(exc).__name__)
            self.tokens = None
            raise


async def trial(name, spec, group, model):
    fake = _ScenarioFakeJava(spec)
    def handle(req):
        assert req.method == "GET"
        if req.url.path.startswith("/api/agent/stock/"):
            stock = spec.initial_verify_payload["samplesDetail"][-1]["redisRemaining"]
            return httpx.Response(200, json={
                "templateNo": spec.template_no, "templateId": 1, "templateStatus": 1,
                "mysql": dict(totalQuantity=100, issuedQuantity=20, dbCounterRemaining=80,
                              actualIssuedCount=20, actualRemaining=80),
                "redis": dict(key="coupon:stock:1", status="PRESENT", remainingQuantity=stock),
                "collectedAt": "2026-12-23T06:30:04Z",
            })
        return fake.handler(req)

    meter = Meter(model)
    state = dict(template_no=spec.template_no, trace_id="trial", diagnosis_id=secrets.token_hex(8),
                 max_steps=4, user_request="排查库存差异，先取得确定性验证结果。若未决，请调查并报告有依据的可能原因。")
    plan = make_plan_investigation_node(None if group == "A" else meter,
                                       max_tool_calls=6, verify_first=group == "C")
    state["diagnosis_plan"] = {"started_at": time.time()}
    started = time.perf_counter()
    async with CampusCouponClient("http://java.test", "synthetic", transport=httpx.MockTransport(handle)) as client:
        registry = ToolRegistry()
        register_http_diagnosis_tools(registry, client, create_default_invariant_registry())
        collect = make_collect_evidence_node(HarnessRunner(registry), max_tool_calls=6)
        for _ in range(4):
            state.update(plan(state))
            if meter.errors:
                break
            state.update(await collect(state))
            if route_after_analyze(state) != "plan_investigation":
                break
    result = state.get("diagnosis_result") or {}
    verdict = result.get("overall_status", "NO_RESULT")
    candidates = mark_inconclusive_node(state)["hypotheses"] if verdict == "INCONCLUSIVE" else []
    before = len(candidates)
    summary_start = time.perf_counter()
    if group == "C" and verdict == "INCONCLUSIVE" and not meter.errors:
        candidates = (await make_inconclusive_node(meter, max_tool_calls=6)(state))["hypotheses"]
    trace = state.get("execution_trace", [])
    row = dict(id=secrets.token_hex(5), group=group, case=name, held_out=name=="stale_restore",
               mode="live" if model else "script", model_calls=meter.calls, tokens=meter.tokens,
               summary_calls=meter.summary_calls, summary_tokens=meter.summary_tokens,
               summary_seconds=round(time.perf_counter()-summary_start, 3),
               before=before, after=len(candidates),
               errors=meter.errors, outputs=meter.outputs, verdict=verdict,
               expected=spec.initial_verify_payload["overallStatus"],
               tools=[t["tool_name"] for t in trace], failed=sum(t["status"]!="SUCCESS" for t in trace),
               seconds=round(time.perf_counter()-started, 3))
    evidence = {e["evidence_id"]: e["content"] for e in state.get("evidence", [])}
    return row, dict(id=row["id"], evidence=evidence, hypotheses=candidates)


async def compare(out, model=None):
    out.mkdir(parents=True, exist_ok=True)
    rows, cards = [], []
    for name, spec in cases():
        for group in "ABC":
            row, card = await trial(name, spec, group, model)
            rows.append(row)
            if row["held_out"]:
                cards.append(card)
            if row["errors"]:
                break
        if row["errors"]:
            break
    secrets.SystemRandom().shuffle(cards)
    for filename, data in [("key.json", rows), ("blind.json", cards)]:
        (out / filename).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("Choose a new output directory")
    model = None
    if args.live:
        from app.config import settings
        from app.llm.factory import create_chat_model
        model = create_chat_model(settings)
        model.max_retries = 0
    results = asyncio.run(compare(args.out, model))
    print(json.dumps(results))
    raise SystemExit(int(any(r["errors"] for r in results)))
