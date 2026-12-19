"""Pytest fixtures providing isolated temporary SQLite DB and upload storage for local workspace."""

import sys
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture()
def test_ctx(tmp_path, monkeypatch):
    db_file = tmp_path / "test_tracemind.db"
    upload_dir = tmp_path / "uploads"

    from app.config import settings
    monkeypatch.setattr(settings, "db_url", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setattr(settings, "upload_dir", str(upload_dir))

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

    with TestClient(app) as client:
        yield {"client": client, "app": app}

    app.dependency_overrides.clear()
    test_engine.dispose()


@pytest.fixture()
def client(test_ctx):
    return test_ctx["client"]
