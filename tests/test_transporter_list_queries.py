import calendar
import datetime
from unittest.mock import AsyncMock, patch
import pytest
from fastapi.testclient import TestClient

from app.llm.fast_path import build_fast_path_payload
from app.llm.intent_detector import (
    detect_unique_or_list_field,
    extract_specific_transporter,
    is_transporter_list_subject,
)
from app.main import app
from app.nlp.entity_extractor import EntityExtractor


client = TestClient(app)


def _today_bounds():
    today_str = datetime.datetime.now().strftime("%Y-%m-%d")
    return f"{today_str} 00:00:00", f"{today_str} 23:59:59"


def _last_month_bounds():
    now = datetime.datetime.now()
    first_curr = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    last_prev = first_curr - datetime.timedelta(seconds=1)
    first_prev = last_prev.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    last_day = calendar.monthrange(first_prev.year, first_prev.month)[1]
    return (
        f"{first_prev.year}-{first_prev.month:02d}-01 00:00:00",
        f"{first_prev.year}-{first_prev.month:02d}-{last_day:02d} 23:59:59",
    )


@pytest.mark.parametrize(
    "query",
    [
        "list of transporter whose vehicles are running today",
        "list of transporter whose trips are closed last month",
        "transporters who operated yesterday",
        "transporters running today",
        "transporter wise trip count in August 2026",
        "which transporters have vehicles running today",
    ],
)
def test_extract_specific_transporter_ignores_clauses_and_list_subjects(query):
    assert extract_specific_transporter(query) is None
    extracted = EntityExtractor().extract(query)
    assert extracted.transporters == []


@pytest.mark.parametrize(
    "query,expected",
    [
        ("List all unique vehicles used by transporter PRADEESH N V in August 2026", "PRADEESH N V"),
        ("Lis of the vehicle was on trip this month for the transporter - DIDAR SINGH", "DIDAR SINGH"),
        ("How many trips in August 2026 were operated by transporter AAKASH LOGISTIC?", "AAKASH LOGISTIC"),
        ("list of vehicles for transporter SAI TRADE CARRIERS running today", "SAI TRADE CARRIERS"),
        ("how many vehicles of transporter SAI TRADE CARRIERS are running today", "SAI TRADE CARRIERS"),
        ("trips operated by SAI TRADE CARRIERS last month", "SAI TRADE CARRIERS"),
    ],
)
def test_extract_specific_transporter_preserves_real_names(query, expected):
    assert extract_specific_transporter(query) == expected
    assert is_transporter_list_subject(query) is False


def test_list_subject_distinguishes_transporter_list_from_vehicle_list():
    assert is_transporter_list_subject("list of transporter whose vehicles are running today") is True
    assert detect_unique_or_list_field("list of transporter whose vehicles are running today") == "transporter"
    assert is_transporter_list_subject("list of transporter whose trips are closed last month") is True
    assert detect_unique_or_list_field("list of transporter whose trips are closed last month") == "transporter"
    assert is_transporter_list_subject("list of the vehicle in August 2026 had no Transporter?") is False


def test_build_fast_path_payload_transporter_list_queries():
    ref = datetime.datetime(2026, 12, 3, 12, 0, 0)

    p1 = build_fast_path_payload("list of transporter whose vehicles are running today", reference_now=ref)
    assert p1 == {
        "entity": "trip",
        "operation": "count",
        "filters": [
            {"field": "groupId", "operator": "eq", "value": "0041"},
            {"field": "tripStatus", "operator": "eq", "value": "running"},
            {"field": "runDate", "operator": "gte", "value": "2026-12-03 00:00:00"},
            {"field": "runDate", "operator": "lte", "value": "2026-12-03 23:59:59"},
        ],
        "select": [],
        "groupBy": ["transporter"],
    }

    p2 = build_fast_path_payload("list of transporter whose trips are closed last month", reference_now=ref)
    assert p2 == {
        "entity": "trip",
        "operation": "count",
        "filters": [
            {"field": "groupId", "operator": "eq", "value": "0041"},
            {"field": "tripStatus", "operator": "eq", "value": "valid"},
            {"field": "runDate", "operator": "gte", "value": "2026-11-01 00:00:00"},
            {"field": "runDate", "operator": "lte", "value": "2026-11-30 23:59:59"},
        ],
        "select": [],
        "groupBy": ["transporter"],
    }


