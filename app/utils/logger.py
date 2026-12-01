import contextvars
import datetime
import json
import logging
import sys
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from app.config import settings

# Context variables for per-request correlation across async tasks
request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
session_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("session_id", default="-")

_SENSITIVE_KEY_NAMES = frozenset({
    "accesstoken",
    "access_token",
    "authorization",
    "x-api-key",
    "api_key",
    "apikey",
    "groq_api_key",
    "token",
    "refresh_token",
    "auth_token",
    "bearer_token",
    "password",
    "secret",
})


def set_request_context(
    request_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> Tuple[Optional[contextvars.Token[str]], Optional[contextvars.Token[str]]]:
    """Bind request_id and/or session_id to the current async context."""
    req_token = request_id_var.set(request_id) if request_id is not None else None
    sess_token = session_id_var.set(session_id) if session_id is not None else None
    return req_token, sess_token


def reset_request_context(
    tokens: Tuple[Optional[contextvars.Token[str]], Optional[contextvars.Token[str]]],
) -> None:
    """Restore previous request_id and session_id context variables."""
    req_token, sess_token = tokens
    if req_token is not None:
        request_id_var.reset(req_token)
    if sess_token is not None:
        session_id_var.reset(sess_token)


def get_request_id() -> str:
    """Return the active request_id or '-' if outside a request."""
    return request_id_var.get()


def get_session_id() -> str:
    """Return the active session_id or '-' if unset."""
    return session_id_var.get()


def _mask_secret(value: Any) -> str:
    """Mask sensitive scalar values while preserving a short suffix for debugging."""
    if value is None:
        return "[REDACTED]"
    text = str(value)
    if len(text) >= 8:
        return f"***{text[-4:]}"
    return "[REDACTED]"


def sanitize_sensitive_data(obj: Any) -> Any:
    """Recursively mask sensitive fields (tokens, API keys, passwords) before logging."""
    if isinstance(obj, dict):
        sanitized: Dict[Any, Any] = {}
        for k, v in obj.items():
            key_lower = str(k).strip().lower()
            if key_lower in _SENSITIVE_KEY_NAMES:
                sanitized[k] = _mask_secret(v)
            else:
                sanitized[k] = sanitize_sensitive_data(v)
        return sanitized
    if isinstance(obj, list):
        return [sanitize_sensitive_data(item) for item in obj]
    if isinstance(obj, tuple):
        return [sanitize_sensitive_data(item) for item in obj]
    return obj


class DailyJsonlWriter:
    """Thread-safe writer that appends records to daily rotated YYYY-MM-DD.jsonl files."""

    def __init__(
        self,
        prefix: str,
        log_dir: Optional[str] = None,
        retention_days: Optional[int] = None,
    ) -> None:
        self.prefix = prefix
        self._log_dir = log_dir
        self._retention_days = retention_days
        self._lock = threading.Lock()
        self._last_cleanup_key: Optional[Tuple[str, str]] = None

    def _resolve_log_dir(self) -> Path:
        raw_dir = self._log_dir if self._log_dir is not None else getattr(settings, "LOG_DIR", "logs")
        return Path(raw_dir)

    def _resolve_retention_days(self) -> int:
        if self._retention_days is not None:
            return self._retention_days
        return int(getattr(settings, "LOG_RETENTION_DAYS", 14))

    def get_file_path(self, current_dt: Optional[datetime.datetime] = None) -> Path:
        dt = current_dt or datetime.datetime.now().astimezone()
        date_str = dt.strftime("%Y-%m-%d")
        return self._resolve_log_dir() / f"{self.prefix}_{date_str}.jsonl"

    def write(self, record: Dict[str, Any], now: Optional[datetime.datetime] = None) -> Path:
        """Sanitize and append a single JSON record to today's JSONL file."""
        current_dt = now or datetime.datetime.now().astimezone()
        date_str = current_dt.strftime("%Y-%m-%d")
        target_dir = self._resolve_log_dir()
        file_path = target_dir / f"{self.prefix}_{date_str}.jsonl"

        line = json.dumps(sanitize_sensitive_data(record), ensure_ascii=False, default=str)

        with self._lock:
            target_dir.mkdir(parents=True, exist_ok=True)
            with open(file_path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")

            cleanup_key = (str(target_dir.resolve()), date_str)
            if self._last_cleanup_key != cleanup_key:
                self._cleanup_old_files(target_dir, current_dt.date())
                self._last_cleanup_key = cleanup_key

        return file_path

    def _cleanup_old_files(self, target_dir: Path, current_date: datetime.date) -> None:
        """Delete daily JSONL files older than LOG_RETENTION_DAYS."""
        retention_days = self._resolve_retention_days()
        if retention_days <= 0:
            return

        prefix_with_sep = f"{self.prefix}_"
        for candidate in target_dir.glob(f"{self.prefix}_*.jsonl"):
            stem = candidate.stem
            if not stem.startswith(prefix_with_sep):
                continue
            date_part = stem[len(prefix_with_sep):]
            try:
                file_date = datetime.date.fromisoformat(date_part)
            except ValueError:
                continue
            if (current_date - file_date).days >= retention_days:
                try:
                    candidate.unlink()
                except OSError:
                    pass


class DailyJsonlLogHandler(logging.Handler):
    """Logging handler that writes structured application log records to daily JSONL files."""

    def __init__(self, prefix: str = "app") -> None:
        super().__init__(level=logging.INFO)
        self._writer = DailyJsonlWriter(prefix=prefix)

    def emit(self, record: logging.LogRecord) -> None:
        if not getattr(settings, "ENABLE_FILE_APP_LOGGING", True):
            return
        try:
            ts = datetime.datetime.fromtimestamp(record.created).astimezone().isoformat()
            payload: Dict[str, Any] = {
                "timestamp": ts,
                "level": record.levelname,
                "logger": record.name,
                "request_id": getattr(record, "request_id", request_id_var.get()),
                "session_id": getattr(record, "session_id", session_id_var.get()),
                "message": record.getMessage(),
            }
            if record.exc_info:
                formatter = logging.Formatter()
                payload["exception"] = formatter.formatException(record.exc_info)
            self._writer.write(payload)
        except Exception:
            self.handleError(record)


# Inject request_id and session_id onto every LogRecord (including third-party libraries)
_base_record_factory = logging.getLogRecordFactory()
if not getattr(_base_record_factory, "_chatbot_context_wrapped", False):
    def _context_record_factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = _base_record_factory(*args, **kwargs)
        if not hasattr(record, "request_id"):
            record.request_id = request_id_var.get()
        if not hasattr(record, "session_id"):
            record.session_id = session_id_var.get()
        return record

    _context_record_factory._chatbot_context_wrapped = True  # type: ignore[attr-defined]
    logging.setLogRecordFactory(_context_record_factory)


_CONSOLE_FORMAT = "%(asctime)s [%(levelname)s] [req=%(request_id)s] %(name)s: %(message)s"

# Configure structured console + daily JSONL file logging
_console_handler = logging.StreamHandler(sys.stdout)
_console_handler.setLevel(logging.INFO)
_console_handler.setFormatter(logging.Formatter(_CONSOLE_FORMAT))

_app_jsonl_handler = DailyJsonlLogHandler(prefix="app")

logger = logging.getLogger("chatbot")
logger.setLevel(logging.INFO)
if not logger.handlers:
    logger.addHandler(_console_handler)
    logger.addHandler(_app_jsonl_handler)
logger.propagate = False

# Also configure root logger with force=True for any other loggers
_root_console_handler = logging.StreamHandler(sys.stdout)
_root_console_handler.setLevel(logging.INFO)
_root_console_handler.setFormatter(logging.Formatter(_CONSOLE_FORMAT))

logging.basicConfig(
    level=logging.INFO,
    format=_CONSOLE_FORMAT,
    handlers=[_root_console_handler, _app_jsonl_handler],
    force=True,
)


def log_request_received(session_id: str, message: str):
    logger.info(f"[REQUEST_RECEIVED] Session: {session_id} | Message: '{message}'")


def log_intent_detected(session_id: str, intent: str, confidence: float = 1.0):
    logger.info(f"[INTENT_DETECTED] Session: {session_id} | Intent: {intent}")


def log_entities_extracted(session_id: str, entities: Dict[str, Any]):
    logger.info(f"[ENTITIES_EXTRACTED] Session: {session_id} | Entities: {entities}")


def log_tool_selected(session_id: str, tool_name: str):
    logger.info(f"[TOOL_SELECTED] Session: {session_id} | Tool: {tool_name}")


def log_api_call(session_id: str, url: str, payload: Dict[str, Any]):
    safe_payload = sanitize_sensitive_data(payload)
    logger.info(f"[API_CALL] Session: {session_id} | URL: {url} | Payload: {safe_payload}")


def log_api_response(session_id: str, duration: float, status_code: int):
    logger.info(f"[API_RESPONSE] Session: {session_id} | Status: {status_code} | Duration: {duration:.3f}s")


def log_error(session_id: str, error_type: str, message: str, details: Any = None):
    safe_details = sanitize_sensitive_data(details)
    logger.error(f"[ERROR] Session: {session_id} | Type: {error_type} | Message: {message} | Details: {safe_details}")
