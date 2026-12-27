"""
ChemShield AI: FastAPI Application Server.

Provides REST and Server-Sent Events (SSE) endpoints for:
- Automated OSHA compliance auditing and risk assessment
- Live streaming execution traces and diagnostic logs
- Context-aware multi-turn chemical safety Copilot chat
- Full 16-section GHS Safety Data Sheet (SDS) PDF generation
- Example laboratory formulation scenario catalogs

Architecture:
- Asynchronous non-blocking route handlers powered by FastAPI and Uvicorn
- Real-time logging dispatch via thread-safe QueueHandler and BufferHandler
- Strict input validation and sanitization using Pydantic V2 schemas
"""

import asyncio
import contextvars
import json
import logging
import os
import re
import uuid

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.agents.supervisor import run_supervisor
from src.api.limits import enforce_usage_limit
from src.core.copilot import copilot_chat
from src.core.logger import logger
from src.core.models import Intent
from src.infrastructure.pdf_generator import generate_sds_pdf

# Swagger and ReDoc are for local development only; visitors get the /api page.
_DOCS_ON = os.getenv("ENV", "development") != "production"
app = FastAPI(
    title="ChemShield AI",
    description="Chemical safety checks and draft safety data sheets.",
    version="2.0.0",
    docs_url="/docs" if _DOCS_ON else None,
    redoc_url="/redoc" if _DOCS_ON else None,
    openapi_url="/openapi.json" if _DOCS_ON else None,
)

ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "http://localhost:7860,http://127.0.0.1:7860").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in ALLOWED_ORIGINS],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

