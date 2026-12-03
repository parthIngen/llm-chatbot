"""
Deterministic Payload Comparison & Failure Classification Utility.

Compares actual chatbot API payloads against ground-truth expected payloads
with strict structural normalization and detailed failure categorization.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


ENTITY_RESOLUTION_FIELDS = {
    "vehicleNo", "vehicle_no", "transporter", "Transporter",
    "Route", "route", "source", "destination", "region", "state",
    "branch", "area", "shipmentNo", "shipment_no",
    "vendor", "vendorgps", "vendorfixedelock", "vendorportableelock",
}


@dataclass
class ComparisonResult:
    """Outcome of comparing actual chatbot response/payload against expected ground truth."""

    is_correct: bool
    match_status: str  # "exact_match", "semantic_match", or failure category
    failure_category: Optional[str]
    failure_reason: str
    exact_difference: str


def _canonicalize_value(val: Any, sort_list: bool = False) -> Any:
    if isinstance(val, dict):
        return {k: _canonicalize_value(val[k]) for k in sorted(val.keys())}
    if isinstance(val, list):
        items = [_canonicalize_value(x) for x in val]
        if sort_list:
            return sorted(items, key=lambda x: json.dumps(x, sort_keys=True))
        return items
    return val


def _normalize_filter(flt: Dict[str, Any], sort_in_values: bool = False) -> Dict[str, Any]:
    out = dict(flt)
    if sort_in_values and out.get("operator") in ("in", "nin") and isinstance(out.get("value"), list):
        out["value"] = sorted(
            [_canonicalize_value(v) for v in out["value"]],
            key=lambda x: json.dumps(x, sort_keys=True),
        )
    return _canonicalize_value(out)


def _normalize_payload_exact(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Preserves array ordering; normalizes dictionary key order only."""
    return _canonicalize_value(payload)


