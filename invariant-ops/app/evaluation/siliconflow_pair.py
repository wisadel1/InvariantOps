"""Bounded SiliconFlow replay; independent of the production LLM settings."""
import argparse
import asyncio
from pathlib import Path
from types import SimpleNamespace

import httpx
from dotenv import dotenv_values

from app.evaluation.context_pair import ROOT, run_pairs

MODEL = "deepseek-ai/DeepSeek-V4.1-Flash"


class SiliconFlow:
    def __init__(self, client, key):
        self.client = client
        self.key = key
        self.status = None

    async def ainvoke(self, messages, *, max_retries):
        response = await self.client.post(
            "https://api.siliconflow.cn/v1/chat/completions",
            headers={"Authorization": "Bearer " + self.key},
            json={"model": MODEL, "temperature": 0, "max_tokens": 1536,
                  "enable_thinking": False, "stream": False,
                  "messages": [{"role": role, "content": msg.content}
                               for role, msg in zip(("system", "user"), messages, strict=True)]},
        )
        self.status = response.status_code
        response.raise_for_status()
        data = response.json()
        usage = data.get("usage") or {}
        return SimpleNamespace(
            content=data["choices"][0]["message"]["content"],
            usage_metadata={"input_tokens": usage.get("prompt_tokens"),
                            "output_tokens": usage.get("completion_tokens"),
                            "total_tokens": usage.get("total_tokens")},
        )


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", type=Path, required=True)
    args = parser.parse_args()
    key = (dotenv_values(ROOT / "invariant-ops/.env", interpolate=False).get("SILICONFLOW_API_KEY") or "").strip()
    if not key:
        parser.error("Missing SILICONFLOW_API_KEY")
    args.live.mkdir(parents=True, exist_ok=False)
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        model = SiliconFlow(client, key)
        rows = await run_pairs(model, args.live)
        print(MODEL, model.status, [r["status"] for r in rows])
        return int(len(rows) != 8 or any(r["status"] not in ("accepted", "abstained") for r in rows))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