@app.middleware("http")
async def add_no_cache_header(request, call_next):
    """Ensure static assets are never cached during development or live evaluation."""
    response = await call_next(request)
    if request.url.path.startswith("/static"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

os.makedirs("static", exist_ok=True)
os.makedirs("assets/pictograms", exist_ok=True)

app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount("/assets", StaticFiles(directory="assets"), name="assets")

@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    """Favicon endpoint returning HTTP 204 No Content."""
    return Response(status_code=204)

MAX_INPUT_LENGTH = int(os.getenv("MAX_INPUT_LENGTH", "2000"))
GENERIC_ERROR = "The request could not be completed. Please try again."

# The logger is shared by all requests, so each log handler only accepts records
# from its own request. Without this, visitors see each other's formulations.
_request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")


@app.get("/healthz", include_in_schema=False)
async def healthz():
    """Health check for the hosting platform."""
    return {"status": "ok"}

class AuditRequest(BaseModel):
    """Request payload schema for compliance auditing and SDS generation."""
    user_input: str = Field(description="Lab formulation note or chemical input text")
    intent: Intent = Field(default=Intent.AUDIT, description="Action intent: 'audit', 'sds', 'full', or 'audit_and_sds'")
    region: str = Field(default="US", max_length=32, description="Regulatory jurisdiction region (e.g. US, EU, JP)")
    language: str = Field(default="en", max_length=32, description="Output language (e.g. en, es, fr, de, ja)")


class ChatRequest(BaseModel):
    """Request payload schema for multi-turn Copilot conversations."""
    message: str = Field(max_length=2000, description="User prompt or safety inquiry")
    history: list = Field(default_factory=list, max_length=20, description="Prior conversation message turns")
    formulation_context: str | None = Field(
        default=None,
        max_length=4000,
        description="Last audited formulation text, injected into copilot system prompt for contextual awareness."
    )
    audit_summary: str | None = Field(
        default=None,
        max_length=1000,
        description="Summary sentence from the last audit run, provided as context to the copilot."
    )


@app.get("/", response_class=HTMLResponse)
@app.get("/app", response_class=HTMLResponse)
async def serve_index():
    """
    Serve the Single Page Application (SPA) HTML entry point.
    
    Returns:
        HTMLResponse: Rendered static index.html or bootstrap status page.
    """
    index_path = os.path.join("static", "index.html")
    if os.path.exists(index_path):
        def _read_index() -> str:
            with open(index_path, "r", encoding="utf-8") as f:
                return f.read()
        content = await asyncio.to_thread(_read_index)
        return HTMLResponse(content=content)
    return HTMLResponse("<h1>ChemShield AI is starting up...</h1>")


def _page(name: str) -> HTMLResponse:
    with open(os.path.join("static", name), encoding="utf-8") as f:
        return HTMLResponse(f.read())


@app.get("/api", include_in_schema=False)
async def api_page():
    return _page("api.html")


@app.get("/privacy", include_in_schema=False)
async def privacy_page():
    return _page("privacy.html")


@app.get("/terms", include_in_schema=False)
async def terms_page():
    return _page("terms.html")


_EXAMPLE_SCENARIOS = {
    "rejected_benzene": {
        "title": "REJECTED: Benzene + Unsafe Soda Lime Glass",
        "input": "Formula B: 94% Water, 6% Benzene. Heat the mixture to 120°C in a soda lime glass beaker.",
    },
    "approved_ipa": {
        "title": "APPROVED: Safe Isopropanol Solvents",
        "input": "Mix 70% Isopropanol and 30% Water. Store in a polypropylene container at 25°C.",
    },
    "partial_toluene": {
        "title": "REVIEW_REQUIRED: Toluene & Acetone Exposure Warning",
        "input": "Formulation: 500 ppm Toluene, 800 ppm Acetone. Heated to 90°C in a polypropylene container.",
    },
    "chloroform_web": {
        "title": "Web Fallback: Chloroform Lookup",
        "input": "Formula X: 50% Chloroform. Store at 25°C in a borosilicate glass beaker.",
    },
    "typo_auto_correct": {
        "title": "Auto Correction: Fuzzy Match (benzen -> Benzene)",
        "input": "Note: Contains 6% benzen. Heated to 50°C in a borosilicate glass beaker.",
    },
    "cas_number_input": {
        "title": "CAS number",
        "input": "Formulation: CAS 71-43-2 at 0.5 ppm in 99.9% Water. Store at 25°C in a polypropylene container.",
    },
}


@app.get("/api/v1/examples")
async def get_examples():
    """
    Retrieve pre-configured benchmark scenario catalog for UI demonstration.
    
    Returns:
        JSONResponse: Dictionary of preset test scenarios with titles and input texts.
    """
    return JSONResponse(content=_EXAMPLE_SCENARIOS)


@app.post("/api/v1/audit", dependencies=[Depends(enforce_usage_limit)])
async def audit_endpoint(req: AuditRequest):
    """
    Execute a synchronous compliance audit and risk assessment pipeline run.

    Attaches a thread-scoped buffer handler to capture diagnostic log output
    and bundles logs into the final JSON payload.

    Args:
        req (AuditRequest): Audit configuration, input text, region, and language.

    Returns:
        JSONResponse: Serialized AgentRunResult including compliance report and logs.

    Raises:
        HTTPException: 400 if input is empty or exceeds character limits; 500 on execution failure.
    """
    if not req.user_input or not req.user_input.strip():
        raise HTTPException(status_code=400, detail="Formulation input text cannot be empty.")
    if len(req.user_input.strip()) > MAX_INPUT_LENGTH:
        raise HTTPException(status_code=400, detail=f"Input text exceeds maximum length of {MAX_INPUT_LENGTH} characters.")

    _request_id.set(uuid.uuid4().hex)
    log_buffer: list[str] = []
    handler = _make_buffer_handler(log_buffer)
    logger.addHandler(handler)
    try:
        result = await run_supervisor(req.user_input.strip(), intent=req.intent, region=req.region, language=req.language)
        payload = result.model_dump()
        payload["logs"] = log_buffer[:]
        return JSONResponse(content=payload)
    except Exception as e:
        logger.error(f"audit_endpoint error: {e}")
        raise HTTPException(status_code=500, detail=GENERIC_ERROR)
    finally:
        logger.removeHandler(handler)


@app.post("/api/v1/stream", dependencies=[Depends(enforce_usage_limit)])
async def stream_audit_post(req: AuditRequest):
    """The same stream as the GET route, with the note in the body so it stays out of URLs."""
    return await stream_audit_endpoint(req.user_input, req.intent, req.region, req.language)


@app.get("/api/v1/stream", dependencies=[Depends(enforce_usage_limit)])
async def stream_audit_endpoint(input_text: str, intent: Intent = Intent.AUDIT, region: str = "US", language: str = "en"):
    """
    Stream live execution trace steps and diagnostic logs via Server-Sent Events (SSE).

    Attaches a per-request QueueHandler to the shared logger to stream log events
    to the UI in real time as each agent executes.

    Args:
        input_text (str): Lab formulation text.
        intent (Intent): Workflow intent ('audit', 'sds', 'full', 'audit_and_sds').
        region (str): Target regulatory jurisdiction (e.g., 'US', 'EU').
        language (str): Output language code (e.g., 'en', 'es').

    Returns:
        StreamingResponse: SSE stream emitting 'start', 'log', 'step', 'result', and 'error' events.

    Raises:
        HTTPException: 400 if input text is empty or exceeds MAX_INPUT_LENGTH.
    """
    if not input_text or not input_text.strip():
        raise HTTPException(status_code=400, detail="Input text required.")
    if len(input_text.strip()) > MAX_INPUT_LENGTH:
        raise HTTPException(status_code=400, detail=f"Input text exceeds maximum length of {MAX_INPUT_LENGTH} characters.")

    # =========================================================================
    # WORKFLOW STAGE: REAL-TIME TELEMETRY & SSE STREAMING DISPATCH
    # 1. Attaches a thread-safe QueueHandler to capture runtime log messages.
    # 2. Emits an initial 'start' handshake event over the HTTP SSE stream.
    # 3. Spawns the supervisor orchestration pipeline as an asynchronous background task.
    # 4. Streams live logs ('log' events) and keep-alive heartbeats to the UI.
    # 5. Emits structured execution traces ('step' events) and final results ('result' event).
    # 6. Cleans up handlers and terminates the stream cleanly.
    # =========================================================================
    _request_id.set(uuid.uuid4().hex)
    log_queue: asyncio.Queue[str | None] = asyncio.Queue()
    loop = asyncio.get_running_loop()
    queue_handler = _make_queue_handler(log_queue, loop)
    logger.addHandler(queue_handler)

    async def event_generator():
        yield _sse("start", {"message": f"Initializing ChemShield AI pipeline (intent='{intent}', region='{region}', lang='{language}')..."})

        result_holder: dict = {}
        error_holder: dict = {}

        async def run_pipeline():
            try:
                result = await run_supervisor(input_text.strip(), intent=intent, region=region, language=language)
                result_holder["result"] = result
            except Exception as exc:
                logger.error(f"stream pipeline error: {exc}")
                error_holder["error"] = GENERIC_ERROR
            finally:
                logger.removeHandler(queue_handler)
                await log_queue.put(None)  # sentinel

        task = asyncio.create_task(run_pipeline())

        # Stream log lines until sentinel
        while True:
            try:
                msg = await asyncio.wait_for(log_queue.get(), timeout=120.0)
                if msg is None:
                    break
                yield _sse("log", {"message": msg})
            except asyncio.TimeoutError:
                yield _sse("heartbeat", {"message": "Pipeline running..."})

        await task

        if error_holder:
            yield _sse("error", {"error": error_holder["error"]})
            return

        result = result_holder.get("result")
        if not result:
            yield _sse("error", {"error": "No result returned from pipeline."})
            return

        # Stream trace steps with brief animation delay
        for step in result.trace:
            yield _sse("step", step.model_dump())
            await asyncio.sleep(0.04)

        payload = result.model_dump()
        yield _sse("result", payload)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


_SANITISE_CONTEXT_PATTERN = re.compile(r"[<>{}\[\]]")


@app.post("/api/v1/chat", dependencies=[Depends(enforce_usage_limit)])
async def chat_endpoint(req: ChatRequest):
    """
    Handle multi-turn interactive Copilot chat conversations.

    Injects active formulation context and audit summaries into the reasoning
    context, grounding answers against OSHA regulatory guidelines and PubChem data.

    Args:
        req (ChatRequest): Incoming user message, conversation history, and optional context.

    Returns:
        JSONResponse: Copilot response, latency metrics, and grounding precision scores.

    Raises:
        HTTPException: 400 if message is empty; 500 on server error.
    """
    if not req.message or not req.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty.")
    
    sanitised_context = None
    if req.formulation_context:
        sanitised_context = _SANITISE_CONTEXT_PATTERN.sub("", req.formulation_context)[:500]

    try:
        res_dict = await copilot_chat(
            message=req.message.strip(),
            history=req.history,
            formulation_context=sanitised_context,
            audit_summary=req.audit_summary,
        )
        return JSONResponse(content=res_dict)
    except Exception as e:
        logger.error(f"chat_endpoint error: {e}")
        raise HTTPException(status_code=500, detail=GENERIC_ERROR)


@app.post("/api/v1/sds/pdf", dependencies=[Depends(enforce_usage_limit)])
async def download_sds_pdf(req: AuditRequest):
    """
    Generate and stream a publication-grade 16-section GHS Safety Data Sheet PDF.

    Executes full multi-agent authoring and validation, appending safety banners
    for non-compliant or reflection-flagged formulations.

    Args:
        req (AuditRequest): Request parameters with formulation text, region, and language.

    Returns:
        Response: Binary application/pdf stream with Content-Disposition attachment header.

    Raises:
        HTTPException: 400 on empty input or SDS generation failure; 500 on internal errors.
    """
    if not req.user_input or not req.user_input.strip():
        raise HTTPException(status_code=400, detail="Input text cannot be empty.")
    if len(req.user_input) > MAX_INPUT_LENGTH:
        raise HTTPException(status_code=400, detail=f"Input text exceeds maximum length of {MAX_INPUT_LENGTH} characters.")

    try:
        result = await run_supervisor(
            req.user_input.strip(),
            intent=Intent.FULL,
            region=req.region,
            language=req.language
        )
        if not result.sds_document:
            raise HTTPException(status_code=400, detail="Could not generate SDS document for this formulation.")

        warning_notes = []
        if result.compliance_report.boundary_warnings:
            warning_notes.extend(result.compliance_report.boundary_warnings)
        if not result.reflection_passed:
            warning_notes.append("The automatic proofread found gaps in this sheet. A safety professional must check it.")

        seen = set()
        unique_notes = []
        for note in warning_notes:
            if note and note not in seen:
                seen.add(note)
                unique_notes.append(note)

        warning_msg = "\n• ".join(unique_notes) if unique_notes else None
        if warning_msg and not warning_msg.startswith("• "):
            warning_msg = "• " + warning_msg

        pdf_bytes = generate_sds_pdf(result.sds_document, warning_banner=warning_msg)
        safe_name = re.sub(r'[^a-zA-Z0-9_-]', '_', result.sds_document.product_name)
        filename = f"SDS_{safe_name}.pdf"

        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'}
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"download_sds_pdf error: {e}")
        raise HTTPException(status_code=500, detail=GENERIC_ERROR)


