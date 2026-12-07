"""FastAPI entrypoint for TraceMind AI."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    analysis,
    consistency,
    evidence,
    intelligence,
    investigations,
    reports,
    system,
    timeline,
    verification,
)
from app.config import BASE_DIR, settings
from app.database import Base, engine, ensure_schema_migrations
from app.services.demo_service import write_sample_files_to_disk


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    ensure_schema_migrations(engine)
    settings.originals_dir.mkdir(parents=True, exist_ok=True)
    settings.working_dir.mkdir(parents=True, exist_ok=True)
    settings.reports_dir.mkdir(parents=True, exist_ok=True)
    write_sample_files_to_disk(BASE_DIR / "sample_data")
    yield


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

app.include_router(system.router)
app.include_router(investigations.router)
app.include_router(evidence.router)
app.include_router(analysis.router)
app.include_router(timeline.router)
app.include_router(consistency.router)
app.include_router(verification.router)
app.include_router(intelligence.router)
app.include_router(reports.router)
