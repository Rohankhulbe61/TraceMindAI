"""Local workstation face search for signed-in investigators."""
from io import BytesIO
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from app.auth.local_workspace import WorkspaceUser, get_current_user
from app.auth.ownership import get_owned_investigation
from app.database import get_db

router = APIRouter()
_busy = Lock()
_MAX_BYTES = 10 * 1024 * 1024


@router.post("/api/investigations/{investigation_id}/face-search")
def face_search(
    request: Request,
    investigation_id: str,
    file: UploadFile,
    current_user: WorkspaceUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.account_type != "investigator" or current_user.is_anonymous:
        raise HTTPException(403, "Face search requires an investigator account.")
    if not request.client or request.client.host not in {"127.0.0.1", "::1"}:
        raise HTTPException(403, "Face search is available on the local workstation only.")
    get_owned_investigation(db, investigation_id, current_user.uid)
    try:
        from PIL import Image
        from app.services import face_search as service
    except ImportError as exc:
        raise HTTPException(503, "Install requirements-face.txt on the local backend.") from exc

    if not service._PHOTOS.is_dir() or not service._MODELS.is_dir():
        raise HTTPException(503, "Set up face_models and police_photos on the local backend.")
    data = file.file.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise HTTPException(413, "Choose an image up to 10 MB.")
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG"]) as image:
            if image.width * image.height > 16_000_000:
                raise HTTPException(413, "Choose an image up to 16 megapixels.")
    except (OSError, Image.DecompressionBombError, ValueError) as exc:
        raise HTTPException(400, "Choose a readable JPEG or PNG image.") from exc

    if not _busy.acquire(blocking=False):
        raise HTTPException(429, "Another face search is running. Try again shortly.")
    try:
        return service.search_face(data, current_user.uid)
    except ValueError as exc:
        if "model" in str(exc).lower() or "ONNX" in str(exc):
            raise HTTPException(503, "Check the YuNet and SFace files in face_models.") from exc
        raise HTTPException(400, str(exc)) from exc
    except (OSError, service.cv2.error) as exc:
        raise HTTPException(500, "Search failed. Check local storage and OpenCV setup.") from exc
    finally:
        _busy.release()
