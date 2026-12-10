from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from app.schemas.stock import (
    MySQLStockSnapshot,
    RedisStockSnapshot,
    StockSnapshot,
)
from app.services.stock_comparison_service import (
    StockComparisonService,
)
from app.services.stock_diagnosis_service import (
    StockDiagnosisService,
)
from app.services.stock_stability_checker import (
    StockStabilityChecker,
)


def create_snapshot(
    mysql_remaining: int = 70,
    redis_remaining: int | None = 70,
) -> StockSnapshot:
    now = datetime.now(timezone.utc)

    return StockSnapshot(
        template_no="T202601",
        mysql=MySQLStockSnapshot(
            template_id=1,
            total_quantity=100,
            issued_quantity=100 - mysql_remaining,
            remaining_quantity=mysql_remaining,
            status=1,
        ),
        redis=RedisStockSnapshot(
            key="coupon:stock:1",
            remaining_quantity=redis_remaining,
            ttl=-1 if redis_remaining is not None else -2,
        ),
        mysql_collected_at=now,
        redis_collected_at=now,
    )


@pytest.fixture
def create_service():
    def _create_service(
        snapshot_service,
        sample_count=3,
        sample_interval_seconds=0,
    ):
        return StockDiagnosisService(
            snapshot_service=snapshot_service,
            comparison_service=StockComparisonService(),
            stability_checker=StockStabilityChecker(),
            sample_count=sample_count,
            sample_interval_seconds=sample_interval_seconds,
        )

    return _create_service


@pytest.mark.asyncio
async def test_diagnosis_completed(create_service):
    """测试正常完成库存诊断。"""

    snapshot_service = AsyncMock()
    snapshot_service.collect.return_value = create_snapshot()

    service = create_service(snapshot_service)

    result = await service.diagnose("T202601")

    assert result.status == "COMPLETED"
    assert result.sample_count == 3
    assert result.requested_sample_count == 3

    assert result.stability is not None
    assert result.stability.status == "CONSISTENT"

    assert len(result.comparisons) == 3

    snapshot_service.collect.assert_awaited_with("T202601")
    assert snapshot_service.collect.await_count == 3


@pytest.mark.asyncio
async def test_diagnosis_persistent_mismatch(create_service):
    """测试连续采样发现持续库存差异。"""

    snapshot_service = AsyncMock()
    snapshot_service.collect.return_value = create_snapshot(
        mysql_remaining=70,
        redis_remaining=65,
    )

    service = create_service(snapshot_service)

    result = await service.diagnose("T202601")

    assert result.status == "COMPLETED"
    assert result.stability.status == "PERSISTENT_MISMATCH"
    assert result.stability.mismatch_count == 3


@pytest.mark.asyncio
async def test_diagnosis_template_not_found(create_service):
    """测试目标模板不存在。"""

    snapshot_service = AsyncMock()
    snapshot_service.collect.return_value = None

    service = create_service(snapshot_service)

    result = await service.diagnose("T999999")

    assert result.status == "TEMPLATE_NOT_FOUND"
    assert result.sample_count == 0
    assert result.stability is None

    snapshot_service.collect.assert_awaited_once_with(
        "T999999"
    )


@pytest.mark.asyncio
async def test_diagnosis_failed_with_partial_results(create_service):
    """测试诊断中途发生异常，保留已经完成的采样结果。"""

    snapshot_service = AsyncMock()

    snapshot_service.collect.side_effect = [
        create_snapshot(),
        RuntimeError("Redis connection failed"),
    ]

    service = create_service(snapshot_service)

    result = await service.diagnose("T202601")

    assert result.status == "FAILED"
    assert result.sample_count == 1
    assert len(result.comparisons) == 1

    assert result.error_type == "RuntimeError"
    assert result.error_message is not None


def test_invalid_sample_count(create_service):
    """测试采样次数不能低于稳定性判断要求。"""

    snapshot_service = AsyncMock()

    with pytest.raises(ValueError):
        create_service(
            snapshot_service,
            sample_count=2,
        )


def test_invalid_sample_interval(create_service):
    """测试采样间隔不能为负数。"""

    snapshot_service = AsyncMock()

    with pytest.raises(ValueError):
        create_service(
            snapshot_service,
            sample_interval_seconds=-1,
        )


@pytest.mark.asyncio
async def test_sampling_interval(create_service, monkeypatch):
    """测试采样之间按照配置等待。"""

    snapshot_service = AsyncMock()
    snapshot_service.collect.return_value = create_snapshot()

    sleep_mock = AsyncMock()

    monkeypatch.setattr(
        "app.services.stock_diagnosis_service.asyncio.sleep",
        sleep_mock,
    )

    service = create_service(
        snapshot_service,
        sample_count=3,
        sample_interval_seconds=2,
    )

    result = await service.diagnose("T202601")

    assert result.status == "COMPLETED"

    # 三次采样之间只需要等待两次
    assert sleep_mock.await_count == 2

    sleep_mock.assert_any_await(2)