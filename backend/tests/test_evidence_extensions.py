import hashlib
import io
from PIL import Image

from app.config import settings
from app.models.entities import EvidenceFile, EvidenceRecord
from app.services.historical_links import identifiers
from app.services.image_ocr import process_one
from tests.test_archive_import import _create_case


def png():
    b = io.BytesIO()
    Image.new("RGB", (160, 80), "white").save(b, format="PNG")
    return b.getvalue()


def upload(client, case, name, data, mime):
    return client.post("/api/evidence/upload", data={"investigation_id": case},
                       files={"files": (name, data, mime)})


def test_disabled_and_invalid(client, monkeypatch):
    case = _create_case(client, "EXT-OFF")
    assert upload(client, case, "screen.png", png(), "image/png").status_code == 400
    assert upload(client, case, "note.txt", b"hello", "text/plain").status_code == 201
    monkeypatch.setattr(settings, "image_ocr_enabled", True)
    assert upload(client, case, "bad.png", b"invalid", "image/png").status_code == 400
    assert upload(client, case, "bad.jpg", png(), "image/jpeg").status_code == 400


def test_ocr_preservation_review_and_idempotence(test_ctx, monkeypatch):
    monkeypatch.setattr(settings, "image_ocr_enabled", True)
    client = test_ctx["client"]
    case = _create_case(client, "EXT-OCR")
    raw = png()
    res = upload(client, case, "screen.png", raw, "image/png")
    assert res.status_code == 201, res.text
    eid = res.json()[0]["id"]

    class Provider:
        def extract(self, data):
            return [{"text": "UPI ID: sample@bank", "box": [10, 5, 100, 30], "confidence": 83}], {
                "engine": "fixture", "version": "1", "confidence_scale": "0-100"}

    assert process_one(test_ctx["SessionLocal"], Provider())
    assert not process_one(test_ctx["SessionLocal"], Provider())
    with test_ctx["SessionLocal"]() as db:
        assert db.get(EvidenceFile, eid).sha256_hash == hashlib.sha256(raw).hexdigest()
        assert db.query(EvidenceRecord).filter_by(evidence_id=eid).count() == 1
    detail = client.get("/api/evidence-extensions/ocr/" + eid).json()
    assert detail["status"] == "COMPLETED"
    obs = detail["observations"][0]
    assert obs["provenance"]["box"] == [10, 5, 100, 30]
    assert client.post(f"/api/evidence-extensions/ocr/{eid}/{obs['id']}/correct",
                       json={"text": "UPI ID: sample2@bank", "reason": "Read original"}).status_code == 200
    reread = client.get("/api/evidence-extensions/ocr/" + eid).json()["observations"][0]
    assert reread["text"] == "UPI ID: sample@bank"
    assert reread["correction"] == "UPI ID: sample2@bank"


def test_ocr_missing_isolated(test_ctx, monkeypatch):
    monkeypatch.setattr(settings, "image_ocr_enabled", True)
    client = test_ctx["client"]
    case = _create_case(client, "EXT-FAIL")
    eid = upload(client, case, "screen.png", png(), "image/png").json()[0]["id"]
    class Missing:
        def extract(self, data):
            raise FileNotFoundError("Tesseract unavailable")
    process_one(test_ctx["SessionLocal"], Missing())
    assert client.get("/api/evidence-extensions/ocr/" + eid).json()["status"] == "UNAVAILABLE"
    assert upload(client, case, "ok.txt", b"unrelated", "text/plain").status_code == 201


def test_links_scoped_and_reviewed(test_ctx, monkeypatch):
    monkeypatch.setattr(settings, "historical_case_linking_enabled", True)
    client = test_ctx["client"]
    a, b = (_create_case(client, x) for x in ("LINK-A", "LINK-B"))
    for case in (a, b):
        assert upload(client, case, "note.txt", b"Contact alice@example.com", "text/plain").status_code == 201
        assert client.post("/api/evidence-extensions/index/" + case).status_code == 200
    path = "/api/evidence-extensions/links/" + b
    link = next(x for x in client.get(path).json() if x["kind"] == "email")
    assert not link["independent_files"]
    assert client.post(path + "/" + link["id"], json={"status": "ACCEPTED"}).status_code == 200
    client.post("/api/evidence-extensions/index/" + b)
    assert next(x for x in client.get(path).json() if x["id"] == link["id"])["status"] == "ACCEPTED"
    source_id = link["sources"][0]["observation_id"]
    correction = client.post(path + "/" + link["id"] + "/source-correction",
                             json={"observation_id": source_id, "reason": "Wrong identifier context"})
    assert correction.status_code == 200, correction.text
    client.post("/api/evidence-extensions/index/" + b)
    assert all(x["id"] != link["id"] for x in client.get(path).json())
    token = test_ctx["make_token"](sub="22222222-2222-2222-2222-222222222222", is_anonymous=True)
    assert test_ctx["make_client"](token).get(path).status_code in (403, 404)


