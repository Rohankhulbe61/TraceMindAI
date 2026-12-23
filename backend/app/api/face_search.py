"""Investigator-only comparison against uploaded references or a local folder."""
import hashlib
import os
import re
from functools import partial
from io import BytesIO
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import get_owned_investigation
from app.database import get_db
from app.models.entities import FaceSearchAudit
from app.utils.security import generate_id

router = APIRouter()
_busy = Lock()
_MB = 1024 * 1024
_REFERENCE = re.compile(r"SYN-P[0-9]{5}(?:_[0-9]{1,6})?\.(?:jpg|jpeg|png)", re.I)


def _read_image(upload):
    from PIL import Image

    data = upload.file.read(10 * _MB + 1)
    if len(data) > 10 * _MB:
        raise HTTPException(413, "Choose images up to 10 MB each.")
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG"]) as image:
            if image.width * image.height > 16_000_000:
                raise HTTPException(413, "Choose images up to 16 megapixels each.")
    except (OSError, Image.DecompressionBombError, ValueError, SyntaxError) as exc:
        raise ValueError("Choose a readable JPEG or PNG image.") from exc
    return data


@router.post("/api/investigations/{investigation_id}/face-search")
def face_search(
    request: Request,
    response: Response,
    investigation_id: str,
    file: UploadFile,
    references: list[UploadFile] | None = None,
    current_user: WorkspaceUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    if current_user.account_type != "investigator" or current_user.is_anonymous:
        raise HTTPException(403, "Face search requires an investigator account.")
    if not references and (
        os.getenv("CONTAINER_APP_NAME") or not request.client
        or request.client.host not in {"127.0.0.1", "::1"}
    ):
        raise HTTPException(403, "Choose reference photos for this search.")
    get_owned_investigation(db, investigation_id, current_user.uid)

    uploads = {}
    if references:
        if len(references) > 20 or sum(f.size or 0 for f in [file, *references]) > 25 * _MB:
            raise HTTPException(413, "Choose up to 20 references and 25 MB total.")
        for ref in references:
            name = ref.filename or ""
            if not _REFERENCE.fullmatch(name) or name.lower() in uploads:
                raise HTTPException(400, "Use unique filenames like SYN-P00001.jpg or SYN-P00001_2.png.")
            uploads[name.lower()] = ref
    try:
        from PIL import Image  # noqa: F401
        from app.services import face_search as service
    except ImportError as exc:
        raise HTTPException(503, "Face search dependencies are unavailable.") from exc

    if not _busy.acquire(blocking=False):
        raise HTTPException(429, "Another face search is running. Try again shortly.")
    try:
        data = _read_image(file)
        if not references:
            if not service._PHOTOS.is_dir():
                raise HTTPException(503, "Set up police_photos or choose reference photos.")
            return service.search_face(data, current_user.uid)

        # Uploaded reference sets are scoped to this request, never a shared gallery.
        photos = {ref.filename: partial(_read_image, ref) for ref in uploads.values()}
        result = None
        try:
            result = service.compare_faces(data, photos)
            return result
        finally:
            db.add(FaceSearchAudit(
                id=generate_id("FACE"), investigation_id=investigation_id,
                owner_uid=current_user.uid, photo_sha256=hashlib.sha256(data).hexdigest(),
                candidates=result["candidates"] if result else [], succeeded=result is not None,
            ))
            db.commit()
    except ValueError as exc:
        if "model" in str(exc).lower() or "ONNX" in str(exc):
            raise HTTPException(503, "Check the YuNet and SFace files in face_models.") from exc
        raise HTTPException(400, str(exc)) from exc
    except (OSError, service.cv2.error) as exc:
        raise HTTPException(500, "Search failed. Check storage and OpenCV setup.") from exc
    finally:
        _busy.release()
