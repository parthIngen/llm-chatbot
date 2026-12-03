"""
Excel Evaluation Report Generator (5-Sheet Workbook via openpyxl).

Sheets:
  1. Summary
  2. Category-wise Accuracy
  3. Detailed Results
  4. Failed Cases
  5. Original Question Performance
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


HEADER_FILL = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
PASS_FILL = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
FAIL_FILL = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
WARN_FILL = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")


def _style_header(ws, headers: List[str]) -> None:
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 24
    ws.freeze_panes = "A2"


def _auto_fit_columns(ws, max_widths: Dict[int, int] | None = None) -> None:
    max_widths = max_widths or {}
    for col in ws.columns:
        col_idx = col[0].column
        col_letter = get_column_letter(col_idx)
        best = 12
        for cell in col:
            val = str(cell.value or "")
            longest_line = max((len(line) for line in val.splitlines()), default=0)
            best = max(best, longest_line + 3)
        cap = max_widths.get(col_idx, 55)
        ws.column_dimensions[col_letter].width = min(best, cap)


def compute_evaluation_metrics(
    dataset: Dict[str, Any],
    records: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Computes overall, category-wise, failure-breakdown, and per-question metrics."""
    total_original = len(dataset.get("test_cases", []))
    total_variations = len(records)

    api_errors = sum(1 for r in records if r["match_status"] == "api_llm_error")
    skipped = sum(1 for r in records if r["match_status"] == "skipped")
    successfully_tested = total_variations - api_errors - skipped

    exact_matches = sum(1 for r in records if r["match_status"] == "exact_match")
    semantic_matches = sum(1 for r in records if r["match_status"] == "semantic_match")
    correct_count = exact_matches + semantic_matches
    incorrect_count = successfully_tested - correct_count

    accuracy_pct = round((correct_count / successfully_tested * 100.0), 2) if successfully_tested > 0 else 0.0

    # Category-wise breakdown
    cat_stats: Dict[str, Dict[str, int]] = defaultdict(
        lambda: {"total": 0, "tested": 0, "exact": 0, "semantic": 0, "correct": 0, "incorrect": 0, "api_errors": 0}
    )
    failure_counts: Dict[str, int] = defaultdict(int)
    source_counts: Dict[str, int] = defaultdict(int)
    orig_stats: Dict[str, Dict[str, Any]] = {}

    for tc in dataset.get("test_cases", []):
        orig_stats[tc["test_id"]] = {
            "test_id": tc["test_id"],
            "original_question": tc["original_question"],
            "source": tc["source"],
            "tested": 0,
            "correct": 0,
            "incorrect": 0,
            "api_errors": 0,
        }

    for r in records:
        cat = r["category"]
        ms = r["match_status"]
        source_counts[r.get("chatbot_source") or "unknown"] += 1
        cat_stats[cat]["total"] += 1

        os_rec = orig_stats[r["test_id"]]
        if ms == "api_llm_error":
            cat_stats[cat]["api_errors"] += 1
            os_rec["api_errors"] += 1
        elif ms != "skipped":
            cat_stats[cat]["tested"] += 1
            os_rec["tested"] += 1
            if r["is_correct"]:
                cat_stats[cat]["correct"] += 1
                os_rec["correct"] += 1
                if ms == "exact_match":
                    cat_stats[cat]["exact"] += 1
                else:
                    cat_stats[cat]["semantic"] += 1
            else:
                cat_stats[cat]["incorrect"] += 1
                os_rec["incorrect"] += 1
                failure_counts[ms] += 1

    category_summary = {}
    for cat, st in sorted(cat_stats.items()):
        acc = round((st["correct"] / st["tested"] * 100.0), 2) if st["tested"] > 0 else 0.0
        category_summary[cat] = {**st, "accuracy_pct": acc}

    orig_list = []
    for tid, st in orig_stats.items():
        acc = round((st["correct"] / st["tested"] * 100.0), 2) if st["tested"] > 0 else 0.0
        orig_list.append({**st, "accuracy_pct": acc})

    return {
        "total_original_questions": total_original,
        "total_generated_variations": total_variations,
        "total_successfully_tested": successfully_tested,
        "exact_match_count": exact_matches,
        "semantic_match_count": semantic_matches,
        "correct_payload_count": correct_count,
        "incorrect_payload_count": incorrect_count,
        "payload_accuracy_pct": accuracy_pct,
        "api_errors": api_errors,
        "skipped_tests": skipped,
        "category_accuracy": category_summary,
        "failure_breakdown": dict(sorted(failure_counts.items(), key=lambda kv: kv[1], reverse=True)),
        "chatbot_source_breakdown": dict(source_counts),
        "original_question_performance": orig_list,
    }


