import datetime
import pytest

from app.llm.fast_path import build_fast_path_payload, can_resolve_fast_path
from app.llm.intent_detector import IntentDetector, detect_device_analytics
from app.nlp.entity_extractor import EntityExtractor


@pytest.mark.parametrize(
    "query,expected_type",
    [
        (
            "How many  trips in August 2026 used Fixed E-Lock exclusively (without Fixed GPS or Portable E-Lock)?",
            "fixedlockonly",
        ),
        (
            "How many trips in August 2026 used Fixed E-Lock without Fixed GPS or Portable E-Lock?",
            "fixedlockonly",
        ),
        (
            "How many trips in August 2026 used Fixed E-Lock only?",
            "fixedlockonly",
        ),
        (
            "How many trips in August 2026 used Portable E-Lock exclusively (without Fixed GPS or Fixed E-Lock)?",
            "portablelockonly",
        ),
        (
            "How many trips in August 2026 used Portable E-Lock without Fixed GPS or Fixed E-Lock?",
            "portablelockonly",
        ),
        (
            "How many trips in August 2026 used Fixed GPS exclusively (without Fixed E-Lock or Portable E-Lock)?",
            "gpsonly",
        ),
        (
            "How many trips in August 2026 used Fixed GPS without Fixed E-Lock or Portable E-Lock?",
            "gpsonly",
        ),
    ],
)
@pytest.mark.asyncio
async def test_exclusive_single_device_queries_end_to_end(query, expected_type):
    assert can_resolve_fast_path(query) is True

    fast_payload = build_fast_path_payload(query, reference_now=datetime.datetime(2026, 12, 1))
    assert fast_payload is not None
    assert fast_payload["analytics"] == [{"type": expected_type}]

    device_fields = {"GPS", "FixedGPS", "FixedELock", "PortableELock"}
    assert not any(f.get("field") in device_fields for f in fast_payload["filters"])

    dev_analytics = detect_device_analytics(query)
    assert dev_analytics == {"analytics_type": expected_type, "device_filters": []}

    extracted = EntityExtractor().extract(query, reference_now=datetime.datetime(2026, 12, 1))
    assert extracted.device_analytics == {"analytics_type": expected_type, "device_filters": []}

    detector = IntentDetector()
    result = await detector.detect(message=query, history=[], session_id="test-exclusive-device")
    entities = result["entities"]
    assert entities["entity"] == "trip"
    assert entities["operation"] == "count"
    assert entities["analytics"] == [{"type": expected_type}]
    assert entities["filters"] == [
        {"field": "groupId", "operator": "eq", "value": "0041"},
        {"field": "tripStatus", "operator": "eq", "value": "valid"},
        {"field": "runDate", "operator": "gte", "value": "2026-08-01 00:00:00"},
        {"field": "runDate", "operator": "lte", "value": "2026-08-31 23:59:59"},
    ]
    assert entities["select"] == []


@pytest.mark.asyncio
async def test_two_devices_with_one_excluded_remains_withgps():
    query = "How many trips in August 2026 used Fixed GPS and Fixed E-Lock without Portable E-Lock?"
    assert can_resolve_fast_path(query) is True

    detector = IntentDetector()
    result = await detector.detect(message=query, history=[], session_id="test-two-devices")
    entities = result["entities"]

    assert entities["analytics"] == [{"type": "withgps"}]
    filter_map = {f["field"]: f["value"] for f in entities["filters"]}
    assert filter_map["GPS"] == "existing"
    assert filter_map["FixedELock"] == "existing"
    assert filter_map["PortableELock"] == "na"
