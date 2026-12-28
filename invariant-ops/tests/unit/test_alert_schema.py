from app.schemas.alert import AlertWebhookRequest


def test_alert_webhook_accepts_order_redeem_failed():
    payload = AlertWebhookRequest(
        source="ORDER_SERVICE",
        anomaly_type="ORDER_REDEEM_FAILED",
        template_no="T202601",
        severity="CRITICAL",
        message="订单[O123]支付核销优惠券失败",
        metadata={"orderNo": "O123", "couponNo": "C1001", "couponRows": 0},
    )

    assert payload.source == "ORDER_SERVICE"
    assert payload.anomaly_type == "ORDER_REDEEM_FAILED"
    assert payload.severity == "CRITICAL"
    assert payload.template_no == "T202601"
