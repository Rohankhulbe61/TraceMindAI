"""Pytest fixtures providing isolated temporary SQLite DB, upload storage, and Supabase test auth."""

from datetime import datetime, timedelta, timezone
import sys
from pathlib import Path
from typing import Optional

import jwt
import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

TEST_SUPABASE_URL = "https://test-proj.supabase.co"
TEST_JWT_SECRET = "tracemind-test-jwt-secret-key-min-32-bytes"
TEST_INVESTIGATOR_UID = "11111111-1111-1111-1111-111111111111"
TEST_INVESTIGATOR_EMAIL = "investigator@tracemind.test"


def make_supabase_token(
    *,
    sub: str = TEST_INVESTIGATOR_UID,
    is_anonymous: bool = False,
    email: str = TEST_INVESTIGATOR_EMAIL,
    role: str = "authenticated",
    audience: str = "authenticated",
    issuer: str = f"{TEST_SUPABASE_URL}/auth/v1",
    exp_delta_seconds: int = 3600,
    secret: str = TEST_JWT_SECRET,
) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": sub,
        "role": role,
        "aud": audience,
        "iss": issuer,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=exp_delta_seconds)).timestamp()),
        "is_anonymous": is_anonymous,
        "email": "" if is_anonymous else email,
        "app_metadata": {"provider": "anonymous" if is_anonymous else "email"},
        "user_metadata": {} if is_anonymous else {"full_name": "Test Investigator"},
    }
    return jwt.encode(payload, secret, algorithm="HS256")


@pytest.fixture()
def test_ctx(tmp_path, monkeypatch):
    db_file = tmp_path / "test_tracemind.db"
    upload_dir = tmp_path / "uploads"

    from app.auth.supabase_auth import reset_auth_caches
    from app import config
    from app.config import settings
    from app.services.rate_limit_service import reset_rate_limiter

    reset_auth_caches()
    reset_rate_limiter()

    monkeypatch.setattr(settings, "db_url", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setattr(settings, "upload_dir", str(upload_dir))
    monkeypatch.setattr(config, "RUNTIME_WRITABLE_DIR", tmp_path)
    monkeypatch.setattr(settings, "supabase_url", TEST_SUPABASE_URL)
    monkeypatch.setattr(settings, "supabase_jwt_secret", TEST_JWT_SECRET)
    monkeypatch.setattr(settings, "supabase_publishable_key", "test-publishable-key")
    monkeypatch.setattr(settings, "allowed_user_ids", TEST_INVESTIGATOR_UID)
    monkeypatch.setattr(settings, "guest_mode_enabled", True)
    monkeypatch.setattr(settings, "guest_ml_enabled", True)
    monkeypatch.setattr(settings, "guest_uploads_enabled", True)
    monkeypatch.setattr(settings, "guest_reports_enabled", True)

    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from app.database import Base, get_db
    import app.main as app_main
    from app.main import app

    monkeypatch.setattr(app_main, "write_sample_files_to_disk", lambda *args, **kwargs: None)

    test_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(test_engine, "connect")
    def _fk_on(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine, future=True)
    Base.metadata.create_all(bind=test_engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    settings.originals_dir.mkdir(parents=True, exist_ok=True)
    settings.working_dir.mkdir(parents=True, exist_ok=True)
    settings.reports_dir.mkdir(parents=True, exist_ok=True)

    inv_token = make_supabase_token(sub=TEST_INVESTIGATOR_UID, is_anonymous=False)

    def make_client_with_token(token: Optional[str]) -> TestClient:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return TestClient(app, headers=headers)

    with TestClient(app, headers={"Authorization": f"Bearer {inv_token}"}) as client:
        yield {
            "client": client,
            "app": app,
            "engine": test_engine,
            "SessionLocal": TestingSessionLocal,
            "make_client": make_client_with_token,
            "make_token": make_supabase_token,
            "investigator_uid": TEST_INVESTIGATOR_UID,
        }

    app.dependency_overrides.clear()
    reset_auth_caches()
    reset_rate_limiter()
    test_engine.dispose()


@pytest.fixture()
def client(test_ctx):
    return test_ctx["client"]
