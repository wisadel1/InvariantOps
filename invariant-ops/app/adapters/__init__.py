"""LEGACY direct DB/Redis adapters (deprecated for V1 runtime).

V1 runtime enforces minimal privilege via Java HTTP Agent API (CampusCouponClient)
and holds ZERO business MySQL or Redis credentials (ADR-005 / ADR-006 / NFR-001).
Retained solely for archived legacy unit tests (test_mysql.py / test_redis.py).
"""
