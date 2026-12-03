import datetime
import logging
import pytest

from app.llm.fast_path import build_fast_path_payload, can_resolve_fast_path
from app.llm.intent_detector import IntentDetector, extract_date_range
from app.llm.response_generator import ResponseGenerator


def test_extract_date_range_last_10_days():
    ref_now = datetime.datetime(2026, 12, 2, 17, 50, 0)
    start_date, end_date = extract_date_range("last 10 days report for the vehicle - GJ27TD6497", reference_now=ref_now)
    assert start_date == "2026-11-21 00:00:00"
    assert end_date == "2026-12-01 23:59:59"


@pytest.mark.asyncio
async def test_last_10_days_vehicle_report_payload():
    query = "last 10 days report for the vehicle - GJ27TD6497"
    ref_now = datetime.datetime(2026, 12, 2, 17, 50, 0)

    assert can_resolve_fast_path(query) is True

    expected = {
        "entity": "trip",
        "operation": "count",
        "filters": [
            {"field": "groupId", "operator": "eq", "value": "0041"},
            {"field": "tripStatus", "operator": "eq", "value": "valid"},
            {"field": "runDate", "operator": "gte", "value": "2026-11-21 00:00:00"},
            {"field": "runDate", "operator": "lte", "value": "2026-12-01 23:59:59"},
            {"field": "vehicleNo", "operator": "eq", "value": "GJ27TD6497"},
        ],
        "select": [],
        "groupBy": ["runDate"],
        "groupByFormat": {"runDate": "day"},
        "metrics": [
            {
                "field": "shipmentNo",
                "function": "countDistinct",
                "alias": "TripCount",
            }
        ],
        "sort": [
            {"field": "runDate", "order": "asc"}
        ],
    }

    fp_payload = build_fast_path_payload(query, reference_now=ref_now)
    assert fp_payload == expected

    # IntentDetector().detect uses live datetime.datetime.now(), so compute live expected bounds
    live_end = (datetime.datetime.now() - datetime.timedelta(days=1)).date()
    live_start = live_end - datetime.timedelta(days=10)
    expected_live = {
        **expected,
        "filters": [
            {"field": "groupId", "operator": "eq", "value": "0041"},
            {"field": "tripStatus", "operator": "eq", "value": "valid"},
            {"field": "runDate", "operator": "gte", "value": f"{live_start:%Y-%m-%d} 00:00:00"},
            {"field": "runDate", "operator": "lte", "value": f"{live_end:%Y-%m-%d} 23:59:59"},
            {"field": "vehicleNo", "operator": "eq", "value": "GJ27TD6497"},
        ],
    }

    result = await IntentDetector().detect(message=query, history=[], session_id="test-last-10-days")
    assert result["source"] == "fast_path"
    assert result["entities"] == expected_live


@pytest.mark.asyncio
async def test_response_generator_handles_trip_count_day_breakdown():
    query = "last 10 days report for the vehicle - GJ27TD6497"
    entities = build_fast_path_payload(query, reference_now=datetime.datetime(2026, 12, 2, 17, 50, 0))
    api_result = [
        {"runDate": "2026-11-21", "TripCount": 2},
        {"runDate": "2026-11-22", "TripCount": 3},
    ]

    logging.disable(logging.CRITICAL)
    reply = await ResponseGenerator().generate_response(
        message=query,
        api_result=api_result,
        session_id="test-last-10-days-resp",
        entities=entities,
    )
    assert "Day-wise Trip Breakdown" in reply
    assert "2026-11-21" in reply
    assert "2026-11-22" in reply
    assert "5" in reply