@pytest.mark.parametrize(
    "query,history,expected_factory",
    [
        (
            "list of transporter whose vehicles are running today",
            [],
            lambda t0, t1, m0, m1: {
                "entity": "trip",
                "operation": "count",
                "filters": [
                    {"field": "groupId", "operator": "eq", "value": "0041"},
                    {"field": "tripStatus", "operator": "eq", "value": "running"},
                    {"field": "runDate", "operator": "gte", "value": t0},
                    {"field": "runDate", "operator": "lte", "value": t1},
                ],
                "select": [],
                "groupBy": ["transporter"],
            },
        ),
        (
            "list of transporter whose vehicles are running today",
            [
                {"role": "user", "content": "Show running trips in Delhi on 2026-08-01"},
                {"role": "assistant", "content": "Total 0 trips found."},
            ],
            lambda t0, t1, m0, m1: {
                "entity": "trip",
                "operation": "count",
                "filters": [
                    {"field": "groupId", "operator": "eq", "value": "0041"},
                    {"field": "tripStatus", "operator": "eq", "value": "running"},
                    {"field": "runDate", "operator": "gte", "value": t0},
                    {"field": "runDate", "operator": "lte", "value": t1},
                ],
                "select": [],
                "groupBy": ["transporter"],
            },
        ),
        (
            "list of transporter whose trips are closed last month",
            [],
            lambda t0, t1, m0, m1: {
                "entity": "trip",
                "operation": "count",
                "filters": [
                    {"field": "groupId", "operator": "eq", "value": "0041"},
                    {"field": "tripStatus", "operator": "eq", "value": "valid"},
                    {"field": "runDate", "operator": "gte", "value": m0},
                    {"field": "runDate", "operator": "lte", "value": m1},
                ],
                "select": [],
                "groupBy": ["transporter"],
            },
        ),
        (
            "which transporters have vehicles running today",
            [],
            lambda t0, t1, m0, m1: {
                "entity": "trip",
                "operation": "count",
                "filters": [
                    {"field": "groupId", "operator": "eq", "value": "0041"},
                    {"field": "tripStatus", "operator": "eq", "value": "running"},
                    {"field": "runDate", "operator": "gte", "value": t0},
                    {"field": "runDate", "operator": "lte", "value": t1},
                ],
                "select": [],
                "groupBy": ["transporter"],
            },
        ),
    ],
)
def test_transporter_list_queries_chat_endpoint(query, history, expected_factory):
    t0, t1 = _today_bounds()
    m0, m1 = _last_month_bounds()
    expected_payload = expected_factory(t0, t1, m0, m1)

    with patch("app.tools.trip_tool.TripTool.execute", new=AsyncMock(return_value={"success": True, "data": []})):
        resp = client.post(
            "/api/v1/chat",
            json={
                "message": query,
                "history": history,
                "AccessToken": "dummy",
                "session_id": f"test-transporter-list-{abs(hash(query))}",
            },
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "fast_path"
    assert body["query_payload"] == expected_payload
    assert body["debug"]["semantic_shadow"]["entities"].get("transporters", []) == []


def test_vehicle_list_and_completed_trip_regressions_preserved():
    with patch("app.tools.trip_tool.TripTool.execute", new=AsyncMock(return_value={"success": True, "data": []})):
        r1 = client.post(
            "/api/v1/chat",
            json={
                "message": "List all unique vehicles used by transporter PRADEESH N V in August 2026",
                "history": [],
                "AccessToken": "dummy",
                "session_id": "test-transporter-preserve-1",
            },
        )
        r2 = client.post(
            "/api/v1/chat",
            json={
                "message": "list of the vehicle in August 2026 had no Transporter?",
                "history": [],
                "AccessToken": "dummy",
                "session_id": "test-transporter-preserve-2",
            },
        )
        r3 = client.post(
            "/api/v1/chat",
            json={
                "message": "How many total trips were completed in July 2026?",
                "history": [],
                "AccessToken": "dummy",
                "session_id": "test-transporter-preserve-3",
            },
        )

    assert r1.status_code == 200
    assert r1.json()["query_payload"]["groupBy"] == ["vehicleNo"]
    assert {"field": "transporter", "operator": "eq", "value": "PRADEESH N V"} in r1.json()["query_payload"]["filters"]

    assert r2.status_code == 200
    assert r2.json()["query_payload"]["groupBy"] == ["vehicleNo"]
    assert {"field": "transporter", "operator": "eq", "value": "na"} in r2.json()["query_payload"]["filters"]

    assert r3.status_code == 200
    assert {"field": "tripStatus", "operator": "eq", "value": "closed"} in r3.json()["query_payload"]["filters"]


def test_transporter_vehicles_running_today_trims_trailing_clause():
    t0, t1 = _today_bounds()
    query = "list of vehicles for transporter SAI TRADE CARRIERS running today"

    with patch("app.tools.trip_tool.TripTool.execute", new=AsyncMock(return_value={"success": True, "data": []})):
        resp = client.post(
            "/api/v1/chat",
            json={
                "message": query,
                "history": [],
                "AccessToken": "dummy",
                "session_id": "test-sai-trade-carriers-running-today",
            },
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "fast_path"
    assert body["query_payload"] == {
        "entity": "trip",
        "operation": "count",
        "filters": [
            {"field": "groupId", "operator": "eq", "value": "0041"},
            {"field": "tripStatus", "operator": "eq", "value": "running"},
            {"field": "runDate", "operator": "gte", "value": t0},
            {"field": "runDate", "operator": "lte", "value": t1},
            {"field": "transporter", "operator": "eq", "value": "SAI TRADE CARRIERS"},
        ],
        "select": [],
        "groupBy": ["vehicleNo"],
        "metrics": [
            {
                "field": "vehicleNo",
                "function": "countDistinct",
                "alias": "uniqueVehicleCount",
            }
        ],
    }


@pytest.mark.parametrize(
    "query",
    [
        "list of vehicle running in north region today",
        "show all vehicles running in north region today",
        "which vehicles are running in north region today",
    ],
)
def test_vehicle_list_in_region_running_today(query):
    t0, t1 = _today_bounds()

    with patch("app.tools.trip_tool.TripTool.execute", new=AsyncMock(return_value={"success": True, "data": [{"vehicleNo": "DL01AB1234"}, {"vehicleNo": "HR55XY9876"}]})):
        resp = client.post(
            "/api/v1/chat",
            json={
                "message": query,
                "history": [],
                "AccessToken": "dummy",
                "session_id": f"test-veh-list-{abs(hash(query))}",
            },
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "fast_path"
    assert body["query_payload"] == {
        "entity": "trip",
        "operation": "count",
        "filters": [
            {"field": "groupId", "operator": "eq", "value": "0041"},
            {"field": "tripStatus", "operator": "eq", "value": "running"},
            {"field": "runDate", "operator": "gte", "value": t0},
            {"field": "runDate", "operator": "lte", "value": t1},
            {"field": "region", "operator": "eq", "value": "North"},
        ],
        "select": [],
        "groupBy": ["vehicleNo"],
    }
    assert "DL01AB1234" in body["reply"]
    assert "HR55XY9876" in body["reply"]


def test_distinct_vehicles_query_preserves_metrics():
    ref = datetime.datetime(2026, 12, 3, 12, 0, 0)
    payload = build_fast_path_payload("List all distinct vehicles used in Aug 2026", reference_now=ref)
    assert payload["groupBy"] == ["vehicleNo"]
    assert payload["metrics"] == [
        {"field": "vehicleNo", "function": "countDistinct", "alias": "uniqueVehicleCount"}
    ]
