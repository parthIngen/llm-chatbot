import time
import uuid
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, status, HTTPException
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.middleware.cors import CORSMiddleware
from app.api.chat import router as chat_router
from app.config import settings
from app.utils.logger import logger, set_request_context, reset_request_context
from app.utils.request_logger import (
    get_current_trace,
    reset_request_trace,
    start_request_trace,
    write_request_trace,
)
from app.llm.client import close_shared_client

@asynccontextmanager
async def lifespan(app: FastAPI):
    if getattr(settings, "ENABLE_SEMANTIC_CLASSIFIER", True):
        try:
            logger.info("Initializing SemanticClassifier during application startup...")
            from app.nlp.semantic_classifier import get_semantic_classifier
            get_semantic_classifier()
            logger.info("SemanticClassifier initialized and embeddings cached.")
        except Exception as e:
            logger.error(f"Failed to initialize SemanticClassifier: {e}")
    yield
    await close_shared_client()

app = FastAPI(
    title=settings.APP_NAME,
    description="Scalable Clean Architecture backend for a Domain Chatbot with local LLM and external API capabilities.",
    version="1.0.0",
    lifespan=lifespan
)

# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routes
app.include_router(chat_router, prefix="/api/v1")


@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    ctx_tokens = set_request_context(request_id=request_id)

    should_trace = (
        request.url.path.startswith("/api/")
        and request.method != "OPTIONS"
    )
    trace = None
    trace_token = None
    t_start = time.perf_counter()

    if should_trace:
        client_ip = request.client.host if request.client else None
        trace, trace_token = start_request_trace(
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            client_ip=client_ip,
        )

    try:
        response = await call_next(request)
        if trace is not None:
            trace.status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    except Exception as exc:
        if trace is not None:
            trace.status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
            trace.record_exception(exc)
        raise
    finally:
        if trace is not None:
            trace.total_http_ms = (time.perf_counter() - t_start) * 1000.0
            await write_request_trace(trace)
        if trace_token is not None:
            reset_request_trace(trace_token)
        reset_request_context(ctx_tokens)

@app.get("/")
async def root():
    return RedirectResponse(url="/docs")

@app.get("/health")
async def health_check():
    return {"status": "healthy", "app": settings.APP_NAME}

# Global exception handlers
@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    trace = get_current_trace()
    if trace is not None:
        trace.status_code = exc.status_code
        if trace.error is None:
            trace.record_exception(exc, include_traceback=False)
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail}
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    trace = get_current_trace()
    if trace is not None:
        trace.status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
        trace.error = {
            "type": "RequestValidationError",
            "message": "Request validation failed",
            "details": exc.errors(),
        }
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": exc.errors()}
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    trace = get_current_trace()
    if trace is not None:
        trace.status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
        trace.record_exception(exc)
    logger.exception(f"Unhandled exception occurred: {str(exc)}")
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "An internal server error occurred."}
    )
