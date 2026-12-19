"""Opt-in coordination checks against a disposable PostgreSQL database."""
import os
from concurrent.futures import ProcessPoolExecutor
from uuid import uuid4
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from app.database import Base
from app.models.entities import AnalysisJob, Investigation
from app.services.analysis_job_service import _claim_jobs

def claim_in_process(url, schema):
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with sessionmaker(bind=engine)() as db:
            return _claim_jobs(db)
    finally:
        engine.dispose()

def test_postgres_process_claim_exclusion():
    url = os.environ.get("TRACEMIND_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Disposable PostgreSQL URL required")
    engine = create_engine(url)
    schema = "tm_test_" + uuid4().hex
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    scoped = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        Base.metadata.create_all(scoped)
        with sessionmaker(bind=scoped).begin() as db:
            for i in range(4):
                db.add(Investigation(id=f"I{i}", owner_uid=f"U{i}", title="Test"))
            db.flush()
            for i in range(4):
                db.add(AnalysisJob(id=f"J{i}", investigation_id=f"I{i}",
                                  owner_uid=f"U{i}", account_type="investigator"))
        with ProcessPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(claim_in_process, [url]*3, [schema]*3))
        claimed = sum(results, [])
        assert len(claimed) == len(set(claimed)) == 1
    finally:
        scoped.dispose()
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        engine.dispose()