def _normalize_payload_semantic(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Normalizes contract-equivalent representations:
    - Key order ignored
    - Filter array order ignored (logical AND list)
    - 'in'/'nin' value list order ignored (set semantics)
    - Empty 'select': [] treated as equivalent to omitted 'select'
    """
    norm: Dict[str, Any] = {}
    for k in sorted(payload.keys()):
        v = payload[k]
        if k == "select" and (v == [] or v is None):
            continue
        if k == "filters" and isinstance(v, list):
            norm_flts = [_normalize_filter(f, sort_in_values=True) for f in v if isinstance(f, dict)]
            norm_flts.sort(key=lambda x: json.dumps(x, sort_keys=True))
            norm[k] = norm_flts
        elif k == "groupBy" and isinstance(v, list):
            norm[k] = _canonicalize_value(v, sort_list=True)
        elif k == "analytics" and isinstance(v, list):
            norm[k] = _canonicalize_value(v, sort_list=True)
        else:
            norm[k] = _canonicalize_value(v)
    return norm


def _filter_map(filters: List[Dict[str, Any]]) -> Dict[Tuple[str, str], List[Any]]:
    m: Dict[Tuple[str, str], List[Any]] = {}
    for f in filters:
        if not isinstance(f, dict):
            continue
        key = (str(f.get("field", "")), str(f.get("operator", "")))
        m.setdefault(key, []).append(f.get("value"))
    return m


def _compute_diff(expected: Dict[str, Any], actual: Dict[str, Any]) -> Tuple[str, str, str]:
    """
    Returns (failure_category, failure_reason, exact_difference).
    """
    diffs: List[str] = []

    exp_entity = expected.get("entity")
    act_entity = actual.get("entity")
    exp_op = expected.get("operation")
    act_op = actual.get("operation")
    if exp_entity != act_entity or exp_op != act_op:
        diffs.append(f"entity/operation: expected ({exp_entity}, {exp_op}) != actual ({act_entity}, {act_op})")
        return (
            "incorrect_intent",
            f"Expected entity/operation ({exp_entity}, {exp_op}), got ({act_entity}, {act_op})",
            "; ".join(diffs),
        )

    # Compare filters
    exp_flts = [_normalize_filter(f, sort_in_values=True) for f in expected.get("filters", []) if isinstance(f, dict)]
    act_flts = [_normalize_filter(f, sort_in_values=True) for f in actual.get("filters", []) if isinstance(f, dict)]

    exp_set = {json.dumps(f, sort_keys=True) for f in exp_flts}
    act_set = {json.dumps(f, sort_keys=True) for f in act_flts}

    missing_flts = [json.loads(s) for s in sorted(exp_set - act_set)]
    extra_flts = [json.loads(s) for s in sorted(act_set - exp_set)]

    if missing_flts or extra_flts:
        if missing_flts:
            diffs.append(f"missing_filters={json.dumps(missing_flts)}")
        if extra_flts:
            diffs.append(f"extra_filters={json.dumps(extra_flts)}")

    # Compare aggregation / analytics / sorting
    agg_diffs: List[str] = []
    for key in ("analytics", "groupBy", "groupByFormat", "metrics", "sort"):
        ev = _canonicalize_value(expected.get(key))
        av = _canonicalize_value(actual.get(key))
        if ev != av:
            agg_diffs.append(f"{key}: expected={json.dumps(ev)} vs actual={json.dumps(av)}")
    diffs.extend(agg_diffs)

    # Classify highest-priority failure category
    touched_fields = {f.get("field") for f in missing_flts + extra_flts}
    exp_by_field: Dict[str, List[Dict[str, Any]]] = {}
    act_by_field: Dict[str, List[Dict[str, Any]]] = {}
    for f in exp_flts:
        exp_by_field.setdefault(str(f.get("field")), []).append(f)
    for f in act_flts:
        act_by_field.setdefault(str(f.get("field")), []).append(f)

    if "runDate" in touched_fields:
        return (
            "incorrect_date_range",
            "Date range (runDate) filter mismatch",
            "; ".join(diffs),
        )

    # Same field present in both, but operator differs
    for fld in touched_fields:
        if fld in exp_by_field and fld in act_by_field:
            exp_ops = {x.get("operator") for x in exp_by_field[fld]}
            act_ops = {x.get("operator") for x in act_by_field[fld]}
            if exp_ops != act_ops:
                return (
                    "incorrect_operator",
                    f"Operator mismatch on field '{fld}': expected {sorted(exp_ops)} vs actual {sorted(act_ops)}",
                    "; ".join(diffs),
                )

    if any(fld in ENTITY_RESOLUTION_FIELDS for fld in touched_fields):
        bad_entities = sorted(f for f in touched_fields if f in ENTITY_RESOLUTION_FIELDS)
        return (
            "incorrect_entity_resolution",
            f"Entity filter mismatch on {bad_entities}",
            "; ".join(diffs),
        )

    if missing_flts or extra_flts:
        return (
            "incorrect_filter",
            f"Filter mismatch on {sorted(touched_fields)}",
            "; ".join(diffs),
        )

    if agg_diffs:
        return (
            "incorrect_metric_grouping",
            "Aggregation / analytics / grouping / sort mismatch",
            "; ".join(diffs),
        )

    # Fallback (e.g. select field mismatch)
    for key in sorted(set(expected.keys()) | set(actual.keys())):
        if _canonicalize_value(expected.get(key)) != _canonicalize_value(actual.get(key)):
            diffs.append(f"{key}: expected={json.dumps(expected.get(key))} vs actual={json.dumps(actual.get(key))}")
    return (
        "incorrect_filter",
        "Payload field mismatch",
        "; ".join(diffs) or "Structural difference",
    )


def compare_payloads(
    expected_payload: Optional[Dict[str, Any]],
    actual_payload: Optional[Dict[str, Any]],
    actual_intent: Optional[str] = None,
    actual_reply: Optional[str] = None,
    is_non_api: bool = False,
    expected_behavior: Optional[Dict[str, Any]] = None,
    http_error: Optional[str] = None,
    llm_status: Optional[str] = None,
) -> ComparisonResult:
    """
    Deterministically compares expected vs actual payload and classifies result.
    """
    if http_error:
        return ComparisonResult(
            is_correct=False,
            match_status="api_llm_error",
            failure_category="api_llm_error",
            failure_reason=http_error,
            exact_difference=http_error,
        )

    # Non-API / follow-up rule validation
    if is_non_api or expected_payload is None:
        if actual_payload is not None:
            return ComparisonResult(
                is_correct=False,
                match_status="unexpected_api_call",
                failure_category="unexpected_api_call",
                failure_reason="Expected no external API payload (null), but chatbot generated a query_payload",
                exact_difference=f"expected=null vs actual={json.dumps(actual_payload)}",
            )
        if expected_behavior:
            exp_intent = expected_behavior.get("expected_intent")
            exp_reply = expected_behavior.get("expected_reply")
            if exp_intent and actual_intent != exp_intent:
                return ComparisonResult(
                    is_correct=False,
                    match_status="incorrect_intent",
                    failure_category="incorrect_intent",
                    failure_reason=f"Expected non-API intent '{exp_intent}', got '{actual_intent}'",
                    exact_difference=f"intent: expected={exp_intent} vs actual={actual_intent}",
                )
            if exp_reply and (actual_reply or "").strip().lower() != exp_reply.lower():
                return ComparisonResult(
                    is_correct=False,
                    match_status="incorrect_filter",
                    failure_category="incorrect_filter",
                    failure_reason=f"Expected reply '{exp_reply}', got '{actual_reply}'",
                    exact_difference=f"reply: expected={exp_reply} vs actual={actual_reply}",
                )
        return ComparisonResult(
            is_correct=True,
            match_status="exact_match",
            failure_category=None,
            failure_reason="",
            exact_difference="",
        )

    # API payload expected, but chatbot produced None (clarification / unknown)
    if actual_payload is None:
        if actual_intent == "unknown":
            return ComparisonResult(
                is_correct=False,
                match_status="incorrect_intent",
                failure_category="incorrect_intent",
                failure_reason=f"Intent classified as 'unknown' (reply={actual_reply!r})",
                exact_difference=f"expected payload != null, actual=null (intent=unknown)",
            )
        return ComparisonResult(
            is_correct=False,
            match_status="missing_api_call",
            failure_category="missing_api_call",
            failure_reason=f"Chatbot did not generate query_payload (intent={actual_intent}, reply={actual_reply!r})",
            exact_difference=f"expected={json.dumps(expected_payload)} vs actual=null",
        )

    # 1. Exact structural match (ignoring dict key ordering)
    if _normalize_payload_exact(expected_payload) == _normalize_payload_exact(actual_payload):
        return ComparisonResult(
            is_correct=True,
            match_status="exact_match",
            failure_category=None,
            failure_reason="",
            exact_difference="",
        )

    # 2. Contract-supported semantic equivalence (filter array order, in-list set order, omitted select:[])
    if _normalize_payload_semantic(expected_payload) == _normalize_payload_semantic(actual_payload):
        return ComparisonResult(
            is_correct=True,
            match_status="semantic_match",
            failure_category=None,
            failure_reason="",
            exact_difference="",
        )

    # 3. Classify mismatch
    cat, reason, diff = _compute_diff(expected_payload, actual_payload)
    return ComparisonResult(
        is_correct=False,
        match_status=cat,
        failure_category=cat,
        failure_reason=reason,
        exact_difference=diff,
    )
