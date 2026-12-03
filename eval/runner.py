"""
Automated Semantic Paraphrase Evaluation Runner for Bluedart Chatbot.

Sends every variation from eval/data/paraphrased_dataset.json to POST /api/v1/chat,
captures actual payloads and metadata, saves raw JSONL responses, runs deterministic
payload comparison, and produces the 5-sheet Excel evaluation report.

Does NOT modify any production chatbot logic or original dataset.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, patch

import httpx

from eval.config import EvalConfig
from eval.excel_reporter import generate_excel_report
from eval.paraphrase_generator import build_paraphrased_dataset
from eval.payload_comparator import compare_payloads


TRANSIENT_HTTP_CODES = {429, 500, 502, 503, 504}


async def _send_with_retries(
    client: httpx.AsyncClient,
    url: str,
    body: Dict[str, Any],
    max_retries: int,
    retry_backoff_sec: float,
) -> tuple[Optional[Dict[str, Any]], Optional[str], float]:
    """
    Executes POST to /api/v1/chat with retries for transient HTTP/network failures.
    Returns (response_json, error_message, elapsed_ms).
    """
    last_err: Optional[str] = None
    t0 = time.perf_counter()

    for attempt in range(max_retries + 1):
        try:
            resp = await client.post(url, json=body)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if resp.status_code == 200:
                data = resp.json()
                # Rate-limit error returned inside 200 envelope by chat_endpoint
                if data.get("intent") == "error" and data.get("llm_status") == "rate_limit_exceeded":
                    last_err = f"Rate limit exceeded: {data.get('reply')}"
                    if attempt < max_retries:
                        await asyncio.sleep(retry_backoff_sec * (2 ** attempt))
                        continue
                    return data, last_err, elapsed_ms
                return data, None, elapsed_ms

            last_err = f"HTTP {resp.status_code}: {resp.text[:300]}"
            if resp.status_code in TRANSIENT_HTTP_CODES and attempt < max_retries:
                await asyncio.sleep(retry_backoff_sec * (2 ** attempt))
                continue
            return None, last_err, elapsed_ms

        except (httpx.RequestError, httpx.TimeoutException) as exc:
            last_err = f"Network error: {type(exc).__name__}: {exc}"
            if attempt < max_retries:
                await asyncio.sleep(retry_backoff_sec * (2 ** attempt))
                continue
            return None, last_err, (time.perf_counter() - t0) * 1000.0

    return None, last_err, (time.perf_counter() - t0) * 1000.0


async def evaluate_dataset(
    config: EvalConfig,
    dataset: Dict[str, Any],
    offline_llm: bool = True,
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    """Runs all variations in `dataset` against POST /api/v1/chat."""
    # Flatten tasks while preserving deterministic order
    tasks_spec: List[Dict[str, Any]] = []
    for tc in dataset.get("test_cases", []):
        default_history = tc.get("default_history", [])
        for v in tc.get("variations", []):
            tasks_spec.append({
                "test_id": tc["test_id"],
                "original_question": tc["original_question"],
                "expected_payload": tc.get("expected_payload"),
                "is_non_api": bool(tc.get("is_non_api", False)),
                "variation_id": v["variation_id"],
                "category": v["category"],
                "question": v["question"],
                "history": v.get("history", default_history),
                "expected_behavior": v.get("expected_behavior"),
            })

    if limit is not None:
        tasks_spec = tasks_spec[:limit]

    sem = asyncio.Semaphore(max(1, config.concurrency))
    results: List[Optional[Dict[str, Any]]] = [None] * len(tasks_spec)
    raw_logs: List[Optional[Dict[str, Any]]] = [None] * len(tasks_spec)

    async def _run_one(idx: int, item: Dict[str, Any], client: httpx.AsyncClient, url: str) -> None:
        async with sem:
            if config.request_delay_sec > 0:
                await asyncio.sleep(config.request_delay_sec)

            req_body = {
                "message": item["question"],
                "history": item["history"],
                "session_id": f"{config.session_prefix}-{item['variation_id']}",
                "AccessToken": config.access_token,
            }

            with contextlib.redirect_stdout(io.StringIO()):
                resp_json, http_err, elapsed_ms = await _send_with_retries(
                    client=client,
                    url=url,
                    body=req_body,
                    max_retries=config.max_retries,
                    retry_backoff_sec=config.retry_backoff_sec,
                )

            actual_payload = resp_json.get("query_payload") if isinstance(resp_json, dict) else None
            actual_intent = resp_json.get("intent") if isinstance(resp_json, dict) else None
            actual_reply = resp_json.get("reply") if isinstance(resp_json, dict) else None
            chatbot_source = resp_json.get("source") if isinstance(resp_json, dict) else None
            llm_status = resp_json.get("llm_status") if isinstance(resp_json, dict) else None

            cmp_res = compare_payloads(
                expected_payload=item["expected_payload"],
                actual_payload=actual_payload,
                actual_intent=actual_intent,
                actual_reply=actual_reply,
                is_non_api=item["is_non_api"],
                expected_behavior=item["expected_behavior"],
                http_error=http_err,
                llm_status=llm_status,
            )

            results[idx] = {
                "test_id": item["test_id"],
                "original_question": item["original_question"],
                "variation_id": item["variation_id"],
                "category": item["category"],
                "generated_question": item["question"],
                "expected_payload": item["expected_payload"],
                "actual_payload": actual_payload,
                "is_correct": cmp_res.is_correct,
                "match_status": cmp_res.match_status,
                "failure_reason": cmp_res.failure_reason,
                "exact_difference": cmp_res.exact_difference,
                "chatbot_source": chatbot_source,
                "llm_status": llm_status,
                "response_time_ms": elapsed_ms,
            }
            raw_logs[idx] = {
                "variation_id": item["variation_id"],
                "test_id": item["test_id"],
                "category": item["category"],
                "request": req_body,
                "response": resp_json,
                "http_error": http_err,
                "comparison": {
                    "is_correct": cmp_res.is_correct,
                    "match_status": cmp_res.match_status,
                    "failure_reason": cmp_res.failure_reason,
                    "exact_difference": cmp_res.exact_difference,
                },
                "response_time_ms": round(elapsed_ms, 2),
            }

    if config.base_url:
        target_url = config.base_url.rstrip("/") + config.endpoint_path
        async with httpx.AsyncClient(timeout=config.timeout_sec, verify=False) as client:
            await asyncio.gather(*(_run_one(i, it, client, target_url) for i, it in enumerate(tasks_spec)))
    else:
        # In-process ASGI evaluation against real FastAPI app without touching live Trip API
        logging.disable(logging.CRITICAL)
        from app.main import app
        from app.config import settings

        # Disable request/app disk trace logging during bulk eval to keep repo logs clean
        with (
            patch.object(settings, "ENABLE_REQUEST_LOGGING", False),
            patch.object(settings, "ENABLE_FILE_APP_LOGGING", False),
            patch("app.tools.trip_tool.TripTool.execute", new=AsyncMock(return_value={"success": True, "data": 0})),
            contextlib.ExitStack() as stack,
        ):
            if offline_llm:
                stack.enter_context(
                    patch("app.llm.client.LLMClient.generate", side_effect=RuntimeError("eval-offline-llm"))
                )
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver", timeout=config.timeout_sec) as client:
                await asyncio.gather(*(_run_one(i, it, client, config.endpoint_path) for i, it in enumerate(tasks_spec)))

    final_records = [r for r in results if r is not None]
    final_raw = [r for r in raw_logs if r is not None]

    # Save raw audit trail
    config.results_dir.mkdir(parents=True, exist_ok=True)
    with config.raw_responses_path.open("w", encoding="utf-8") as fh:
        for row in final_raw:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    # Generate Excel report and metrics
    metrics = generate_excel_report(dataset=dataset, records=final_records, report_path=config.report_path)

    # Save JSON summary
    config.summary_json_path.write_text(
        json.dumps(metrics, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Bluedart Chatbot Semantic Paraphrase Evaluation")
    parser.add_argument("--base-url", default=None, help="Live chatbot base URL (default: in-process ASGI app)")
    parser.add_argument("--access-token", default=None, help="AccessToken passed to /api/v1/chat")
    parser.add_argument("--concurrency", type=int, default=8, help="Concurrent evaluation requests")
    parser.add_argument("--delay-ms", type=float, default=0.0, help="Delay between requests in milliseconds")
    parser.add_argument("--max-retries", type=int, default=2, help="Retries for transient errors")
    parser.add_argument("--live-llm", action="store_true", help="Allow live LLM calls instead of offline regex fallback")
    parser.add_argument("--regenerate", action="store_true", help="Regenerate paraphrased_dataset.json before running")
    parser.add_argument("--limit", type=int, default=None, help="Limit total variations for smoke testing")
    args = parser.parse_args()

    cfg = EvalConfig(
        base_url=args.base_url,
        access_token=args.access_token or EvalConfig.access_token,
        concurrency=args.concurrency,
        request_delay_sec=args.delay_ms / 1000.0,
        max_retries=args.max_retries,
    )

    if args.regenerate or not cfg.paraphrased_dataset_path.exists():
        dataset = build_paraphrased_dataset(cfg)
    else:
        dataset = json.loads(cfg.paraphrased_dataset_path.read_text(encoding="utf-8"))

    t_start = time.perf_counter()
    metrics = asyncio.run(
        evaluate_dataset(
            config=cfg,
            dataset=dataset,
            offline_llm=not args.live_llm,
            limit=args.limit,
        )
    )
    elapsed = time.perf_counter() - t_start

    print(f"Evaluation completed in {elapsed:.2f}s")
    print(f"Original Questions:   {metrics['total_original_questions']}")
    print(f"Generated Variations: {metrics['total_generated_variations']}")
    print(f"Successfully Tested:  {metrics['total_successfully_tested']}")
    print(f"Correct Payloads:     {metrics['correct_payload_count']} (exact={metrics['exact_match_count']}, semantic={metrics['semantic_match_count']})")
    print(f"Incorrect Payloads:   {metrics['incorrect_payload_count']}")
    print(f"Payload Accuracy:     {metrics['payload_accuracy_pct']}%")
    print(f"API / LLM Errors:     {metrics['api_errors']}")
    print("\nCategory-wise Accuracy:")
    for cat, st in metrics["category_accuracy"].items():
        print(f"  - {cat:20s}: {st['accuracy_pct']:6.2f}% ({st['correct']}/{st['tested']})")
    print(f"\nExcel Report: {cfg.report_path}")


if __name__ == "__main__":
    main()