def generate_excel_report(
    dataset: Dict[str, Any],
    records: List[Dict[str, Any]],
    report_path: Path,
) -> Dict[str, Any]:
    """Writes the 5-sheet Excel evaluation report and returns computed metrics."""
    metrics = compute_evaluation_metrics(dataset, records)
    wb = Workbook()

    # ------------------------------------------------------------------
    # Sheet 1: Summary
    # ------------------------------------------------------------------
    ws1 = wb.active
    ws1.title = "Summary"
    _style_header(ws1, ["Metric", "Value"])
    summary_rows = [
        ("Total Original Questions", metrics["total_original_questions"]),
        ("Total Generated Variations", metrics["total_generated_variations"]),
        ("Total Successfully Tested Variations", metrics["total_successfully_tested"]),
        ("Correct Payload Count (Exact + Semantic)", metrics["correct_payload_count"]),
        ("  - Exact Payload Matches", metrics["exact_match_count"]),
        ("  - Semantic Payload Matches", metrics["semantic_match_count"]),
        ("Incorrect Payload Count", metrics["incorrect_payload_count"]),
        ("Payload Accuracy (%)", metrics["payload_accuracy_pct"]),
        ("API / LLM Errors (excluded from accuracy)", metrics["api_errors"]),
        ("Skipped Tests", metrics["skipped_tests"]),
    ]
    for label, val in summary_rows:
        ws1.append([label, val])
    ws1.append([])
    ws1.append(["Failure Category Breakdown", "Count"])
    ws1.cell(row=ws1.max_row, column=1).font = Font(bold=True)
    ws1.cell(row=ws1.max_row, column=2).font = Font(bold=True)
    for f_cat, f_cnt in metrics["failure_breakdown"].items():
        ws1.append([f_cat, f_cnt])
    _auto_fit_columns(ws1, {1: 48, 2: 24})

    # ------------------------------------------------------------------
    # Sheet 2: Category-wise Accuracy
    # ------------------------------------------------------------------
    ws2 = wb.create_sheet("Category-wise Accuracy")
    _style_header(
        ws2,
        [
            "Category",
            "Total Variations",
            "Successfully Tested",
            "Exact Match",
            "Semantic Match",
            "Correct",
            "Incorrect",
            "API Errors",
            "Accuracy (%)",
        ],
    )
    for cat, st in metrics["category_accuracy"].items():
        ws2.append([
            cat,
            st["total"],
            st["tested"],
            st["exact"],
            st["semantic"],
            st["correct"],
            st["incorrect"],
            st["api_errors"],
            st["accuracy_pct"],
        ])
    _auto_fit_columns(ws2)

    # ------------------------------------------------------------------
    # Sheet 3: Detailed Results
    # ------------------------------------------------------------------
    ws3 = wb.create_sheet("Detailed Results")
    _style_header(
        ws3,
        [
            "Test ID",
            "Original Question",
            "Variation ID",
            "Variation Category",
            "Generated Question",
            "Expected Payload",
            "Actual Payload",
            "Match Status",
            "Failure Reason",
            "Chatbot Source",
            "Response Time (ms)",
        ],
    )
    for r in records:
        row_vals = [
            r["test_id"],
            r["original_question"],
            r["variation_id"],
            r["category"],
            r["generated_question"],
            json.dumps(r["expected_payload"], ensure_ascii=False) if r["expected_payload"] is not None else "null",
            json.dumps(r["actual_payload"], ensure_ascii=False) if r["actual_payload"] is not None else "null",
            r["match_status"],
            r["failure_reason"],
            r.get("chatbot_source") or "",
            round(float(r.get("response_time_ms") or 0.0), 2),
        ]
        ws3.append(row_vals)
        status_cell = ws3.cell(row=ws3.max_row, column=8)
        if r["is_correct"]:
            status_cell.fill = PASS_FILL
        elif r["match_status"] == "api_llm_error":
            status_cell.fill = WARN_FILL
        else:
            status_cell.fill = FAIL_FILL
    _auto_fit_columns(ws3, {2: 45, 5: 45, 6: 60, 7: 60, 9: 45})

    # ------------------------------------------------------------------
    # Sheet 4: Failed Cases
    # ------------------------------------------------------------------
    ws4 = wb.create_sheet("Failed Cases")
    _style_header(
        ws4,
        [
            "Test ID",
            "Variation ID",
            "Variation Category",
            "Original Question",
            "Failed Variation",
            "Expected Payload",
            "Actual Payload",
            "Exact Difference",
            "Failure Category",
        ],
    )
    for r in records:
        if not r["is_correct"] and r["match_status"] != "api_llm_error":
            ws4.append([
                r["test_id"],
                r["variation_id"],
                r["category"],
                r["original_question"],
                r["generated_question"],
                json.dumps(r["expected_payload"], ensure_ascii=False) if r["expected_payload"] is not None else "null",
                json.dumps(r["actual_payload"], ensure_ascii=False) if r["actual_payload"] is not None else "null",
                r["exact_difference"],
                r["match_status"],
            ])
    _auto_fit_columns(ws4, {4: 45, 5: 45, 6: 60, 7: 60, 8: 60})

    # ------------------------------------------------------------------
    # Sheet 5: Original Question Performance
    # ------------------------------------------------------------------
    ws5 = wb.create_sheet("Original Question Performance")
    _style_header(
        ws5,
        [
            "Test ID",
            "Original Question",
            "Original Source",
            "Total Variations Tested",
            "Correct Variations",
            "Incorrect Variations",
            "API Errors",
            "Accuracy (%)",
        ],
    )
    for st in metrics["original_question_performance"]:
        ws5.append([
            st["test_id"],
            st["original_question"],
            st["source"],
            st["tested"],
            st["correct"],
            st["incorrect"],
            st["api_errors"],
            st["accuracy_pct"],
        ])
        acc_cell = ws5.cell(row=ws5.max_row, column=8)
        if st["accuracy_pct"] == 100.0:
            acc_cell.fill = PASS_FILL
        elif st["accuracy_pct"] >= 50.0:
            acc_cell.fill = WARN_FILL
        else:
            acc_cell.fill = FAIL_FILL
    _auto_fit_columns(ws5, {2: 60})

    report_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(report_path)
    return metrics
