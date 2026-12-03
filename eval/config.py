"""Fixed evaluation configuration for reproducible paraphrase benchmarks."""

from dataclasses import dataclass
from pathlib import Path
import os


PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class EvalConfig:
    """Configuration for dataset generation, runner execution, and reporting."""

    source_dataset_path: Path = PROJECT_ROOT / "questions_with_payloads.txt"
    paraphrased_dataset_path: Path = PROJECT_ROOT / "eval" / "data" / "paraphrased_dataset.json"
    results_dir: Path = PROJECT_ROOT / "eval" / "results"
    raw_responses_path: Path = PROJECT_ROOT / "eval" / "results" / "raw_responses.jsonl"
    summary_json_path: Path = PROJECT_ROOT / "eval" / "results" / "evaluation_summary.json"
    report_path: Path = PROJECT_ROOT / "eval" / "reports" / "paraphrase_evaluation_report.xlsx"

    # API request contract matching app/schemas/request.py & app/main.py
    endpoint_path: str = "/api/v1/chat"
    base_url: str | None = os.getenv("EVAL_BASE_URL") or None
    access_token: str = os.getenv("EVAL_ACCESS_TOKEN", "eval-mock-token")
    session_prefix: str = "eval-paraphrase"

    # Execution & retry controls
    concurrency: int = 8
    request_delay_sec: float = 0.0
    timeout_sec: float = 30.0
    max_retries: int = 2
    retry_backoff_sec: float = 0.5
    variations_per_question: int = 12
    random_seed: int = 20261202
    reference_now_iso: str = "2026-12-02 17:50:00"