def test_no_name_or_implicit_country_code():
    found = list(identifiers("Alice Smith 9876543210 +919876543210 Account ID: 0012 Bank: BankA txn ref: AB-01 provider: PayA"))
    assert ("phone", "+919876543210", "+919876543210") in found
    assert ("account", "0012", "banka:0012") in found
    assert ("transaction", "AB-01", "paya:AB-01") in found
    assert len(found) == 3

def test_pdf_text_and_scanned_pages_do_not_duplicate(test_ctx, monkeypatch):
    import pymupdf
    monkeypatch.setattr(settings, "image_ocr_enabled", True)
    doc = pymupdf.open()
    doc.new_page().insert_text((40, 40), "Embedded source text")
    page = doc.new_page(width=160, height=80)
    page.insert_image(page.rect, stream=png())
    raw = doc.tobytes()
    doc.close()
    client = test_ctx["client"]
    case = _create_case(client, "EXT-PDF")
    res = upload(client, case, "mixed.pdf", raw, "application/pdf")
    assert res.status_code == 201, res.text
    eid = res.json()[0]["id"]

    class Provider:
        def extract(self, data):
            return [{"text": "Scanned text", "box": [2, 3, 60, 20], "confidence": 70}], {"engine": "fixture"}

    process_one(test_ctx["SessionLocal"], Provider())
    detail = client.get("/api/evidence-extensions/ocr/" + eid).json()
    assert [o["provenance"]["page"] for o in detail["observations"]] == [2]
    assert client.get("/api/evidence-extensions/ocr/" + eid + "/page/2").status_code == 200


def test_timeout_retries_then_fails_without_affecting_text(test_ctx, monkeypatch):
    import subprocess
    monkeypatch.setattr(settings, "image_ocr_enabled", True)
    client = test_ctx["client"]
    case = _create_case(client, "EXT-TIMEOUT")
    eid = upload(client, case, "screen.png", png(), "image/png").json()[0]["id"]

    class Timeout:
        def extract(self, data):
            raise subprocess.TimeoutExpired("tesseract", 1)

    for _ in range(3):
        assert process_one(test_ctx["SessionLocal"], Timeout())
    assert client.get("/api/evidence-extensions/ocr/" + eid).json()["status"] == "FAILED"
    assert upload(client, case, "note.txt", b"still works", "text/plain").status_code == 201

def test_mixed_ipdr_image_preserves_specialist(test_ctx, monkeypatch):
    from tests.test_ipdr import FIXTURE
    monkeypatch.setattr(settings, "image_ocr_enabled", True)
    client = test_ctx["client"]
    case = _create_case(client, "EXT-IPDR")
    assert upload(client, case, "ipdr.csv", FIXTURE.read_bytes(), "text/csv").status_code == 201
    assert upload(client, case, "screen.png", png(), "image/png").status_code == 201
    class Provider:
        def extract(self, data):
            return [{"text": "Contact alice@example.com", "box": [1, 1, 100, 20], "confidence": 90}], {"engine": "fixture"}
    process_one(test_ctx["SessionLocal"], Provider())
    result = client.post("/api/analysis/" + case + "/run", json={})
    assert result.status_code == 200, result.text
    assert result.json()["records_analyzed"] == 188
    from app.models.entities import OcrObservation, ExtractedEntity
    with test_ctx["SessionLocal"]() as db:
        obs = db.query(OcrObservation).filter_by(investigation_id=case).one()
        assert db.query(ExtractedEntity).filter_by(record_id=obs.record_id).count() > 0
    assert client.get("/api/analysis/" + case + "/ipdr").status_code == 200

def test_additive_sqlite_migration_preserves_existing_rows(tmp_path):
    from sqlalchemy import create_engine, inspect, text
    from app.database import ensure_schema_migrations
    import app.models.entities  # register models
    engine = create_engine(f"sqlite:///{(tmp_path / 'legacy.db').as_posix()}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE investigations (id VARCHAR(64) PRIMARY KEY, title VARCHAR(255))"))
        conn.execute(text("INSERT INTO investigations (id, title) VALUES ('old', 'Existing case')"))
        conn.execute(text("CREATE TABLE evidence_files (id VARCHAR(64) PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE user_profiles (uid VARCHAR(128) PRIMARY KEY)"))
    ensure_schema_migrations(engine)
    ensure_schema_migrations(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT title, owner_uid FROM investigations WHERE id='old'")).one() == (
            "Existing case", "local-default")
    assert {"ocr_work", "ocr_observations", "identifier_observations", "historical_links", "ocr_cache"} <= set(inspect(engine).get_table_names())
    engine.dispose()
