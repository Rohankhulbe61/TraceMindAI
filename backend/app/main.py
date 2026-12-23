"""FastAPI entrypoint for TraceMind AI."""

from contextlib import asynccontextmanager
import logging
import os
import threading

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    analysis,
    auth,
    consistency,
    evidence,
    face_search,
    intelligence,
    investigations,
    reports,
    system,
    timeline,
    verification,
)
from app.api import chat, sarvam_tools, evidence_extensions, transcriptions
from app.config import BASE_DIR, IS_VERCEL, settings
from app.services.analysis_job_service import poll_queue
from app.database import SessionLocal, engine, ensure_runtime_initialized
from app.services.demo_service import write_sample_files_to_disk


logger = logging.getLogger(__name__)


def _poll_ocr_queue(stopped: threading.Event) -> None:
    """Process OCR jobs in the API container while it is running."""
    from app.services.image_ocr import process_one

    while not stopped.is_set():
        try:
            if process_one(SessionLocal):
                continue
        except Exception:
            logger.exception("OCR queue polling failed")
        stopped.wait(5)


def _poll_transcriptions(stopped: threading.Event) -> None:
    from app.services.transcription_service import process_one
    while not stopped.is_set():
        try:
            if process_one(SessionLocal):
                continue
        except Exception:
            logger.exception("Transcription queue polling failed")
        stopped.wait(3)


def _preload_ml_models() -> None:
    try:
        from app.services.embedding_service import get_embedding_model
        from app.services.entity_service import get_spacy_nlp

        get_spacy_nlp()
        get_embedding_model()
    except Exception:
        pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_runtime_initialized(engine)
    # Only persist sample files to repo disk in writable local dev; serverless functions use /tmp in-memory demo generation
    if not IS_VERCEL:
        try:
            write_sample_files_to_disk(BASE_DIR / "sample_data")
        except OSError:
            pass
        if (
            "PYTEST_CURRENT_TEST" not in os.environ
            and os.environ.get("TRACEMIND_PRELOAD_MODELS", "true").lower() == "true"
        ):
            threading.Thread(target=_preload_ml_models, name="ml-preload", daemon=True).start()
    stopped = threading.Event()
    dispatcher = threading.Thread(target=poll_queue, args=(SessionLocal, stopped), daemon=True)
    ocr_dispatcher = threading.Thread(target=_poll_ocr_queue, args=(stopped,), daemon=True, name="ocr-worker")
    transcription_dispatcher = threading.Thread(target=_poll_transcriptions, args=(stopped,), daemon=True, name="transcription-worker")
    if not app.dependency_overrides:
        dispatcher.start()
        if settings.image_ocr_enabled and not IS_VERCEL:
            ocr_dispatcher.start()
        if settings.transcription_worker_enabled and not IS_VERCEL:
            transcription_dispatcher.start()
    try:
        yield
    finally:
        stopped.set()
        if dispatcher.is_alive():
            dispatcher.join(timeout=5)
        if ocr_dispatcher.is_alive():
            ocr_dispatcher.join(timeout=5)
        if transcription_dispatcher.is_alive():
            transcription_dispatcher.join(timeout=5)


app = FastAPI(
    title="TraceMind AI API",
    description=(
        "An Integrated Explainable AI Framework for Cross-Source Digital Evidence Correlation, "
        "Cybercrime Timeline Reconstruction and Evidence Consistency Analysis."
    ),
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_security_headers(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response

app.include_router(auth.router)
app.include_router(chat.router)
app.include_router(sarvam_tools.router)
app.include_router(system.router)
app.include_router(investigations.router)
app.include_router(evidence.router)
app.include_router(analysis.router)
app.include_router(timeline.router)
app.include_router(consistency.router)
app.include_router(verification.router)
if not IS_VERCEL:
    app.include_router(face_search.router)
app.include_router(intelligence.router)
app.include_router(reports.router)

app.include_router(evidence_extensions.router)
app.include_router(transcriptions.router)
