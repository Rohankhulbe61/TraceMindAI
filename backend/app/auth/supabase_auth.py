"""Supabase JWT/Auth verification, investigator allowlist, and guest workspace lifecycle."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import threading
import time
from typing import Any, Dict, Optional

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import httpx
import jwt
from jwt import PyJWKClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.entities import GuestWorkspace, UserProfile, WorkspaceMember

logger = logging.getLogger(__name__)

LEGACY_LOCAL_UID = "local-default"

_bearer_scheme = HTTPBearer(auto_error=False)
_JWKS_LOCK = threading.Lock()
_JWKS_CLIENT_URL: str = ""
_JWKS_CLIENT: Optional[PyJWKClient] = None

_USERINFO_CACHE_LOCK = threading.Lock()
_USERINFO_CACHE: Dict[str, tuple[float, Dict[str, Any]]] = {}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _get_jwks_client(jwks_url: str) -> PyJWKClient:
    global _JWKS_CLIENT, _JWKS_CLIENT_URL
    with _JWKS_LOCK:
        if _JWKS_CLIENT is None or _JWKS_CLIENT_URL != jwks_url:
            _JWKS_CLIENT = PyJWKClient(jwks_url, cache_keys=False, lifespan=300, timeout=10)
            _JWKS_CLIENT_URL = jwks_url
        return _JWKS_CLIENT


def reset_auth_caches() -> None:
    """Clear cached JWKS and userinfo verification entries (useful in tests)."""
    global _JWKS_CLIENT, _JWKS_CLIENT_URL
    with _JWKS_LOCK:
        _JWKS_CLIENT = None
        _JWKS_CLIENT_URL = ""
    with _USERINFO_CACHE_LOCK:
        _USERINFO_CACHE.clear()


@dataclass
class WorkspaceUser:
    uid: str
    email: str = ""
    name: str = "Investigator"
    picture: str = ""
    account_type: str = "investigator"  # "guest" | "investigator"
    is_anonymous: bool = False
    workspace_expires_at: Optional[datetime] = None
    privacy_acknowledged: bool = False


def _verify_via_supabase_user_endpoint(token: str) -> Dict[str, Any]:
    """Verify a bearer access token server-side via Supabase Auth /auth/v1/user."""
    base_url = settings.normalized_supabase_url
    api_key = settings.supabase_publishable_key or settings.supabase_service_role_key
    if not base_url or not api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "AUTH_NOT_CONFIGURED",
                "message": "Authentication service is not configured.",
            },
        )

    token_digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now_ts = time.time()
    with _USERINFO_CACHE_LOCK:
        cached = _USERINFO_CACHE.get(token_digest)
        if cached and cached[0] > now_ts:
            return dict(cached[1])
        if cached:
            _USERINFO_CACHE.pop(token_digest, None)

    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(
                f"{base_url}/auth/v1/user",
                headers={
                    "apikey": api_key,
                    "Authorization": f"Bearer {token}",
                },
            )
    except httpx.HTTPError as exc:
        logger.warning("Supabase Auth user endpoint unreachable: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "AUTH_PROVIDER_UNAVAILABLE",
                "message": "Authentication provider is temporarily unavailable.",
            },
        ) from exc

    if resp.status_code in (401, 403):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Invalid or expired authentication token."},
        )
    if resp.status_code >= 500:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "AUTH_PROVIDER_UNAVAILABLE",
                "message": "Authentication provider returned an error.",
            },
        )
    if resp.status_code != 200:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Could not validate session token."},
        )

    user_obj = resp.json() or {}
    uid = str(user_obj.get("id") or "").strip()
    if not uid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Authenticated token missing user subject."},
        )

    claims: Dict[str, Any] = {
        "sub": uid,
        "email": str(user_obj.get("email") or ""),
        "role": str(user_obj.get("role") or ""),
        "is_anonymous": bool(user_obj.get("is_anonymous", False)),
        "user_metadata": user_obj.get("user_metadata") or {},
        "app_metadata": user_obj.get("app_metadata") or {},
    }
    with _USERINFO_CACHE_LOCK:
        if len(_USERINFO_CACHE) > 2048:
            expired_keys = [k for k, (exp, _) in _USERINFO_CACHE.items() if exp <= now_ts]
            for k in expired_keys:
                _USERINFO_CACHE.pop(k, None)
            if len(_USERINFO_CACHE) > 2048:
                for k in list(_USERINFO_CACHE.keys())[:512]:
                    _USERINFO_CACHE.pop(k, None)
        _USERINFO_CACHE[token_digest] = (now_ts + 45.0, claims)
    return claims


def verify_supabase_access_token(token: str) -> Dict[str, Any]:
    """Cryptographically verify a Supabase access token (JWKS, HS256 secret, or Auth API)."""
    if not token or not token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTH_REQUIRED", "message": "Authentication token is required."},
        )

    if not settings.is_auth_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "AUTH_NOT_CONFIGURED",
                "message": "Authentication is not configured on this server.",
            },
        )

    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Malformed authentication token."},
        ) from exc

    alg = str(header.get("alg") or "").upper()
    if not alg or alg == "NONE":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Unsupported token signing algorithm."},
        )

    issuer = f"{settings.normalized_supabase_url}/auth/v1" if settings.normalized_supabase_url else None
    decode_options = {
        "verify_signature": True,
        "verify_exp": True,
        "verify_aud": True,
        "verify_iss": bool(issuer),
        "require": ["sub", "exp"],
    }

    try:
        if alg == "HS256":
            if settings.supabase_jwt_secret:
                claims = jwt.decode(
                    token,
                    settings.supabase_jwt_secret,
                    algorithms=["HS256"],
                    audience="authenticated",
                    issuer=issuer,
                    options=decode_options,
                )
            else:
                # Legacy HS256 Supabase project without local JWT secret: verify via Supabase Auth API
                claims = _verify_via_supabase_user_endpoint(token)
                # The provider verified this exact bearer. Also enforce our audience,
                # issuer and expiry on every request, including cached provider results.
                verified = jwt.decode(token, options={**decode_options, "verify_signature": False},
                                      audience="authenticated", issuer=issuer)
                if verified["sub"] != claims["sub"]:
                    raise jwt.InvalidTokenError("Subject mismatch")
        elif alg in {"RS256", "RS384", "RS512", "ES256", "ES384", "EDDSA"}:
            jwks_url = settings.effective_jwks_url
            if not jwks_url:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail={
                        "code": "AUTH_NOT_CONFIGURED",
                        "message": "Supabase JWKS endpoint is not configured.",
                    },
                )
            try:
                jwk_client = _get_jwks_client(jwks_url)
                signing_key = jwk_client.get_signing_key_from_jwt(token)
            except jwt.PyJWKClientConnectionError as exc:
                logger.warning("JWKS fetch error: %s", exc)
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail={
                        "code": "AUTH_PROVIDER_UNAVAILABLE",
                        "message": "Unable to reach authentication signing keys.",
                    },
                ) from exc
            except jwt.PyJWKClientError as exc:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={"code": "INVALID_TOKEN", "message": "Token signing key could not be verified."},
                ) from exc

            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256", "RS384", "RS512", "ES256", "ES384", "EdDSA"],
                audience="authenticated",
                issuer=issuer,
                options=decode_options,
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "INVALID_TOKEN", "message": "Unsupported JWT algorithm."},
            )
    except HTTPException:
        raise
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "TOKEN_EXPIRED", "message": "Your session has expired. Please sign in again."},
        ) from exc
    except jwt.InvalidAudienceError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Invalid token audience."},
        ) from exc
    except jwt.InvalidIssuerError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Invalid token issuer."},
        ) from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Could not verify authentication token."},
        ) from exc

    sub = str(claims.get("sub") or "").strip()
    role = str(claims.get("role") or "").strip().lower()
    if not sub or sub == LEGACY_LOCAL_UID:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Token subject is invalid."},
        )
    if role != "authenticated":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Authenticated user session token is required."},
        )
    return claims


def _is_anonymous_claims(claims: Dict[str, Any]) -> bool:
    if claims.get("is_anonymous") is True:
        return True
    app_meta = claims.get("app_metadata") or {}
    if isinstance(app_meta, dict):
        if str(app_meta.get("provider") or "").lower() == "anonymous":
            return True
        providers = app_meta.get("providers") or []
        if isinstance(providers, list) and providers == ["anonymous"]:
            return True
    return False


def _is_approved_investigator(db: Session, uid: str) -> bool:
    if uid in settings.allowed_user_id_set:
        return True
    member = (
        db.query(WorkspaceMember)
        .filter(WorkspaceMember.uid == uid, WorkspaceMember.is_active.is_(True))
        .first()
    )
    return member is not None


def _ensure_guest_workspace(db: Session, uid: str) -> GuestWorkspace:
    now = _utcnow()
    gw = db.query(GuestWorkspace).filter(GuestWorkspace.uid == uid).first()
    if gw is None:
        gw = GuestWorkspace(
            uid=uid,
            status="ACTIVE",
            privacy_acknowledged=False,
            created_at=now,
            expires_at=now + timedelta(hours=settings.guest_workspace_expiry_hours),
            last_activity_at=now,
        )
        db.add(gw)
        try:
            db.commit()
            db.refresh(gw)
            return gw
        except IntegrityError:
            db.rollback()
            gw = db.query(GuestWorkspace).filter(GuestWorkspace.uid == uid).first()
            if gw is None:
                raise

    if gw.status in {"DELETED", "DELETING"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "GUEST_WORKSPACE_DELETED",
                "message": "This temporary guest workspace was deleted. Start a new guest session to continue.",
            },
        )
    if gw.status == "CONVERTED":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "INVESTIGATOR_NOT_APPROVED",
                "message": "This workspace was converted to a permanent account. Sign in with your permanent credentials.",
            },
        )

    exp = _as_utc(gw.expires_at)
    if gw.status == "EXPIRED" or (exp is not None and exp <= now):
        if gw.status != "EXPIRED":
            gw.status = "EXPIRED"
            db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "GUEST_WORKSPACE_EXPIRED",
                "message": (
                    f"Your temporary guest workspace expired after {settings.guest_workspace_expiry_hours} hours. "
                    "Start a new guest session or sign in as an approved investigator."
                ),
            },
        )

    # Touch activity at most once every 60 seconds to avoid unnecessary writes
    last_act = _as_utc(gw.last_activity_at)
    if last_act is None or (now - last_act).total_seconds() >= 60:
        gw.last_activity_at = now
        db.commit()
        db.refresh(gw)
    return gw


def _ensure_user_profile(
    db: Session,
    *,
    uid: str,
    email: str,
    display_name: str,
    picture: str,
    account_type: str,
) -> UserProfile:
    profile = db.query(UserProfile).filter(UserProfile.uid == uid).first()
    if profile is not None:
        changed = False
        if profile.account_type != account_type:
            profile.account_type = account_type
            changed = True
        if email and not profile.email:
            profile.email = email
            changed = True
        if display_name and not profile.display_name:
            profile.display_name = display_name
            changed = True
        if changed:
            db.commit()
            db.refresh(profile)
        return profile

    profile = UserProfile(
        uid=uid,
        email=email,
        display_name=display_name,
        photo_url=picture,
        workspace_name=(
            "Temporary Guest Workspace"
            if account_type == "guest"
            else "Digital Forensics Workspace"
        ),
        role="Guest Evaluator" if account_type == "guest" else "Cybercrime Investigator",
        account_type=account_type,
        storage_mode="CLOUD" if settings.is_durable_object_storage else "LOCAL",
        theme_preference="dark",
        onboarding_completed=True,
    )
    db.add(profile)
    try:
        db.commit()
        db.refresh(profile)
        return profile
    except IntegrityError:
        db.rollback()
        existing = db.query(UserProfile).filter(UserProfile.uid == uid).first()
        if existing is not None:
            return existing
        raise


def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> WorkspaceUser:
    """Authenticate and authorize every protected request via verified Supabase JWT."""
    from app.services.rate_limit_service import enforce_request_rate_limits

    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "AUTH_REQUIRED",
                "message": "Authentication required. Sign in or continue as a guest.",
            },
        )

    claims = verify_supabase_access_token(credentials.credentials)
    uid = str(claims["sub"]).strip()
    is_anon = _is_anonymous_claims(claims)

    if is_anon:
        if not settings.guest_mode_enabled:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "GUEST_MODE_DISABLED",
                    "message": "Guest access is currently disabled by the administrator.",
                },
            )
        enforce_request_rate_limits(request, uid=uid, account_type="guest")
        gw = _ensure_guest_workspace(db, uid)
        profile = _ensure_user_profile(
            db,
            uid=uid,
            email="",
            display_name="Guest Investigator",
            picture="",
            account_type="guest",
        )
        return WorkspaceUser(
            uid=uid,
            email="",
            name=profile.display_name or "Guest Investigator",
            picture="",
            account_type="guest",
            is_anonymous=True,
            workspace_expires_at=_as_utc(gw.expires_at),
            privacy_acknowledged=bool(gw.privacy_acknowledged),
        )

    # Permanent investigator path: require explicit backend allowlist/membership
    if not _is_approved_investigator(db, uid):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "INVESTIGATOR_NOT_APPROVED",
                "message": (
                    "This account is not authorized for permanent investigator access. "
                    "Contact the TraceMind AI project administrator to approve your User ID."
                ),
            },
        )

    # Protect converted accounts from guest cleanup immediately upon non-anonymous login
    existing_gw = db.query(GuestWorkspace).filter(GuestWorkspace.uid == uid).first()
    if existing_gw is not None and existing_gw.status not in {"CONVERTED", "DELETED"}:
        existing_gw.status = "CONVERTED"
        db.commit()

    enforce_request_rate_limits(request, uid=uid, account_type="investigator")
    user_meta = claims.get("user_metadata") or {}
    email = str(claims.get("email") or "").strip()
    raw_name = ""
    if isinstance(user_meta, dict):
        raw_name = str(user_meta.get("full_name") or user_meta.get("name") or "").strip()
    default_name = raw_name or (email.split("@")[0] if "@" in email else "Investigator")
    picture = str(user_meta.get("avatar_url") or "") if isinstance(user_meta, dict) else ""

    profile = _ensure_user_profile(
        db,
        uid=uid,
        email=email,
        display_name=default_name,
        picture=picture,
        account_type="investigator",
    )
    return WorkspaceUser(
        uid=uid,
        email=profile.email or email,
        name=profile.display_name or default_name,
        picture=profile.photo_url or picture,
        account_type="investigator",
        is_anonymous=False,
        workspace_expires_at=None,
        privacy_acknowledged=True,
    )
