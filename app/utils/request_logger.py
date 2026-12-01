import asyncio
import contextvars
import datetime
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.config import settings
from app.utils.logger import DailyJsonlWriter, logger, sanitize_sensitive_data


def summarize_api_data(
    data: Any,
    full: Optional[bool] = None,
    sample_size: Optional[int] = None,
) -> Any:
    """Summarize large API payloads to keep JSONL request logs compact unless full logging is enabled."""
    if data is None:
        return None
    log_full = getattr(settings, "LOG_FULL_API_DATA", False) if full is None else full
    if log_full:
        return sanitize_sensitive_data(data)

    limit = getattr(settings, "LOG_API_SAMPLE_SIZE", 5) if sample_size is None else sample_size

    if isinstance(data, list):
        summary: Dict[str, Any] = {
            "_truncated": len(data) > limit,
            "total_items": len(data),
            "sample": sanitize_sensitive_data(data[:limit]),
        }
        return summary

    if isinstance(data, dict):
        summarized: Dict[Any, Any] = {}
        for k, v in data.items():
            if isinstance(v, list) and len(v) > limit:
                summarized[k] = {
                    "_truncated": True,
                    "total_items": len(v),
                    "sample": sanitize_sensitive_data(v[:limit]),
                }
            else:
                summarized[k] = summarize_api_data(v, full=False, sample_size=limit)
        return summarized

    return data


@dataclass
class RequestTrace:
    """Structured per-request trace serialized as a single line in daily requests_YYYY-MM-DD.jsonl."""

    request_id: str
    method: str
    path: str
    client_ip: Optional[str] = None
    timestamp: str = field(default_factory=lambda: datetime.datetime.now().astimezone().isoformat())
    session_id: Optional[str] = None
    message: Optional[str] = None
    history_count: int = 0
    status_code: int = 200
    total_http_ms: Optional[float] = None
    intent: Optional[str] = None
    source: Optional[str] = None
    llm_status: Optional[str] = None
    entities: Optional[Dict[str, Any]] = None
    query_payload: Optional[Dict[str, Any]] = None
    reply: Optional[str] = None
    download_url: Optional[str] = None
    record_count: Optional[int] = None
    api_data: Optional[Any] = None
    api_calls: List[Dict[str, Any]] = field(default_factory=list)
    llm_calls: List[Dict[str, Any]] = field(default_factory=list)
    debug: Optional[Dict[str, Any]] = None
    error: Optional[Dict[str, Any]] = None

    def record_api_call(
        self,
        url: str,
        payload: Any,
        status_code: Optional[int] = None,
        duration_ms: Optional[float] = None,
        error: Optional[str] = None,
    ) -> None:
        self.api_calls.append({
            "url": url,
            "payload": sanitize_sensitive_data(payload),
            "status_code": status_code,
            "duration_ms": round(duration_ms, 2) if duration_ms is not None else None,
            "error": error,
        })

    def record_llm_call(
        self,
        provider: str,
        model: str,
        duration_ms: Optional[float] = None,
        fallback_to_local: bool = False,
        status: str = "success",
        error: Optional[str] = None,
    ) -> None:
        self.llm_calls.append({
            "provider": provider,
            "model": model,
            "duration_ms": round(duration_ms, 2) if duration_ms is not None else None,
            "fallback_to_local": fallback_to_local,
            "status": status,
            "error": error,
        })

    def record_exception(self, exc: BaseException, include_traceback: bool = True) -> None:
        err_dict: Dict[str, Any] = {
            "type": type(exc).__name__,
            "message": str(exc),
        }
        if include_traceback:
            err_dict["traceback"] = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        self.error = err_dict

    def to_dict(self) -> Dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "request_id": self.request_id,
            "session_id": self.session_id,
            "method": self.method,
            "path": self.path,
            "client_ip": self.client_ip,
            "status_code": self.status_code,
            "total_http_ms": round(self.total_http_ms, 2) if self.total_http_ms is not None else None,
            "message": self.message,
            "history_count": self.history_count,
            "intent": self.intent,
            "source": self.source,
            "llm_status": self.llm_status,
            "entities": self.entities,
            "query_payload": self.query_payload,
            "reply": self.reply,
            "download_url": self.download_url,
            "record_count": self.record_count,
            "api_data": summarize_api_data(self.api_data),
            "api_calls": self.api_calls,
            "llm_calls": self.llm_calls,
            "debug": self.debug,
            "error": self.error,
        }


_trace_var: contextvars.ContextVar[Optional[RequestTrace]] = contextvars.ContextVar("request_trace", default=None)
_request_jsonl_writer = DailyJsonlWriter(prefix="requests")


def start_request_trace(
    request_id: str,
    method: str,
    path: str,
    client_ip: Optional[str] = None,
) -> tuple[RequestTrace, contextvars.Token[Optional[RequestTrace]]]:
    """Create and bind a new RequestTrace to the current async context."""
    trace = RequestTrace(
        request_id=request_id,
        method=method,
        path=path,
        client_ip=client_ip,
    )
    token = _trace_var.set(trace)
    return trace, token


def get_current_trace() -> Optional[RequestTrace]:
    """Return the active RequestTrace for the current request, if any."""
    return _trace_var.get()


def reset_request_trace(token: contextvars.Token[Optional[RequestTrace]]) -> None:
    """Restore the previous RequestTrace context variable."""
    _trace_var.reset(token)


def write_request_trace_sync(
    trace: RequestTrace,
    now: Optional[datetime.datetime] = None,
) -> Optional[Path]:
    """Write a RequestTrace record to today's requests_YYYY-MM-DD.jsonl file."""
    if not getattr(settings, "ENABLE_REQUEST_LOGGING", True):
        return None
    try:
        return _request_jsonl_writer.write(trace.to_dict(), now=now)
    except Exception as exc:
        logger.warning(f"Failed to write request trace JSONL: {exc}")
        return None


async def write_request_trace(
    trace: RequestTrace,
    now: Optional[datetime.datetime] = None,
) -> Optional[Path]:
    """Offload JSONL file write to a worker thread so the event loop is not blocked."""
    if not getattr(settings, "ENABLE_REQUEST_LOGGING", True):
        return None
    return await asyncio.to_thread(write_request_trace_sync, trace, now)
