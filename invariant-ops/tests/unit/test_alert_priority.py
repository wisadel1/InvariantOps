import asyncio
from unittest.mock import AsyncMock

import pytest

from app.schemas.alert import AlertWebhookRequest
from app.services.alert_incident_service import AlertIncidentService
from app.services.incident_store import SQLiteIncidentStore


def alert(level="HIGH", anomaly="STOCK_DRIFT"):
    return AlertWebhookRequest(source="RECONCILE_TASK", template_no="T1",
                               severity=level, anomaly_type=anomaly, message="test")


def test_missing_stock_contract():
    assert alert(anomaly="REDIS_STOCK_MISSING").severity == "HIGH"


@pytest.fixture(params=["memory", "sqlite"])
def service(request, tmp_path):
    store = SQLiteIncidentStore(str(tmp_path / "test.db")) if request.param == "sqlite" else None
    try:
        yield AlertIncidentService(None, store=store, diagnosis_service=AsyncMock())
    finally:
        if store:
            store.close()


@pytest.mark.asyncio
async def test_upgrade_after_completion(service):
    service.diagnosis_service.start_diagnosis.return_value = {}
    high = await service.handle_alert(alert())
    critical = await service.handle_alert(alert("CRITICAL"))
    assert critical.incident_id != high.incident_id
    assert (await service.handle_alert(alert())).incident_id == critical.incident_id


@pytest.mark.asyncio
async def test_upgrade_during_diagnosis(service):
    entered, release = asyncio.Event(), asyncio.Event()

    async def diagnose(**kwargs):
        if kwargs["trace_id"] == "slow":
            entered.set()
            await release.wait()
        return {}

    service.diagnosis_service.start_diagnosis.side_effect = diagnose
    slow = asyncio.create_task(service.handle_alert(alert(), trace_id="slow"))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        pending, = service.list_incidents().items
        assert pending.status == "DIAGNOSING" and pending.verification is None
        assert service.get_incident(pending.incident_id) == pending
        critical = await asyncio.wait_for(service.handle_alert(alert("CRITICAL")), 2)
        assert critical.alert.severity == "CRITICAL"
    finally:
        release.set()
        done = await slow
    assert done.incident_id == pending.incident_id and done.created_at == pending.created_at
    assert service.list_incidents().total == 2
    repeat = await service.handle_alert(alert("CRITICAL"))
    assert repeat.deduplicated and repeat.incident_id == critical.incident_id
    assert service.diagnosis_service.start_diagnosis.await_count == 2


@pytest.mark.asyncio
async def test_cancelled_diagnosis_allows_retry(service):
    start = service.diagnosis_service.start_diagnosis
    start.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await service.handle_alert(alert("CRITICAL"))
    failed, = service.list_incidents().items
    assert failed.status == "VERIFY_FAILED"
    start.side_effect = None
    start.return_value = {}
    assert not (await service.handle_alert(alert("CRITICAL"))).deduplicated


@pytest.mark.asyncio
async def test_restart_with_unfinished_record(tmp_path):
    from datetime import datetime, timezone
    from app.schemas.alert import IncidentRecord

    path = str(tmp_path / "restart.db")
    store = SQLiteIncidentStore(path)
    store.save(IncidentRecord(incident_id="old", alert=alert(), status="DIAGNOSING",
                              created_at=datetime.now(timezone.utc)))
    store.close()
    store = SQLiteIncidentStore(path)
    try:
        service = AlertIncidentService(None, store=store, diagnosis_service=AsyncMock())
        service.diagnosis_service.start_diagnosis.return_value = {}
        result = await service.handle_alert(alert())
        assert not result.deduplicated and result.incident_id != "old"
        assert service.get_incident("old").status == "DIAGNOSING"
    finally:
        store.close()
