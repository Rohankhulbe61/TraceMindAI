"""Durable Object Storage Adapter for TraceMind AI.

Supports:
  - Supabase Storage private bucket REST API (SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY)
  - Vercel Blob REST API (BLOB_READ_WRITE_TOKEN)
  - Local filesystem fallback (no external credentials configured)

All external requests use server-side environment credentials only; no secrets or
signed storage URLs are ever leaked into source code or frontend bundles.
"""

import json
import re
from typing import Dict, Optional, Tuple
from urllib import error as url_error
from urllib import parse as url_parse
from urllib import request as url_request

from app.config import settings


_SUPABASE_BUCKET_VERIFIED: set[str] = set()


def sanitize_owner_segment(owner_uid: Optional[str]) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (owner_uid or "").strip()).strip("._")
    return cleaned[:128] or "anonymous"


def build_object_key(
    kind: str,
    investigation_id: str,
    filename: str,
    owner_uid: Optional[str] = None,
) -> str:
    clean_kind = kind.strip("/").lower()
    clean_inv = investigation_id.strip("/")
    clean_name = filename.strip("/")
    if owner_uid:
        safe_owner = sanitize_owner_segment(owner_uid)
        if clean_kind == "reports":
            return f"{clean_kind}/{clean_inv}/{safe_owner}/{clean_name}"
        return f"{clean_kind}/{safe_owner}/{clean_inv}/{clean_name}"
    return f"{clean_kind}/{clean_inv}/{clean_name}"


def _derive_working_ref(original_ref: str) -> Optional[str]:
    if not original_ref:
        return None
    if original_ref.startswith("supabase://"):
        return original_ref.replace("/originals/", "/working/", 1)
    if original_ref.startswith("vercel-blob://"):
        return original_ref.replace("/originals/", "/working/", 1)
    return None


