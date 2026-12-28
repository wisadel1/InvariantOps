import json
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage

from app.agent.nodes.inconclusive import mark_inconclusive_node
from app.agent.nodes.plan import make_plan_investigation_node
from app.services.report_service import ReportService
from app.schemas.hypothesis import Hypothesis
from test_planner_memory import logs, snapshot, state


def run_case(data, **changes):
    candidate = dict(category="OTHER", description="主从切换 SECRET",
                     supporting_evidence_ids=["E001"], opposing_evidence_ids=["E002"],
                     missing_evidence=["复制进度 SECRET"])
    candidate.update(changes)
    model = Mock()
    model.invoke.return_value = AIMessage(content=json.dumps(
        {"hypothesis": candidate, "next_tools": []}))
    data.update(make_plan_investigation_node(model)(data))
    data.update(mark_inconclusive_node(data))
    return data


def test_open_report():
    data = run_case(state(snapshot(101), snapshot(99, 2)))
    report = ReportService(redact_secrets=("SECRET",)).build_report(data)
    item, = report.hypotheses
    assert item.category == "OTHER" and item.verification_status == "UNVERIFIED"
    assert item.supporting_evidence_ids == ["E001"] and item.opposing_evidence_ids == ["E002"]
    assert item.missing_evidence == ["复制进度 ***"]
    assert "SECRET" not in report.model_dump_json()
    assert not report.confirmed_root_causes and not item.root_cause_code


@pytest.mark.parametrize("changes", [
    {"supporting_evidence_ids": []}, {"supporting_evidence_ids": ["E999"]},
    {"opposing_evidence_ids": ["E001"]}, {"supporting_evidence_ids": ["E001", "E001"]},
    {"verification_status": "SUPPORTED"}, {"root_cause_code": "FORGED"},
    {"description": "x" * 481}, {"description": "   "}, {"missing_evidence": []},
    {"missing_evidence": ["x" * 241]}, {"category": "UNKNOWN"},
    {"description": "x" * 260, "supporting_evidence_ids": ["E999"]},
])
def test_reject_invalid_claim(changes):
    assert not run_case(state(snapshot(101), snapshot(99, 2)), **changes)["hypotheses"]


@pytest.mark.parametrize("length", [240, 241, 260, 480])
def test_full_description_survives_report(length):
    suffix = "但差值方向相反，不能据此确认。"
    text = "甲" * (length-len(suffix)) + suffix
    data = run_case(state(snapshot(101), snapshot(99, 2)), description=text)
    item, = ReportService().build_report(data).hypotheses
    assert item.description == text and item.verification_status == "UNVERIFIED"


@pytest.mark.parametrize("change", [
    {"phase": "REVERIFICATION"}, {"trace_id": "other"}, {"diagnosis_id": "other"},
    {"related_entities": ["template:other"]},
])
def test_scope(change):
    assert not run_case(state({**snapshot(101), **change}, snapshot(99, 2)))["hypotheses"]


def test_memory_truncation():
    assert not run_case(state(*(snapshot(n, n) for n in range(1, 60))),
                        opposing_evidence_ids=[])["hypotheses"]


def test_old_report_and_shared_limit():
    old = Hypothesis.model_validate({"hypothesis_id": "H001", "description": "old"})
    assert old.category is None and not old.missing_evidence
    data = state(snapshot(101), snapshot(99, 2))
    data["diagnosis_plan"] = {"pending_labels": ["重复补偿", "消费延迟", "初始化错误"]}
    assert len(run_case(data)["hypotheses"]) == 3


def test_truncated_logs_and_missing_scope():
    item = dict(logs(), evidence_id="E001")
    item["content"]["truncated"] = True
    assert not run_case(state(item, snapshot(99, 2)))["hypotheses"]
    item = snapshot(101)
    item.pop("related_entities")
    assert not run_case(state(item, snapshot(99, 2)))["hypotheses"]


def test_invalid_reference_does_not_discard_valid_tool():
    model = Mock()
    tool = {"name": "audit_orders", "args": {"template_no": "T202601"}}
    model.invoke.return_value = AIMessage(content=json.dumps({
        "hypothesis": {"category": "OTHER", "description": "unknown",
                       "supporting_evidence_ids": ["E999"], "missing_evidence": ["logs"]},
        "next_tools": [tool],
    }))
    result = make_plan_investigation_node(model)(state(snapshot(99)))["diagnosis_plan"]
    assert result["next_tools"] == [tool] and not result["pending_labels"]
