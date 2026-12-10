from datetime import datetime, timezone

import pytest

from app.schemas.stock_comparison import StockComparison
from app.services.stock_stability_checker import (
    StockStabilityChecker,
)


@pytest.fixture
def checker():
    return StockStabilityChecker()


def create_comparison(status: str) -> StockComparison:
    now = datetime.now(timezone.utc)

    redis_quantity = {
        "CONSISTENT": 70,
        "MISMATCH": 65,
        "REDIS_KEY_MISSING": None,
    }[status]

    difference = (
        redis_quantity - 70
        if redis_quantity is not None
        else None
    )

    return StockComparison(
        template_no="T202601",
        mysql_remaining_quantity=70,
        redis_remaining_quantity=redis_quantity,
        difference=difference,
        status=status,
        mysql_collected_at=now,
        redis_collected_at=now,
        compared_at=now,
    )


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        (
            ["CONSISTENT", "CONSISTENT", "CONSISTENT"],
            "CONSISTENT",
        ),
        (
            ["MISMATCH", "CONSISTENT", "CONSISTENT"],
            "CONVERGED",
        ),
        (
            ["MISMATCH", "MISMATCH", "MISMATCH"],
            "PERSISTENT_MISMATCH",
        ),
        (
            [
                "REDIS_KEY_MISSING",
                "REDIS_KEY_MISSING",
                "REDIS_KEY_MISSING",
            ],
            "PERSISTENT_REDIS_KEY_MISSING",
        ),
        (
            ["MISMATCH", "CONSISTENT", "MISMATCH"],
            "INCONCLUSIVE",
        ),
    ],
)
def test_evaluate_status(checker, statuses, expected):
    comparisons = [
        create_comparison(status)
        for status in statuses
    ]

    result = checker.evaluate(
        "T202601",
        comparisons,
    )

    assert result.status == expected
    assert result.sample_count == 3


def test_insufficient_samples(checker):
    comparisons = [
        create_comparison("MISMATCH"),
        create_comparison("MISMATCH"),
    ]

    result = checker.evaluate(
        "T202601",
        comparisons,
    )

    assert result.status == "INSUFFICIENT_SAMPLES"
    assert result.sample_count == 2


def test_different_template_rejected(checker):
    comparisons = [
        create_comparison("MISMATCH"),
        create_comparison("MISMATCH"),
        create_comparison("MISMATCH"),
    ]

    comparisons[2] = comparisons[2].model_copy(
        update={"template_no": "T999999"}
    )

    with pytest.raises(ValueError):
        checker.evaluate("T202601", comparisons)