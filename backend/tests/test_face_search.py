import csv
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def local_client(test_ctx):
    return TestClient(test_ctx["app"], headers=test_ctx["client"].headers,
                      client=("127.0.0.1", 50000))


URL = "/api/investigations/FACE-CASE/face-search"


def test_face_access(test_ctx, local_client):
    client = test_ctx["client"]
    files = {"file": ("test.jpg", b"invalid")}
    assert client.post(URL, files=files).status_code == 403
    assert local_client.post(URL, files=files).status_code == 404
    from app.models.entities import Investigation
    with test_ctx["SessionLocal"]() as db:
        db.add(Investigation(id="FACE-CASE", title="Other case", owner_uid="other"))
        db.commit()
    assert local_client.post(URL, files=files).status_code == 404
    guest = test_ctx["make_client"](test_ctx["make_token"](
        sub="22222222-2222-2222-2222-222222222222", is_anonymous=True
    ))
    guest = TestClient(test_ctx["app"], headers=guest.headers, client=("127.0.0.1", 50000))
    assert guest.post(URL, files=files).status_code == 403
    assert test_ctx["make_client"](None).post(URL, files=files).status_code == 401


def test_face_upload(test_ctx, monkeypatch, tmp_path, local_client):
    pytest.importorskip("cv2")
    pytest.importorskip("PIL")
    from app.services import face_search as service

    client = local_client
    assert client.post("/api/investigations", json={
        "id": "FACE-CASE", "title": "Local test"
    }).status_code == 201
    monkeypatch.setattr(service, "_PHOTOS", tmp_path)
    monkeypatch.setattr(service, "_LOG", tmp_path / "audit.csv")
    models = service._MODELS
    monkeypatch.setattr(service, "_MODELS", tmp_path)
    assert client.post(URL, files={"file": ("bad.jpg", b"bad")}).status_code == 400
    if os.getenv("TM_TEST_PHOTO"):
        monkeypatch.setattr(service, "_MODELS", models)
        data = Path(os.environ["TM_TEST_PHOTO"]).read_bytes()
        (tmp_path / "SYN-P00000.jpg").write_bytes(data)
        (tmp_path / "SYN-P00000_2.jpg").write_bytes(data)
        (tmp_path / "bad.jpg").write_bytes(b"bad")
        response = client.post(URL, files={"file": ("query.jpg", data)})
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["photos_searched"] == 3
        assert result["photos_skipped"] == ["bad.jpg"]
        assert [c["person_id"] for c in result["candidates"]] == ["SYN-P00000"]
        with service._LOG.open(encoding="utf8") as log:
            assert next(csv.DictReader(log))["officer"] == test_ctx["investigator_uid"]


def test_remote_references_are_request_scoped(test_ctx, monkeypatch, tmp_path):
    pytest.importorskip("cv2")
    Image = pytest.importorskip("PIL.Image")
    from io import BytesIO
    from app.models.entities import FaceSearchAudit
    from app.services import face_search as service

    client = test_ctx["client"]
    image = BytesIO()
    Image.new("RGB", (128, 128)).save(image, format="PNG")
    blank = image.getvalue()
    data = Path(os.environ["TM_TEST_PHOTO"]).read_bytes() if os.getenv("TM_TEST_PHOTO") else blank
    files = [("file", ("query.jpg", data)), ("references", ("SYN-P00022.jpg", data))]
    assert client.post(URL, files=files).status_code == 404
    assert client.post("/api/investigations", json={
        "id": "FACE-CASE", "title": "Online comparison"
    }).status_code == 201
    guest = test_ctx["make_client"](test_ctx["make_token"](
        sub="22222222-2222-2222-2222-222222222222", is_anonymous=True
    ))
    assert guest.post(URL, files=files).status_code == 403
    assert client.post(URL, files=files + [files[1]]).status_code == 400
    assert client.post(URL, files=files + [("references", ("bad.jpg", data))]).status_code == 400
    monkeypatch.setattr(service, "_PHOTOS", tmp_path / "not-used")
    monkeypatch.setattr(service, "_LOG", tmp_path / "not-used.csv")
    if not os.getenv("TM_TEST_PHOTO"):
        def compare(query, photos):
            assert set(photos) == {"SYN-P00022.jpg", "SYN-P00023.png"}
            assert photos["SYN-P00022.jpg"]() == query
            return dict(faces_in_photo=1, photos_searched=2, photos_skipped=["SYN-P00023.png"],
                        candidates=[dict(person_id="SYN-P00022", photo="SYN-P00022.jpg", similarity=1.0)])
        monkeypatch.setattr(service, "compare_faces", compare)

    response = client.post(URL, files=files + [("references", ("SYN-P00023.png", b"bad"))])
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["photos_skipped"] == ["SYN-P00023.png"]
    assert response.json()["candidates"][0]["person_id"] == "SYN-P00022"
    assert not service._LOG.exists()
    with test_ctx["SessionLocal"]() as db:
        audit = db.query(FaceSearchAudit).one()
        assert audit.owner_uid == test_ctx["investigator_uid"]
        assert audit.investigation_id == "FACE-CASE"
        assert audit.succeeded and audit.candidates == response.json()["candidates"]
    if os.getenv("TM_TEST_PHOTO"):
        assert client.post(URL, files=[("file", ("blank.png", blank)), files[1]]).status_code == 400
        with test_ctx["SessionLocal"]() as db:
            assert db.query(FaceSearchAudit).filter_by(succeeded=False).count() == 1
