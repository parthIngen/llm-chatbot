"""Unit tests for the isolated semantic paraphrase evaluation framework."""

import datetime
import json
from pathlib import Path

from eval.config import EvalConfig
from eval.dataset_parser import parse_ground_truth_dataset
from eval.excel_reporter import generate_excel_report
from eval.paraphrase_generator import build_paraphrased_dataset, generate_variations_for_case
from eval.payload_comparator import compare_payloads


def test_parse_ground_truth_dataset():
    cfg = EvalConfig()
    cases = parse_ground_truth_dataset(cfg.source_dataset_path)
    assert len(cases) == 346
    assert cases[0].test_id == "TRIP_001"
    assert cases[16].test_id == "TRIP_017"
    assert cases[16].is_non_api is True
    assert cases[16].expected_payload is None
    assert cases[160].test_id == "TRIP_161"
    assert cases[160].expected_payload is not None


def test_paraphrase_generation_count_and_uniqueness():
    cfg = EvalConfig()
    cases = parse_ground_truth_dataset(cfg.source_dataset_path)
    ref_now = datetime.datetime(2026, 12, 2, 17, 50)
    for case in cases[:25]:
        rec = generate_variations_for_case(case, ref_now=ref_now, target_count=12)
        assert 10 <= len(rec["variations"]) <= 15
        qs = [v["question"].lower().rstrip("?.! ") for v in rec["variations"]]
        assert len(qs) == len(set(qs))


def test_payload_comparator_exact_semantic_and_failures():
    expected = {
        "entity": "trip",
        "operation": "count",
        "filters": [
            {"field": "groupId", "operator": "eq", "value": "0041"},
            {"field": "tripStatus", "operator": "eq", "value": "valid"},
            {"field": "runDate", "operator": "gte", "value": "2026-08-01 00:00:00"},
            {"field": "runDate", "operator": "lte", "value": "2026-08-31 23:59:59"},
            {"field": "region", "operator": "in", "value": ["North", "West"]},
        ],
        "select": [],
    }

    # Exact match (dict key order ignored)
    exact_other_keys = {
        "select": [],
        "filters": expected["filters"],
        "operation": "count",
        "entity": "trip",
    }
    res_exact = compare_payloads(expected, exact_other_keys)
    assert res_exact.is_correct is True
    assert res_exact.match_status == "exact_match"

    # Semantic match (reordered filters + reordered 'in' values + omitted empty select)
    sem_equiv = {
        "entity": "trip",
        "operation": "count",
        "filters": [
            {"field": "region", "operator": "in", "value": ["West", "North"]},
            {"field": "runDate", "operator": "lte", "value": "2026-08-31 23:59:59"},
            {"field": "runDate", "operator": "gte", "value": "2026-08-01 00:00:00"},
            {"field": "tripStatus", "operator": "eq", "value": "valid"},
            {"field": "groupId", "operator": "eq", "value": "0041"},
        ],
    }
    res_sem = compare_payloads(expected, sem_equiv)
    assert res_sem.is_correct is True
    assert res_sem.match_status == "semantic_match"

    # Missing date filter -> incorrect_date_range
    no_date = {
        "entity": "trip",
        "operation": "count",
        "filters": [f for f in expected["filters"] if f["field"] != "runDate"],
        "select": [],
    }
    res_date = compare_payloads(expected, no_date)
    assert res_date.is_correct is False
    assert res_date.match_status == "incorrect_date_range"

    # Non-API unexpected API call
    res_non_api = compare_payloads(None, expected, is_non_api=True)
    assert res_non_api.is_correct is False
    assert res_non_api.match_status == "unexpected_api_call"

    # HTTP/LLM error separated from semantic failures
    res_err = compare_payloads(expected, None, http_error="HTTP 429")
    assert res_err.is_correct is False
    assert res_err.match_status == "api_llm_error"


def test_excel_report_sheets(tmp_path: Path):
    ds = {
        "test_cases": [
            {
                "test_id": "TRIP_001",
                "original_question": "Show all currently active trips",
                "source": "fast_path",
            }
        ]
    }
    records = [
        {
            "test_id": "TRIP_001",
            "original_question": "Show all currently active trips",
            "variation_id": "TRIP_001_V01",
            "category": "grammar",
            "generated_question": "Show active trip",
            "expected_payload": {"entity": "trip"},
            "actual_payload": {"entity": "trip"},
            "is_correct": True,
            "match_status": "exact_match",
            "failure_reason": "",
            "exact_difference": "",
            "chatbot_source": "fast_path",
            "response_time_ms": 5.0,
        },
        {
            "test_id": "TRIP_001",
            "original_question": "Show all currently active trips",
            "variation_id": "TRIP_001_V02",
            "category": "hinglish",
            "generated_question": "Abhi kitne active trips?",
            "expected_payload": {"entity": "trip"},
            "actual_payload": None,
            "is_correct": False,
            "match_status": "missing_api_call",
            "failure_reason": "No payload",
            "exact_difference": "expected != null",
            "chatbot_source": "regex",
            "response_time_ms": 4.0,
        },
    ]
    out_xlsx = tmp_path / "report.xlsx"
    metrics = generate_excel_report(ds, records, out_xlsx)
    assert out_xlsx.exists()
    assert metrics["payload_accuracy_pct"] == 50.0

    from openpyxl import load_workbook
    wb = load_workbook(out_xlsx)
    assert wb.sheetnames == [
        "Summary",
        "Category-wise Accuracy",
        "Detailed Results",
        "Failed Cases",
        "Original Question Performance",
    ]
