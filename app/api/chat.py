import os
import time
import re
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from app.schemas.request import ChatMessageRequest
from app.schemas.response import ChatMessageResponse
from app.llm.intent_detector import (
    IntentDetector,
    IntentDetectorError,
    is_included_cancel_trips_query,
    check_has_valid_trip_status_filter,
    check_history_has_valid_status,
    should_ask_running_trips_clarification,
)
from app.llm.response_generator import ResponseGenerator
from app.tools.router import ToolRouter, UnsupportedIntentError
from app.services.excel_service import generate_trips_excel, EXPORTS_DIR
from app.utils.logger import log_request_received, log_error, logger, set_request_context, reset_request_context
from app.utils.query_preprocessor import normalize_query_text
from app.utils.request_logger import get_current_trace
from app.llm.client import LLMRateLimitError
from app.nlp.routing_engine import get_routing_engine, RouteTier
from app.query_builder.query_normalizer import execute_top_n_combined
from app.config import settings

router = APIRouter()

# Dependency injection helpers
def get_intent_detector() -> IntentDetector:
    return IntentDetector()

def get_tool_router() -> ToolRouter:
    return ToolRouter()

def is_greeting(message: str) -> bool:
    clean_msg = message.strip().lower()
    pattern = r"^(hi|hello|hey|greetings|good\s+(morning|afternoon|evening))(\s+(there|chatbot|bot|assistant))?[?.!]*$"
    return bool(re.match(pattern, clean_msg))

def get_response_generator() -> ResponseGenerator:
    return ResponseGenerator()

def render_download_card_html(download_url: str, record_count: int = 0) -> str:
    count_badge = f'<span style="background: #e0e7ff; color: #3730a3; font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 9999px;">{record_count:,} trips</span>' if record_count > 0 else ''
    
    return (
        f'<div style="margin-top: 12px; padding: 14px 16px; background: #ffffff; border: 1px solid #e2e8f0; '
        f'border-left: 4px solid #10b981; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.04); '
        f'display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px;">'
        f'<div style="display: flex; align-items: center; gap: 12px;">'
        f'<div style="width: 38px; height: 38px; border-radius: 8px; background: #ecfdf5; display: flex; align-items: center; justify-content: center; font-size: 20px;">📊</div>'
        f'<div>'
        f'<div style="display: flex; align-items: center; gap: 8px;">'
        f'<span style="font-size: 14px; font-weight: 600; color: #1e293b;">Trips Excel Report</span>'
        f'{count_badge}'
        f'</div>'
        f'<div style="font-size: 12px; color: #64748b; margin-top: 2px;">Formatted spreadsheet (.xlsx) ready to export</div>'
        f'</div>'
        f'</div>'
        f'<a href="{download_url}" target="_blank" download style="display: inline-flex; align-items: center; gap: 6px; '
        f'background: linear-gradient(135deg, #10b981 0%, #059669 100%); color: #ffffff; text-decoration: none; '
        f'font-size: 13px; font-weight: 600; padding: 8px 16px; border-radius: 6px; box-shadow: 0 2px 6px rgba(16, 185, 129, 0.3);">'
        f'<span>Download Excel</span>'
        f'<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">'
        f'<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path>'
        f'<polyline points="7 10 12 15 17 10"></polyline>'
        f'<line x1="12" y1="15" x2="12" y2="3"></line>'
        f'</svg>'
        f'</a>'
        f'</div>'
    )

@router.get("/download/{filename}")
async def download_file(filename: str):
    """
    Serves generated Excel files (.xlsx) for direct frontend download.
    """
    safe_filename = os.path.basename(filename)
    file_path = os.path.join(EXPORTS_DIR, safe_filename)
    if not os.path.exists(file_path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Requested file not found or has expired."
        )
    return FileResponse(
        path=file_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=safe_filename
    )

def _record_chat_response(
    resp: ChatMessageResponse,
    record_count: Optional[int] = None,
) -> ChatMessageResponse:
    trace = get_current_trace()
    if trace is not None:
        trace.intent = resp.intent
        trace.source = resp.source
        trace.llm_status = resp.llm_status
        trace.entities = resp.entities
        trace.query_payload = resp.query_payload
        trace.reply = resp.reply
        trace.download_url = resp.download_url
        trace.debug = resp.debug
        trace.record_count = record_count
        trace.api_data = resp.data
    return resp


