"""Synthetic summary replay, never used by the production graph."""
import argparse
import asyncio
import json
import secrets
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
from dotenv import dotenv_values
from pydantic import TypeAdapter, ValidationError

from app.agent.nodes.inconclusive import make_inconclusive_node, summary_format
from app.agent.nodes.plan import parse_json_response
from app.claim_knowledge import Fact
from app.evaluation.context_pair import FACTS, ROOT, state
from app.evaluation.siliconflow_pair import MODEL
from app.schemas.hypothesis import OpenCandidate

MODES = ("flash", "flash_think", "pro")
CASES = {"high": (80, 85, 85), "low": (80, 75, 75), "settled": (75, 75, 80)}
LIMIT = 1024
THINKING = 1024


def schedule():
    for offset in range(2):
        for i, case in enumerate(CASES):
            for j in range(3):
                yield case, MODES[(offset+i+j) % 3]


def estimate(mode, inputs, outputs):
    a, b = (12, 24) if mode.startswith("pro") else (2, 8)
    return (a*inputs + b*outputs)/1_000_000


async def prepare(case, *, legacy=True):
    sample = state()
    values = CASES[case]
    for detail, value in zip(sample["evidence"][0]["content"]["samples_detail"], values, strict=True):
        detail.update(redis_remaining=value, difference=value-80,
                      comparison_status="MATCH" if value == 80 else "MISMATCH")
    sample["diagnosis_result"] = sample["evidence"][0]["content"]
    sample["evidence"][-1]["content"]["redis"]["remaining_quantity"] = values[-1]
    messages = []

    class Capture:
        async def ainvoke(self, prompt):
            messages.extend(dict(role=r, content=m.content)
                            for r, m in zip(("system","user"), prompt, strict=True))
            return SimpleNamespace(content='{"hypotheses":[]}')

    facts = TypeAdapter(list[Fact]).validate_json(FACTS.read_bytes())
    context = [f.model_dump(exclude={"source", "anchor"}) for f in facts]
    await make_inconclusive_node(Capture(), max_tool_calls=6, claim_facts=context, legacy_view=legacy)(sample)
    refs = {o["evidence_id"] for o in json.loads(messages[1]["content"])["observations"]}
    if len(refs) != 4:
        raise ValueError("Incomplete fixture")
    return messages, refs


def validate(raw, refs):
    if not isinstance(raw, dict) or set(raw) != {"hypotheses"} or not isinstance(raw["hypotheses"], list):
        return [], ["invalid_envelope"]
    kept, reasons = [], []
    for h in raw["hypotheses"][:3]:
        try:
            obj = OpenCandidate.model_validate(h)
        except ValidationError as exc:
            for error in exc.errors(include_input=False):
                field = error["loc"][0] if error["loc"] else "candidate"
                reasons.append(f"{field if field in OpenCandidate.model_fields else 'candidate'}:{error['type']}")
            continue
        if not set(obj.supporting_evidence_ids + obj.opposing_evidence_ids) <= refs:
            reasons.append("invalid_reference")
        elif any(item["description"] == obj.description for item in kept):
            reasons.append("duplicate")
        else:
            kept.append(obj.model_dump())
    return kept, reasons


async def run(out, key, *, groups=None, transform=None, current=False, structured=False):
    fixtures = {case: await prepare(case, legacy=not current) for case in CASES}
    out.mkdir(parents=True, exist_ok=False)
    rows, cards = [], []
    spent = 0
    async with httpx.AsyncClient(timeout=55, follow_redirects=False) as client:
        trials = [(c,"flash",g) for c,g in groups] if groups else [(c,m,None) for c,m in schedule()]
        for case, mode, group in trials:
            reserve = estimate(mode, 2000 if group else 1500, LIMIT + (THINKING if mode == "flash_think" else 0))
            if spent + reserve > (0.30 if group else 0.44):
                break
            messages, refs = fixtures[case]
            model = "deepseek-ai/DeepSeek-V4-Pro" if mode == "pro" else MODEL
            row = dict(id=secrets.token_hex(4), case=case, mode=mode, model=model, cost=reserve)
            if group:
                messages = transform(messages, group) if transform else messages
                row["group"] = group
            start = time.perf_counter()
            kept = []
            try:
                response = await client.post("https://api.siliconflow.cn/v1/chat/completions",
                    headers={"Authorization":"Bearer "+key},
                    json=dict(model=model, messages=messages, temperature=0, enable_thinking=mode=="flash_think",
                              max_tokens=LIMIT, stream=False,
                              **({"response_format": summary_format(refs, 3)} if structured else {}),
                              **({"thinking_budget": THINKING} if mode=="flash_think" else {})))
                row["http"] = response.status_code
                response.raise_for_status()
                data = response.json()
                usage, choice = data["usage"], data["choices"][0]
                a, b = usage["prompt_tokens"], usage["completion_tokens"]
                row.update(inputs=a, outputs=b, cost=estimate(mode, a, b),
                           reasoning_seen=bool(choice["message"].get("reasoning_content")),
                           finish=choice.get("finish_reason"))
                raw = parse_json_response(SimpleNamespace(content=choice["message"]["content"]))
                kept, reasons = validate(raw, refs)
                if current and isinstance(raw, dict) and isinstance(raw.get("hypotheses"), list):
                    candidates = raw["hypotheses"][:3]
                    strict = [h for h in candidates if isinstance(h, dict)
                              and set(h) <= set(OpenCandidate.model_fields)]
                    row["strict_count"] = len(validate({"hypotheses": strict}, refs)[0])
                    row["display_fields"] = sorted({k for h in candidates if isinstance(h, dict)
                                                    for k in h if k in {"title", "summary", "reason", "explanation"}})
                row.update(reasons=reasons, status="accepted" if kept else "rejected" if reasons else "abstained")
            except Exception as exc:
                row["status"] = type(exc).__name__
            row.update(seconds=round(time.perf_counter()-start, 3), count=len(kept))
            spent += row["cost"]
            rows.append(row)
            cards.append(dict(id=row["id"], case=case, hypotheses=kept))
            (out/"key.json").write_text(json.dumps(rows, indent=2), encoding="utf8")
            (out/"blind.json").write_text(json.dumps(sorted(cards,key=lambda c:c["id"]),
                                                    ensure_ascii=False,indent=2), encoding="utf8")
            print(len(rows), mode, row["status"], row["seconds"], row.get("http"), flush=True)
            if row.get("http") != 200:
                break
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", type=Path, required=True)
    parser.add_argument("--current", action="store_true")
    parser.add_argument("--structured", action="store_true")
    args = parser.parse_args()
    if args.structured and not args.current:
        parser.error("--structured requires --current")
    secret = (dotenv_values(ROOT/"invariant-ops/.env", interpolate=False).get("SILICONFLOW_API_KEY") or "").strip()
    if not secret:
        parser.error("Missing key")
    if args.current:
        jobs = [(case, "structured" if args.structured else "current") for _ in range(2) for case in CASES]
        raise SystemExit(int(len(asyncio.run(run(args.live, secret, groups=jobs, current=True, structured=args.structured))) != len(jobs)))
    raise SystemExit(int(len(asyncio.run(run(args.live, secret))) != 18))
