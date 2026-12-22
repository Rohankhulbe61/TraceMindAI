"""FastAPI entrypoint for TraceMind AI."""

from contextlib import asynccontextmanager
import os
import threading

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    analysis,
    auth,
    consistency,
    evidence,
    intelligence,
    investigations,
    reports,
    system,
    timeline,
    verification,
)
from app.api import chat, sarvam_tools, evidence_extensions
from app.config import BASE_DIR, IS_VERCEL, settings
from app.services.analysis_job_service import poll_queue
from app.database import SessionLocal, engine, ensure_runtime_initialized
from app.services.demo_service import write_sample_files_to_disk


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
    if not app.dependency_overrides:
        dispatcher.start()
    try:
        yield
    finally:
        stopped.set()
        if dispatcher.is_alive():
            dispatcher.join(timeout=5)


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
app.include_router(intelligence.router)
app.include_router(reports.router)

app.include_router(evidence_extensions.router)