def _supabase_headers(content_type: Optional[str] = None, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    key = settings.supabase_service_role_key
    headers: Dict[str, str] = {"apikey": key}
    # Legacy service_role keys are JWTs requiring Authorization: Bearer <jwt>;
    # modern sb_secret_ keys are opaque tokens (not JWTs) and authenticate via apikey only.
    if key and not key.startswith("sb_secret_"):
        headers["Authorization"] = f"Bearer {key}"
    if content_type:
        headers["Content-Type"] = content_type
    if extra:
        headers.update(extra)
    return headers


def inspect_supabase_bucket(bucket: Optional[str] = None) -> Dict[str, object]:
    """Fetch bucket metadata and confirm it exists and is private without exposing credentials."""
    target_bucket = (bucket or settings.supabase_storage_bucket or "").strip()
    if not (settings.supabase_url and settings.supabase_service_role_key and target_bucket):
        return {"configured": False, "exists": False, "private": False, "bucket": target_bucket}

    base = settings.supabase_url.rstrip("/")
    check_req = url_request.Request(
        f"{base}/storage/v1/bucket/{url_parse.quote(target_bucket, safe='')}",
        headers=_supabase_headers(),
        method="GET",
    )
    try:
        with url_request.urlopen(check_req, timeout=10) as resp:
            body = json.loads(resp.read().decode("utf-8") or "{}")
            is_public = bool(body.get("public", False))
            return {
                "configured": True,
                "exists": resp.status == 200,
                "private": not is_public,
                "public": is_public,
                "bucket": str(body.get("name") or target_bucket),
                "file_size_limit": body.get("file_size_limit"),
            }
    except url_error.HTTPError as exc:
        if exc.code in (400, 404):
            return {"configured": True, "exists": False, "private": False, "bucket": target_bucket}
        raise


def _ensure_supabase_private_bucket(bucket: str) -> None:
    if bucket in _SUPABASE_BUCKET_VERIFIED:
        return
    base = settings.supabase_url.rstrip("/")
    info = inspect_supabase_bucket(bucket)
    if info.get("exists"):
        if info.get("public"):
            raise RuntimeError(f"Supabase storage bucket '{bucket}' must be private (public=false).")
        _SUPABASE_BUCKET_VERIFIED.add(bucket)
        return

    create_payload = json.dumps({"id": bucket, "name": bucket, "public": False}).encode("utf-8")
    create_req = url_request.Request(
        f"{base}/storage/v1/bucket",
        data=create_payload,
        headers=_supabase_headers("application/json"),
        method="POST",
    )
    try:
        with url_request.urlopen(create_req, timeout=10):
            _SUPABASE_BUCKET_VERIFIED.add(bucket)
    except url_error.HTTPError as exc:
        # 409 Duplicate bucket is harmless under concurrent serverless cold starts
        if exc.code == 409:
            _SUPABASE_BUCKET_VERIFIED.add(bucket)
        else:
            raise


def _supabase_upload(key: str, raw_bytes: bytes, content_type: str) -> str:
    bucket = settings.supabase_storage_bucket
    _ensure_supabase_private_bucket(bucket)
    encoded_key = url_parse.quote(key, safe="/")
    url = f"{settings.supabase_url.rstrip('/')}/storage/v1/object/{url_parse.quote(bucket, safe='')}/{encoded_key}"
    req = url_request.Request(
        url,
        data=raw_bytes,
        headers=_supabase_headers(content_type or "application/octet-stream", {"x-upsert": "true"}),
        method="POST",
    )
    with url_request.urlopen(req, timeout=30):
        pass
    return f"supabase://{bucket}/{key}"


def _supabase_download(storage_ref: str) -> Optional[bytes]:
    if not (settings.supabase_url and settings.supabase_service_role_key):
        return None
    path_part = storage_ref[len("supabase://") :]
    if "/" not in path_part:
        return None
    bucket, key = path_part.split("/", 1)
    url = (
        f"{settings.supabase_url.rstrip('/')}/storage/v1/object/authenticated/"
        f"{url_parse.quote(bucket, safe='')}/{url_parse.quote(key, safe='/')}"
    )
    req = url_request.Request(url, headers=_supabase_headers(), method="GET")
    try:
        with url_request.urlopen(req, timeout=30) as resp:
            return resp.read()
    except url_error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def _supabase_delete(storage_ref: str) -> None:
    if not (settings.supabase_url and settings.supabase_service_role_key):
        return
    path_part = storage_ref[len("supabase://") :]
    if "/" not in path_part:
        return
    bucket, key = path_part.split("/", 1)
    url = (
        f"{settings.supabase_url.rstrip('/')}/storage/v1/object/"
        f"{url_parse.quote(bucket, safe='')}/{url_parse.quote(key, safe='/')}"
    )
    req = url_request.Request(url, headers=_supabase_headers(), method="DELETE")
    try:
        with url_request.urlopen(req, timeout=15):
            pass
    except url_error.HTTPError as exc:
        if exc.code != 404:
            raise


def _vercel_blob_upload(key: str, raw_bytes: bytes, content_type: str) -> str:
    encoded_key = url_parse.quote(key, safe="/")
    url = f"https://blob.vercel-storage.com/{encoded_key}"
    headers = {
        "Authorization": f"Bearer {settings.blob_read_write_token}",
        "x-api-version": "7",
        "x-content-type": content_type or "application/octet-stream",
        "x-add-random-suffix": "0",
    }
    req = url_request.Request(url, data=raw_bytes, headers=headers, method="PUT")
    with url_request.urlopen(req, timeout=30) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    blob_url = str(body.get("url") or url)
    return f"vercel-blob://{blob_url}"


def _vercel_blob_download(storage_ref: str) -> Optional[bytes]:
    if not settings.blob_read_write_token:
        return None
    target_url = storage_ref[len("vercel-blob://") :]
    req = url_request.Request(
        target_url,
        headers={"Authorization": f"Bearer {settings.blob_read_write_token}"},
        method="GET",
    )
    try:
        with url_request.urlopen(req, timeout=30) as resp:
            return resp.read()
    except url_error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def _vercel_blob_delete(storage_ref: str) -> None:
    if not settings.blob_read_write_token:
        return
    target_url = storage_ref[len("vercel-blob://") :]
    payload = json.dumps({"urls": [target_url]}).encode("utf-8")
    req = url_request.Request(
        "https://blob.vercel-storage.com/delete",
        data=payload,
        headers={
            "Authorization": f"Bearer {settings.blob_read_write_token}",
            "Content-Type": "application/json",
            "x-api-version": "7",
        },
        method="POST",
    )
    try:
        with url_request.urlopen(req, timeout=15):
            pass
    except url_error.HTTPError as exc:
        if exc.code != 404:
            raise


def store_object_bytes(key: str, raw_bytes: bytes, content_type: str) -> Tuple[str, Optional[str]]:
    """Persist bytes in configured durable object storage backend.

    Returns (backend_name, storage_ref). When backend is 'local', storage_ref is None.
    """
    backend = settings.active_object_storage_backend
    if backend == "supabase":
        return "supabase", _supabase_upload(key, raw_bytes, content_type)
    if backend == "vercel_blob":
        return "vercel_blob", _vercel_blob_upload(key, raw_bytes, content_type)
    return "local", None


def fetch_object_bytes(storage_ref: Optional[str]) -> Optional[bytes]:
    """Fetch bytes from a durable object storage reference, or None if unavailable."""
    if not storage_ref:
        return None
    if storage_ref.startswith("supabase://"):
        return _supabase_download(storage_ref)
    if storage_ref.startswith("vercel-blob://"):
        return _vercel_blob_download(storage_ref)
    return None


def delete_object_pair(original_ref: Optional[str]) -> None:
    """Delete both immutable original and working copies from durable object storage if present."""
    if not original_ref:
        return
    refs = [original_ref]
    work_ref = _derive_working_ref(original_ref)
    if work_ref and work_ref != original_ref:
        refs.append(work_ref)
    for ref in refs:
        if ref.startswith("supabase://"):
            _supabase_delete(ref)
        elif ref.startswith("vercel-blob://"):
            _vercel_blob_delete(ref)


def derive_working_object_ref(original_ref: Optional[str]) -> Optional[str]:
    return _derive_working_ref(original_ref or "")


def create_supabase_signed_upload_url(key: str) -> Dict[str, str]:
    """Generate a short-lived signed Supabase Storage upload URL without exposing service credentials.

    Raises RuntimeError if Supabase Storage is not active or bucket privacy check fails.
    """
    if settings.active_object_storage_backend != "supabase":
        raise RuntimeError("Supabase durable storage is not configured.")
    bucket = settings.supabase_storage_bucket
    _ensure_supabase_private_bucket(bucket)

    base = settings.supabase_url.rstrip("/")
    encoded_bucket = url_parse.quote(bucket, safe="")
    encoded_key = url_parse.quote(key, safe="/")
    sign_endpoint = f"{base}/storage/v1/object/upload/sign/{encoded_bucket}/{encoded_key}"
    # No x-upsert header so Supabase refuses overwriting any existing object at the same key
    req = url_request.Request(
        sign_endpoint,
        data=b"{}",
        headers=_supabase_headers("application/json"),
        method="POST",
    )
    with url_request.urlopen(req, timeout=15) as resp:
        payload = json.loads(resp.read().decode("utf-8") or "{}")

    signed_path = str(payload.get("url") or "")
    if not signed_path:
        raise RuntimeError("Supabase signed upload response did not return an upload URL.")

    if signed_path.startswith("http://") or signed_path.startswith("https://"):
        full_url = signed_path
    elif signed_path.startswith("/storage/v1"):
        full_url = f"{base}{signed_path}"
    else:
        if not signed_path.startswith("/"):
            signed_path = f"/{signed_path}"
        full_url = f"{base}/storage/v1{signed_path}"

    return {
        "upload_url": full_url,
        "storage_ref": f"supabase://{bucket}/{key}",
        "object_key": key,
    }


def delete_staging_object(storage_ref: Optional[str]) -> None:
    """Safely delete ONLY objects under staging_archives/, never registered originals/working/reports."""
    if not storage_ref or "/staging_archives/" not in storage_ref:
        return
    delete_object_pair(storage_ref)


def assert_owned_object(ref: str, uid: str, investigation_id: str, kind: str) -> None:
    """Check the provider, bucket and full owner prefix before destructive operations."""
    if ref.startswith("supabase://"):
        expected = f"supabase://{settings.supabase_storage_bucket}/{kind}/{sanitize_owner_segment(uid)}/{investigation_id}/"
        if ref.startswith(expected) and ".." not in ref.split("/"):
            return
    elif ref.startswith("vercel-blob://"):
        parsed = url_parse.urlsplit(ref[len("vercel-blob://"):])
        prefix = f"/{kind}/{sanitize_owner_segment(uid)}/{investigation_id}/"
        if parsed.scheme == "https" and parsed.hostname and (parsed.hostname == "blob.vercel-storage.com" or parsed.hostname.endswith(".blob.vercel-storage.com")) and parsed.path.startswith(prefix):
            return
    raise ValueError("Storage object ownership mismatch")
