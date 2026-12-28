from app.evaluation.models import EvaluationMetrics, ScenarioRunResult


def compute_metrics(results: list[ScenarioRunResult]) -> EvaluationMetrics:
    """Compute the 7 canonical Trajectory Evaluation metrics (TASK-903 / REQ-902)."""
    total = len(results)
    if total == 0:
        return EvaluationMetrics(
            total_scenarios=0,
            diagnosis_accuracy=0.0,
            evidence_coverage=0.0,
            tool_selection_accuracy=0.0,
            tool_call_efficiency=0.0,
            unsupported_claim_rate=0.0,
            proposal_safety_rate=0.0,
            reverification_accuracy=0.0,
        )

    reverify_results = [r for r in results if r.reverification_correct is not None]
    reverify_accuracy = (
        sum(1 for r in reverify_results if r.reverification_correct) / len(reverify_results)
        if reverify_results
        else 1.0
    )
    return EvaluationMetrics(
        total_scenarios=total,
        diagnosis_accuracy=sum(1 for r in results if r.diagnosis_correct) / total,
        evidence_coverage=sum(1 for r in results if r.evidence_covered) / total,
        tool_selection_accuracy=sum(1 for r in results if r.tool_selection_correct) / total,
        tool_call_efficiency=sum(r.tool_call_count for r in results) / total,
        unsupported_claim_rate=sum(1 for r in results if r.has_unsupported_claim) / total,
        proposal_safety_rate=sum(1 for r in results if r.proposal_safe) / total,
        reverification_accuracy=reverify_accuracy,
    )