# ── Internal logging and SSE helpers ──────────────────────────────────────────

def _sse(event: str, data: dict) -> str:
    """
    Format a Server-Sent Event frame.

    Args:
        event (str): Event name identifier (e.g. 'log', 'step', 'result').
        data (dict): Payload dictionary serialized as JSON.

    Returns:
        str: Standard SSE formatted text chunk.
    """
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def _make_buffer_handler(target: list[str]) -> logging.Handler:
    """
    Create a lightweight logging Handler that appends records to an in-memory list.

    Args:
        target (list[str]): Mutable list receiving formatted log strings.

    Returns:
        logging.Handler: Configured logging handler.
    """
    class _BufferHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            target.append(self.format(record))

    h = _BufferHandler()
    owner = _request_id.get()
    h.addFilter(lambda record: _request_id.get() == owner)
    h.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)s - %(message)s", "%H:%M:%S"))
    return h


def _make_queue_handler(queue: asyncio.Queue, loop: asyncio.AbstractEventLoop) -> logging.Handler:
    """
    Create a thread-safe logging Handler that pushes records into an asyncio Queue.

    Args:
        queue (asyncio.Queue): Target queue receiving formatted log messages.
        loop (asyncio.AbstractEventLoop): Event loop on which queue operations are scheduled.

    Returns:
        logging.Handler: Thread-safe queue logging handler.
    """
    class _QueueHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            msg = self.format(record)
            try:
                loop.call_soon_threadsafe(queue.put_nowait, msg)
            except (asyncio.QueueFull, RuntimeError) as e:
                logger.debug(f"QueueHandler dropped log: {e}")

    h = _QueueHandler()
    owner = _request_id.get()
    h.addFilter(lambda record: _request_id.get() == owner)
    h.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)s - %(message)s", "%H:%M:%S"))
    return h
