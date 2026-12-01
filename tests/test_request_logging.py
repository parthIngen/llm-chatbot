import datetime
import json
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.utils.logger import DailyJsonlWriter, sanitize_sensitive_data
from app.utils.request_logger import summarize_api_data


def test_sanitize_sensitive_data_masks_secrets_but_preserves_normal_fields():
    payload = {
        "AccessToken": "secret-jwt-token-1234",
        "nested": {
            "authorization": "Bearer abcdef9876",
            "api_key": "short",
            "max_tokens": 512,
        },
        "items": [{"token": "my-secret-9999", "intent": "trip_report"}],
    }
    sanitized = sanitize_sensitive_data(payload)

    assert sanitized["AccessToken"] == "***1234"
    assert sanitized["nested"]["authorization"] == "***9876"
    assert sanitized["nested"]["api_key"] == "[REDACTED]"
    assert sanitized["nested"]["max_tokens"] == 512
    assert sanitized["items"][0]["token"] == "***9999"
    assert sanitized["items"][0]["intent"] == "trip_report"


def test_daily_jsonl_writer_rotates_and_cleans_old_files(tmp_path):
    writer = DailyJsonlWriter(prefix="requests", log_dir=str(tmp_path), retention_days=7)

    old_file = tmp_path / "requests_2026-11-01.jsonl"
    recent_file = tmp_path / "requests_2026-11-28.jsonl"
    unrelated_file = tmp_path / "other_2020-01-01.jsonl"
    old_file.write_text('{"old": true}\n', encoding="utf-8")
    recent_file.write_text('{"recent": true}\n', encoding="utf-8")
    unrelated_file.write_text('{"keep": true}\n', encoding="utf-8")

    day1 = datetime.datetime(2026, 12, 1, 10, 0, 0)
    day2 = datetime.datetime(2026, 12, 2, 10, 0, 0)

    path1 = writer.write({"request_id": "req-1", "AccessToken": "supersecret9999"}, now=day1)
    path2 = writer.write({"request_id": "req-2"}, now=day2)

    assert path1.name == "requests_2026-12-01.jsonl"
    assert path2.name == "requests_2026-12-02.jsonl"
    assert not old_file.exists()
    assert recent_file.exists()
    assert unrelated_file.exists()

    record1 = json.loads(path1.read_text(encoding="utf-8").strip())
    assert record1["request_id"] == "req-1"
    assert record1["AccessToken"] == "***9999"


def test_summarize_api_data_respects_full_flag():
    sample_list = [{"id": i} for i in range(12)]
    summarized = summarize_api_data(sample_list, full=False, sample_size=3)
    assert summarized["_truncated"] is True
    assert summarized["total_items"] == 12
    assert len(summarized["sample"]) == 3

    full_data = summarize_api_data(sample_list, full=True, sample_size=3)
    assert isinstance(full_data, list)
    assert len(full_data) == 12


def test_chat_endpoint_writes_daily_jsonl_request_and_app_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "ENABLE_REQUEST_LOGGING", True)
    monkeypatch.setattr(settings, "ENABLE_FILE_APP_LOGGING", True)

    client = TestClient(app)
    resp = client.post(
        "/api/v1/chat",
        headers={"X-Request-ID": "custom-req-123"},
        json={
            "message": "hi",
            "history": [],
            "session_id": "sess-log-1",
            "AccessToken": "secret-access-token-8888",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("X-Request-ID") == "custom-req-123"

    today_str = datetime.datetime.now().astimezone().strftime("%Y-%m-%d")
    req_log = tmp_path / f"requests_{today_str}.jsonl"
    app_log = tmp_path / f"app_{today_str}.jsonl"

    assert req_log.exists()
    assert app_log.exists()

    req_lines = [json.loads(line) for line in req_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(req_lines) == 1
    entry = req_lines[0]
    assert entry["request_id"] == "custom-req-123"
    assert entry["session_id"] == "sess-log-1"
    assert entry["intent"] == "greeting"
    assert entry["status_code"] == 200
    assert entry["message"] == "hi"
    assert "secret-access-token-8888" not in req_log.read_text(encoding="utf-8")

    app_lines = [json.loads(line) for line in app_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert any(line["request_id"] == "custom-req-123" and line["session_id"] == "sess-log-1" for line in app_lines)


def test_chat_endpoint_logs_api_calls_and_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "ENABLE_REQUEST_LOGGING", True)
    monkeypatch.setattr(settings, "ENABLE_SEMANTIC_CLASSIFIER", False)
    monkeypatch.setattr(settings, "LOG_FULL_API_DATA", False)
    monkeypatch.setattr(settings, "LOG_API_SAMPLE_SIZE", 2)

    llm_payload = json.dumps({
        "entity": "trip",
        "operation": "find",
        "filters": [
            {"field": "runDate", "operator": "gte", "value": "2026-01-01 00:00:00"},
            {"field": "runDate", "operator": "lte", "value": "2026-01-31 23:59:59"},
            {"field": "tripStatus", "operator": "eq", "value": "Active"},
            {"field": "region", "operator": "eq", "value": "North"},
        ],
        "select": [],
    })
    api_rows = [{"tripId": i} for i in range(6)]

    client = TestClient(app)
    with patch("app.llm.client.LLMClient.generate", new_callable=AsyncMock) as mock_gen, \
         patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_gen.side_effect = [llm_payload, "Found 6 active trips."]
        mock_res = MagicMock()
        mock_res.status_code = 200
        mock_res.json.return_value = {"success": True, "data": api_rows}
        mock_post.return_value = mock_res

        ok_resp = client.post(
            "/api/v1/chat",
            json={
                "message": "Download all trips for the North region in January 2026.",
                "history": [],
                "session_id": "sess-trip-1",
                "AccessToken": "tok-12345678",
            },
        )
        assert ok_resp.status_code == 200

    # Also test a validation error (422) is captured in JSONL
    bad_resp = client.post("/api/v1/chat", json={"message": "missing fields"})
    assert bad_resp.status_code == 422
    assert bad_resp.headers.get("X-Request-ID")

    today_str = datetime.datetime.now().astimezone().strftime("%Y-%m-%d")
    req_log = tmp_path / f"requests_{today_str}.jsonl"
    entries = [json.loads(line) for line in req_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(entries) == 2

    trip_entry = entries[0]
    assert trip_entry["intent"] == "trip_report"
    assert trip_entry["record_count"] == 6
    assert len(trip_entry["api_calls"]) == 1
    assert trip_entry["api_calls"][0]["status_code"] == 200
    assert trip_entry["api_data"]["data"]["_truncated"] is True
    assert len(trip_entry["api_data"]["data"]["sample"]) == 2
    assert trip_entry["debug"]["timings"]["total_chat_time"] >= 0

    err_entry = entries[1]
    assert err_entry["status_code"] == 422
    assert err_entry["error"]["type"] == "RequestValidationError"
