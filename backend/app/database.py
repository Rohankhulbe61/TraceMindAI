"""Database engine, session management, declarative base, and lightweight column migration."""

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import declarative_base, sessionmaker
from app.config import settings

connect_args = {"check_same_thread": False} if settings.db_url.startswith("sqlite") else {}

engine = create_engine(
    settings.db_url,
    connect_args=connect_args,
    future=True,
)

if settings.db_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)

Base = declarative_base()


def ensure_schema_migrations(target_engine=engine) -> None:
    """Add newly introduced columns to existing SQLite tables without destroying data."""
    if not str(target_engine.url).startswith("sqlite"):
        return
    with target_engine.begin() as conn:
        inv_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(investigations)")).fetchall()}
        if inv_cols and "owner_uid" not in inv_cols:
            conn.execute(text("ALTER TABLE investigations ADD COLUMN owner_uid VARCHAR(128) NOT NULL DEFAULT 'local-default'"))

        ev_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(evidence_files)")).fetchall()}
        if ev_cols and "owner_uid" not in ev_cols:
            conn.execute(text("ALTER TABLE evidence_files ADD COLUMN owner_uid VARCHAR(128) NOT NULL DEFAULT 'local-default'"))
        if ev_cols and "storage_mode" not in ev_cols:
            conn.execute(text("ALTER TABLE evidence_files ADD COLUMN storage_mode VARCHAR(16) NOT NULL DEFAULT 'LOCAL'"))
        if ev_cols and "cloud_storage_path" not in ev_cols:
            conn.execute(text("ALTER TABLE evidence_files ADD COLUMN cloud_storage_path VARCHAR(512)"))

        # Ensure any newly added ORM tables are also created when migrations run directly
        Base.metadata.create_all(bind=target_engine)


def get_db():
    """FastAPI dependency yielding a scoped SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