@router.post("/chat", response_model=ChatMessageResponse)
async def chat_endpoint(
    http_request: Request,
    request: ChatMessageRequest,
    intent_detector: IntentDetector = Depends(get_intent_detector),
    tool_router: ToolRouter = Depends(get_tool_router),
    response_generator: ResponseGenerator = Depends(get_response_generator)
):
    t_chat_start = time.perf_counter()
    session_tokens = set_request_context(session_id=request.session_id)
    trace = get_current_trace()
    if trace is not None:
        trace.session_id = request.session_id
        trace.message = request.message
        trace.history_count = len(request.history)
    try:
        session_id = request.session_id
        log_request_received(session_id, request.message)
        
        t_prep_start = time.perf_counter()
        # Check if message is a simple greeting
        if is_greeting(request.message):
            reply = "I am Secutrak AI chatbot ,I am here to resolve your queries kindly ask me question about trips,"
            total_duration = time.perf_counter() - t_chat_start
            return _record_chat_response(ChatMessageResponse(
                reply=reply,
                intent="greeting",
                source="rule",
                llm_status="bypassed",
                debug={
                    "source": "rule",
                    "mode": "greeting",
                    "llm_attempted": False,
                    "error": None,
                    "timings": {
                        "total_chat_time": round(total_duration, 4)
                    }
                },
                entities={},
                data=None,
                download_url=None,
                query_payload=None
            ))

        # Check if message asks whether cancelled trips were included
        if is_included_cancel_trips_query(request.message):
            has_valid = check_history_has_valid_status(request.history)
            if has_valid is None:
                prev_user_msg = None
                for h in reversed(request.history):
                    role = getattr(h, "role", None) or (h.get("role") if isinstance(h, dict) else None)
                    content = getattr(h, "content", None) or (h.get("content") if isinstance(h, dict) else None)
                    if role == "user" and content and not is_included_cancel_trips_query(content):
                        prev_user_msg = content
                        break
                if prev_user_msg:
                    try:
                        prev_extraction = await intent_detector.detect(
                            message=prev_user_msg,
                            history=[],
                            session_id=session_id
                        )
                        prev_filters = prev_extraction.get("entities", {}).get("filters", [])
                        has_valid = check_has_valid_trip_status_filter(prev_filters)
                    except Exception:
                        has_valid = False
                else:
                    has_valid = False

            reply = "no" if has_valid else "yes"
            total_duration = time.perf_counter() - t_chat_start
            return _record_chat_response(ChatMessageResponse(
                reply=reply,
                intent="cancel_trips_check",
                source="rule",
                llm_status="bypassed",
                debug={
                    "source": "rule",
                    "mode": "cancel_trips_check",
                    "llm_attempted": False,
                    "error": None,
                    "timings": {
                        "total_chat_time": round(total_duration, 4)
                    }
                },
                entities={"has_valid_trip_status": has_valid, "reply": reply},
                data=None,
                download_url=None,
                query_payload=None
            ))
        
        query_preprocessing_time = time.perf_counter() - t_prep_start

        # 1. Semantic Query Understanding & Routing (Runs in Shadow or Active Mode)
        t_semantic_start = time.perf_counter()
        semantic_decision = None
        if getattr(settings, "ENABLE_SEMANTIC_CLASSIFIER", True):
            try:
                routing_engine = get_routing_engine()
                semantic_decision = routing_engine.route(
                    message=request.message,
                    history=[h.model_dump() for h in request.history[-3:]],
                    session_id=session_id
                )
            except Exception as sem_err:
                log_error(session_id, "SEMANTIC_ROUTING_ERROR", str(sem_err))
        semantic_pipeline_time = time.perf_counter() - t_semantic_start

        # Determine whether to execute via Semantic Hybrid or Legacy Path
        routing_mode = getattr(settings, "SEMANTIC_ROUTING_MODE", "shadow").lower()
        use_semantic_hybrid = (
            routing_mode in ("hybrid", "semantic_first")
            and semantic_decision is not None
            and (
                semantic_decision.tier in (RouteTier.HIGH, RouteTier.MEDIUM)
                and semantic_decision.validation.is_valid
                and semantic_decision.api_payload is not None
            )
        )

        t_intent_start = time.perf_counter()
        if use_semantic_hybrid and semantic_decision is not None and semantic_decision.api_payload is not None:
            # Semantic Hybrid Fast Path (Bypasses LLM)
            intent = semantic_decision.intent
            entities = semantic_decision.api_payload
            source = "semantic_hybrid"
            llm_status = "bypassed"
            debug_info = {
                "source": "semantic_hybrid",
                "llm_status": "bypassed",
                "tier": semantic_decision.tier.value,
                "confidence": semantic_decision.confidence,
                "semantic": semantic_decision.to_dict(),
            }
        elif routing_mode in ("hybrid", "semantic_first") and semantic_decision and semantic_decision.tier == RouteTier.AMBIGUOUS:
            # Ambiguous query: ask user for clarification
            reply = semantic_decision.clarification_prompt or "Could you please clarify your request?"
            total_duration = time.perf_counter() - t_chat_start
            return _record_chat_response(ChatMessageResponse(
                reply=reply,
                intent="ambiguous_query",
                source="semantic_hybrid",
                llm_status="bypassed",
                debug={
                    "source": "semantic_hybrid",
                    "mode": "ambiguous_clarification",
                    "semantic": semantic_decision.to_dict(),
                    "timings": {
                        "total_chat_time": round(total_duration, 4),
                        "semantic_pipeline_time": round(semantic_pipeline_time, 4),
                    }
                },
                entities={},
                data=None,
                download_url=None,
                query_payload=None
            ))
        else:
            # Legacy Path (Shadow mode or fallback)
            try:
                extraction = await intent_detector.detect(
                    message=request.message,
                    history=[h.model_dump() for h in request.history[-3:]],
                    session_id=session_id
                )
            except IntentDetectorError as ide:
                log_error(session_id, "INTENT_DETECTION_ERROR", str(ide))
                if trace is not None:
                    trace.record_exception(ide, include_traceback=False)
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"Intent detection service error: {str(ide)}"
                )

            intent = extraction.get("intent", "unknown")
            entities = extraction.get("entities", {})
            source = extraction.get("source", "llm")
            llm_status = extraction.get("llm_status", "success")
            debug_info = extraction.get("debug", {
                "source": source,
                "llm_status": llm_status
            })

            # Record shadow comparison for telemetry
            if semantic_decision:
                debug_info["semantic_shadow"] = semantic_decision.to_dict()
                logger.info(
                    "Semantic Shadow Mode | session=%s | legacy_intent=%s vs semantic_intent=%s (conf=%.4f, tier=%s, latency=%.2fms)",
                    session_id, intent, semantic_decision.intent, semantic_decision.confidence,
                    semantic_decision.tier.value, semantic_decision.timings.get("total_routing_ms", 0.0)
                )

        intent_detection_time = time.perf_counter() - t_intent_start

        # If LLM classified intent as unknown/unrecognized, raise or return generic response
        if intent == "unknown":
            reply = "I'm sorry, I could not understand your request. Could you please rephrase it?"
            return _record_chat_response(ChatMessageResponse(
                reply=reply,
                intent=intent,
                source=source,
                llm_status=llm_status,
                debug=debug_info,
                entities=entities,
                data=None,
                download_url=None,
                query_payload=entities if entities else None
            ))

        normalized_message = normalize_query_text(request.message)

        # Check if we should ask for clarification between closed/completed and current running trips
        if intent == "trip_report" and should_ask_running_trips_clarification(normalized_message):
            is_answering_clarification = False
            if request.history:
                last_msg = request.history[-1]
                last_content = last_msg.content.lower() if hasattr(last_msg, "content") else (last_msg.get("content", "").lower() if isinstance(last_msg, dict) else "")
                if "are you asking about closed and completed or current running" in last_content or "cloased and completed" in last_content:
                    is_answering_clarification = True

            if not is_answering_clarification:
                reply = "Are you asking about closed and completed or current running (unclosed trips) trips?"
                return _record_chat_response(ChatMessageResponse(
                    reply=reply,
                    intent=intent,
                    source=source,
                    llm_status=llm_status,
                    debug=debug_info,
                    entities=entities,
                    data=None,
                    download_url=None,
                    query_payload=entities if entities else None
                ))

        # Validate date range for trip report intent
        if intent == "trip_report":
            has_start_date = False
            has_end_date = False
            filters = entities.get("filters", [])

            # Check if this is a currently-active/live trip query (tripStatus = "Active" or "Running").
            # Active trips are live by definition and do not require a historical date range.
            is_past_running = bool(re.search(r'\b(?:was\s+running|were\s+running|had\s+been\s+running|operated)\b', normalized_message.lower()))
            is_active_trip_query = (not is_past_running) and (
                any(
                    isinstance(f, dict)
                    and f.get("field") == "tripStatus"
                    and str(f.get("value", "")).lower() in ("running", "active")
                    for f in filters
                ) or bool(re.search(
                    r'\b(?:in[\s-]transit|transit|running|currently\s+active'
                    r'|sfc[\s-]+network[\s-]+schedule|sfc[\s-]+schedule)\b',
                    normalized_message.lower()
                ))
            )

            is_shipment_find = (
                entities.get("operation") == "find"
                or any(isinstance(f, dict) and f.get("field") in ("shipmentNo", "shipment_no") for f in filters)
            )

            if not is_active_trip_query and not is_shipment_find:
                for f in filters:
                    if isinstance(f, dict) and f.get("field") == "runDate":
                        op = f.get("operator")
                        if op == "gte":
                            has_start_date = True
                        elif op == "lte":
                            has_end_date = True

                if not (has_start_date and has_end_date):
                    reply = "Please provide the date range (start date and end date) for the trips."
                    return _record_chat_response(ChatMessageResponse(
                        reply=reply,
                        intent=intent,
                        source=source,
                        llm_status=llm_status,
                        debug=debug_info,
                        entities=entities,
                        data=None,
                        download_url=None,
                        query_payload=entities if entities else None
                    ))

        # 2. Tool Execution
        t_api_start = time.perf_counter()
        try:
            api_data = await tool_router.route_and_execute(
                intent=intent,
                entities=entities,
                access_token=request.AccessToken,
                session_id=session_id
            )
        except UnsupportedIntentError as uie:
            log_error(session_id, "UNSUPPORTED_INTENT", str(uie))
            return _record_chat_response(ChatMessageResponse(
                reply=f"I recognized the intent as '{intent}', but that capability is not enabled on this backend yet.",
                intent=intent,
                source=source,
                llm_status=llm_status,
                debug=debug_info,
                entities=entities,
                data=None,
                download_url=None,
                query_payload=entities if entities else None
            ))
        except Exception as e:
            log_error(session_id, "UNEXPECTED_SYSTEM_ERROR", str(e))
            if trace is not None:
                trace.record_exception(e)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="An unexpected error occurred while processing the request."
            )
        internal_api_time = time.perf_counter() - t_api_start

        # Post-aggregation for Top-N combined analytics
        post_agg = entities.get("_post_aggregation") if isinstance(entities, dict) else None
        if (post_agg and post_agg.get("operation") == "top_n_sum") or (intent == "top_n_combined"):
            if isinstance(api_data, list):
                dim = (post_agg.get("parameters", {}).get("dimension") if post_agg else None) or (entities.get("groupBy", ["branch"])[0] if isinstance(entities.get("groupBy"), list) and entities["groupBy"] else "branch")
                lim = (post_agg.get("parameters", {}).get("limit") if post_agg else None) or 5
                api_data = execute_top_n_combined(api_data, dimension=dim, limit=lim)

        # 3. Handle Excel Export if record list is returned
        download_url: Optional[str] = None
        records = []
        if isinstance(api_data, dict):
            curr_data = api_data
            while isinstance(curr_data, dict) and "data" in curr_data and isinstance(curr_data["data"], dict) and "data" in curr_data["data"]:
                curr_data = curr_data["data"]
            if isinstance(curr_data.get("data"), list):
                records = curr_data["data"]
            elif isinstance(curr_data.get("Report"), list):
                records = curr_data["Report"]
            elif isinstance(curr_data.get("trips"), list):
                records = curr_data["trips"]
        elif isinstance(api_data, list):
            records = api_data

        if records and len(records) > 0:
            try:
                norm_records = [{"Item": r} if not isinstance(r, dict) else r for r in records]
                selected_fields = (
                    entities.get("select")
                    if isinstance(entities, dict) and isinstance(entities.get("select"), list) and entities.get("select")
                    else None
                )
                excel_filename = generate_trips_excel(norm_records, selected_fields=selected_fields)
                base_url = str(http_request.base_url).rstrip("/")
                download_url = f"{base_url}/api/v1/download/{excel_filename}"
            except Exception as exp_err:
                log_error(session_id, "EXCEL_GENERATION_FAILED", str(exp_err))

        # 4. Response Generation
        t_resp_start = time.perf_counter()
        try:
            reply = await response_generator.generate_response(
                message=request.message,
                api_result=api_data,
                session_id=session_id,
                entities=entities
            )
        except Exception as exc:
            log_error(session_id, "RESPONSE_GEN_ERROR", str(exc))
            if isinstance(records, list) and any(isinstance(r, dict) and ("tripTypeName" in r or "tripType" in r) for r in records):
                net_cnt = sum(r.get("count", 0) for r in records if "intercity" in str(r.get("tripTypeName", "")).lower() or str(r.get("tripType")) == "1")
                loc_cnt = sum(r.get("count", 0) for r in records if "intracity" in str(r.get("tripTypeName", "")).lower() or str(r.get("tripType")) == "2")
                reply = f"Trip counts: Network (Intercity Trip) count is {net_cnt} and Local (Intracity Trip) count is {loc_cnt}."
            elif isinstance(records, list) and any(isinstance(r, dict) and "uniqueVehicleCount" in r for r in records):
                total_veh = sum(r.get("uniqueVehicleCount", 0) for r in records)
                reply = f"Total {total_veh} distinct vehicles found."
            else:
                reply = f"I found {len(records)} trip details matching your query."
        response_generation_time = time.perf_counter() - t_resp_start

        # Append plain text download link and card if download was requested or if list query returned > 10 items
        is_download_request = any(w in request.message.lower() for w in ["download", "export", "excel", "sheet", "csv", "xlsx", "file"])
        is_list_query = bool(
            re.search(r'\b(?:lis|list)\s+of\s+(?:the\s+)?vehicles?\b|\b(?:lis|list)\s+vehicles?\b|\b(?:which|show\s+all|get\s+all)\s+vehicles?\b', request.message.lower())
            or (re.search(r'\b(?:lis|list)\b', request.message.lower()) and not re.search(r'\b(?:how\s+many|count\s+of|total\s+count|count)\b', request.message.lower()))
        )
        if download_url:
            if "{DOWNLOAD_URL}" in reply:
                card_html = render_download_card_html(download_url, len(records))
                reply = reply.replace("{DOWNLOAD_URL}", f"{download_url}\n{card_html}")
            elif is_download_request or is_list_query:
                if download_url not in reply:
                    card_html = render_download_card_html(download_url, len(records))
                    reply = reply.strip() + f"\n\nDownload Excel report: {download_url}\n{card_html}"

        total_chat_time = time.perf_counter() - t_chat_start
        debug_info["timings"] = {
            "query_preprocessing_time": round(query_preprocessing_time, 4),
            "semantic_pipeline_time": round(semantic_pipeline_time, 4),
            "intent_detection_time": round(intent_detection_time, 4),
            "internal_api_time": round(internal_api_time, 4),
            "response_generation_time": round(response_generation_time, 4),
            "total_chat_time": round(total_chat_time, 4)
        }

        logger.info(
            "Chat Request Completed | session=%s | total_time=%.3fs | prep=%.3fs | intent=%.3fs (source=%s) | api=%.3fs | resp=%.3fs",
            session_id, total_chat_time, query_preprocessing_time, intent_detection_time, source, internal_api_time, response_generation_time
        )

        return _record_chat_response(
            ChatMessageResponse(
                reply=reply,
                intent=intent,
                source=source,
                llm_status=llm_status,
                debug=debug_info,
                entities=entities,
                data=api_data,
                download_url=download_url,
                query_payload=entities if entities else None
            ),
            record_count=len(records) if records else None,
        )
    except LLMRateLimitError as rle:
        if trace is not None:
            trace.record_exception(rle, include_traceback=False)
        return _record_chat_response(ChatMessageResponse(
            reply="Server is busy , please retry in a few seconds",
            intent="error",
            source="llm",
            llm_status="rate_limit_exceeded",
            debug={
                "source": "llm",
                "fallback": False,
                "llm_attempted": True,
                "llm_success": False,
                "llm_status": "rate_limit_exceeded",
                "error_type": "rate_limit_exceeded",
                "error": str(rle)
            },
            entities={},
            data=None,
            download_url=None,
            query_payload=None
        ))
    finally:
        reset_request_context(session_tokens)
