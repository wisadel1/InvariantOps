"""Release-bound claim facts. No Git or source access in the service."""
from hashlib import sha256
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    event: Literal["reserve", "publish", "consume_commit", "sync_commit", "compensate",
                   "stock_reset", "stock_adjust", "review", "duplicate"]
    redis: Literal[-1, 0, 1, "variable"]
    actual: Literal[-1, 0, 1, "variable"]
    evidence: Literal["none", "started", "completed", "failed", "unknown"]
    source: str = Field(pattern=r"^[A-Za-z_]+\.(java|lua)$")
    anchor: str = Field(min_length=3, max_length=160)


class Bundle(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    commit: str = Field(pattern=r"^[a-f0-9]{40}$")
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    facts: list[Fact] = Field(min_length=1, max_length=16)


def load_context(path, deployed, approved):
    if not path or not deployed or not approved:
        return []
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536 or sha256(raw).hexdigest() != approved:
            return []
        bundle = Bundle.model_validate_json(raw)
        if bundle.fingerprint != deployed:
            return []
        return [fact.model_dump(exclude={"source", "anchor"}) for fact in bundle.facts]
    except (OSError, ValueError, ValidationError):
        return []


def release_context():
    return load_context(os.getenv("CLAIM_FACTS_PATH"), os.getenv("JAVA_CLAIM_FINGERPRINT"),
                        os.getenv("APPROVED_CLAIM_SHA256"))


def claim_context(facts):
    return {"claim_flow": {
        "scope": "仅适用于领券。每步对 redis 库存和 actual 实际剩余量的增量。"
                 "actual=模板总量减已提交发券数。预扣后异步发送再消费提交，或同步提交，二者互斥。"
                 "duplicate仅指同券号已入库，compensate仅指授权后真正执行回补。"
                 "evidence描述可用日志类型，failed指有失败日志，不能推断本次结果。先核对差值方向。"
                 "业务事实不能证明本次事件发生，不假设存在未提供的队列。",
        "facts": facts,
    }} if facts else {}
