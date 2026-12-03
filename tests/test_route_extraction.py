import pytest

from app.llm.fast_path import build_fast_path_payload
from app.llm.intent_detector import extract_route, extract_route_code


@pytest.mark.parametrize(
    "query",
    [
        "What is the breakdown of Non-GPS trips across Network or Intercity routes in Aug 2026?",
        "Show GPS trip counts for Empty feeder routes in Aug 2026",
        "Show GPS trip counts for Empty shipment routes in Aug 2026",
        "What was the active device count for Fixed E-Lock trips on Intercity routes in Aug 2026?",
        "Fetch the total number of trips completed across all routes in Aug 2026",
        "Fetch the total number of Valid trips completed across all routes in Aug 2026",
        "How many  Empty route trips in August 2026 had Fixed GPS Active?",
        "How many  Empty route trips in August 2026 had Fixed GPS No Connectivity?",
        "How many  Empty route trips in August 2026 had Fixed GPS NA?",
        "How many  Empty route trips in August 2026 had a Fixed GPS unit installed ?",
    ],
)
def test_no_spurious_route_filter(query):
    assert extract_route(query) is None
    assert extract_route_code(query) is None
    payload = build_fast_path_payload(query)
    assert payload is not None
    assert not any(
        isinstance(f, dict) and str(f.get("field", "")).lower() == "route"
        for f in payload.get("filters", [])
    )


def test_valid_route_extraction_preserved():
    assert extract_route("Total trips on route DUB-NAH-GLH in August 2026") == "DUB-NAH-GLH"
    assert extract_route_code("Total trips on route DUB-NAH-GLH in August 2026") == "DUB-NAH-GLH"
    assert extract_route("How many trips in August 2026 were recorded across Routes combined (R1, R2, R3)?") == ["R1", "R2", "R3"]
