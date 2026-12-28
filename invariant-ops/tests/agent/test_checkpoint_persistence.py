import httpx
import pytest

from app.agent.checkpointer import SqliteCheckpointerManager
from app.agent.graph import build_diagnosis_graph
from app.clients.campus_coupon import CampusCouponClient
from app.harness.registry import ToolRegistry
from app.harness.runner import HarnessRunner
from app.invariants.registry import create_default_invariant_registry
from app.tools.http_register import register_http_diagnosis_tools
from tests.agent.test_diagnosis_graph import _verify_json


@pytest.mark.asyncio
async def test_sqlite_checkpoint_persists_across_reopen_without_secret_leak(tmp_path):
    db_file = tmp_path / "checkpoints.db"
    secret_key = "SUPER_SECRET_KEY_MUST_NOT_BE_CHECKPOINTED"

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_verify_json("T202601", "PASS", [], 80))

    async with CampusCouponClient(
        "http://java.test:8080",
        secret_key,
        transport=httpx.MockTransport(handler),
        retry_delays=(0.0,),
    ) as client:
        registry = ToolRegistry()
        register_http_diagnosis_tools(registry, client, create_default_invariant_registry())
        runner = HarnessRunner(registry)

        # First session: write checkpoint and close cleanly
        async with SqliteCheckpointerManager(db_file) as saver1:
            graph1 = build_diagnosis_graph(harness_runner=runner, checkpointer=saver1)
            await graph1.ainvoke(
                {
                    "diagnosis_id": "diag_ckpt_01",
                    "trace_id": "tr-ckpt-01",
                    "template_no": "T202601",
                    "user_request": "check T202601",
                    "step_count": 0,
                    "max_steps": 4,
                    "budget_exhausted": False,
                    "evidence": [],
                    "reverify_evidence": [],
                    "hypotheses": [],
                    "execution_trace": [],
                },
                config={"configurable": {"thread_id": "diag_ckpt_01"}},
            )

        # Second session: reopen same SQLite file and verify state restored identically
        async with SqliteCheckpointerManager(db_file) as saver2:
            graph2 = build_diagnosis_graph(harness_runner=runner, checkpointer=saver2)
            snapshot = await graph2.aget_state(config={"configurable": {"thread_id": "diag_ckpt_01"}})
            assert snapshot.values["diagnosis_id"] == "diag_ckpt_01"
            assert snapshot.values["final_status"] == "HEALTHY"
            assert snapshot.values["evidence"][0]["evidence_id"] == "E001"

    # Verify disk SQLite file does NOT contain plaintext API key
    raw_bytes = db_file.read_bytes()
    assert secret_key.encode("utf-8") not in raw_bytes
