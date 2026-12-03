import datetime
import logging
from unittest.mock import AsyncMock, patch
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.utils.query_preprocessor import normalize_query_text


client = TestClient(app)


def _today_bounds():
    today_str = datetime.datetime.now().strftime("%Y-%m-%d")
    return f"{today_str} 00:00:00", f"{today_str} 23:59:59"


def test_normalize_query_text_preserves_codes():
    assert normalize_query_text("Total trips on route DUB-NAH-GLH in Augest 2026") == "Total trips on route DUB-NAH-GLH in August 2026"
    assert normalize_query_text("last 10 days repot for vehical GJ27TD6497") == "last 10 days report for vehicle GJ27TD6497"
    assert normalize_query_text("Generate the July 2026 repot for all Secutrack devices") == "Generate the July 2026 report for all Secutrak devices"


@pytest.mark.parametrize(
    "query,expected_factory",
    [
        (
            "Show all currently actve tirps",
            lambda t0, t1: {
                "entity": "trip",
                "operation": "count",
                "filters": [
                    {"field": "groupId", "operator": "eq", "value": "0041"},
                    {"field": "tripStatus", "operator": "eq", "value": "active"},
                ],
                "select": [],
            },
        ),
        (
            "Display all runing tirps right now",
            lambda t0, t1: {
                "entity": "trip",
                "operation": "count",
                "filters": [
                    {"field": "groupId", "operator": "eq", "value": "0041"},
                    {"field": "tripStatus", "operator": "eq", "value": "running"},
                ],
                "select": [],
            },
        ),
        (
            "aaj mein running trips kitne running chal rahe hain?",
            lambda t0, t1: {
                "entity": "trip",
                "operation": "count",
                "filters": [
                    {"field": "groupId", "operator": "eq", "value": "0041"},
                    {"field": "tripStatus", "operator": "eq", "value": "running"},
                    {"field": "runDate", "operator": "gte", "value": t0},
                    {"field": "runDate", "operator": "lte", "value": t1},
                ],
                "select": [],
            },
        ),
        (
            "Display all runing tirps of today",
            lambda t0, t1: {
                "entity": "trip",
                "operation": "count",
                "filters": [
                    {"field": "groupId", "operator": "eq", "value": "0041"},
                    {"field": "tripStatus", "operator": "eq", "value": "running"},
                    {"field": "runDate", "operator": "gte", "value": t0},
                    {"field": "runDate", "operator": "lte", "value": t1},
                ],
                "select": [],
            },
        ),
        (
            "aaj mein running trips ka running count batao.",
            lambda t0, t1: {
                "entity": "trip",
                "operation": "count",
                "filters": [
                    {"field": "groupId", "operator": "eq", "value": "0041"},
                    {"field": "tripStatus", "operator": "eq", "value": "running"},
                    {"field": "runDate", "operator": "gte", "value": t0},
                    {"field": "runDate", "operator": "lte", "value": t1},
                ],
                "select": [],
            },
        ),
        (
            "Show all running Feedr tirps",
            lambda t0, t1: {
                "entity": "trip",
                "operation": "count",
                "filters": [
                    {"field": "groupId", "operator": "eq", "value": "0041"},
                    {"field": "tripStatus", "operator": "eq", "value": "running"},
                    {"field": "shipmentMethod", "operator": "eq", "value": "feeder"},
                ],
                "select": [],
            },
        ),
        (
            "Show actve Air Network tirps",
            lambda t0, t1: {
                "entity": "trip",
                "operation": "count",
                "filters": [
                    {"field": "groupId", "operator": "eq", "value": "0041"},
                    {"field": "tripStatus", "operator": "eq", "value": "active"},
                    {"field": "shipmentMethod", "operator": "eq", "value": "air"},
                ],
                "select": [],
            },
        ),
        (
            "Show all actve Pick Up tirps",
            lambda t0, t1: {
                "entity": "trip",
                "operation": "count",
                "filters": [
                    {"field": "groupId", "operator": "eq", "value": "0041"},
                    {"field": "tripStatus", "operator": "eq", "value": "active"},
                    {"field": "shipmentMethod", "operator": "eq", "value": "Pick Up"},
                ],
                "select": [],
            },
        ),
        (
            "how many active tirps of Delivry with pick & delivery",
            lambda t0, t1: {
                "entity": "trip",
                "operation": "count",
                "filters": [
                    {"field": "groupId", "operator": "eq", "value": "0041"},
                    {"field": "tripStatus", "operator": "eq", "value": "running"},
                    {"field": "shipmentMethod", "operator": "in", "value": ["Delivery", "Pick Up and Delivery"]},
                ],
                "select": [],
                "groupBy": ["shipmentMethod"],
                "metrics": [{"field": "shipmentNo", "function": "count", "alias": "trip_count"}],
            },
        ),
        (
            "Generate the Jully 2026 report for all Secutrak devces",
            lambda t0, t1: {
                "entity": "trip",
                "operation": "count",
                "filters": [
                    {"field": "groupId", "operator": "eq", "value": "0041"},
                    {"field": "tripStatus", "operator": "eq", "value": "valid"},
                    {"field": "runDate", "operator": "gte", "value": "2026-07-01 00:00:00"},
                    {"field": "runDate", "operator": "lte", "value": "2026-07-31 23:59:59"},
                    {"field": "vendor", "operator": "eq", "value": "Secutrak"},
                ],
                "select": [],
            },
        ),
        (
            "Generate the July 2026 repot for all Secutrack devices",
            lambda t0, t1: {
                "entity": "trip",
                "operation": "count",
                "filters": [
                    {"field": "groupId", "operator": "eq", "value": "0041"},
                    {"field": "tripStatus", "operator": "eq", "value": "valid"},
                    {"field": "runDate", "operator": "gte", "value": "2026-07-01 00:00:00"},
                    {"field": "runDate", "operator": "lte", "value": "2026-07-31 23:59:59"},
                    {"field": "vendor", "operator": "eq", "value": "Secutrak"},
                ],
                "select": [],
            },
        ),
    ],
)
def test_typo_and_hinglish_queries_end_to_end(query, expected_factory):
    logging.disable(logging.CRITICAL)
    t0, t1 = _today_bounds()
    expected = expected_factory(t0, t1)

    with (
        patch("app.tools.trip_tool.TripTool.execute", new=AsyncMock(return_value={"success": True, "data": 0})),
        patch("app.llm.client.LLMClient.generate", side_effect=RuntimeError("offline-test")),
    ):
        resp = client.post(
            "/api/v1/chat",
            json={
                "message": query,
                "history": [],
                "session_id": "test-typo-hinglish",
                "AccessToken": "mock-token",
            },
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["query_payload"] == expected
