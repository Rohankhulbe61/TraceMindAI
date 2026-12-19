"""Thread-safe sliding-window API rate limiting for users and client IPs."""

from collections import deque
from ipaddress import ip_address, ip_network
import math
import threading
import time
from typing import Deque, Dict, Tuple

from fastapi import HTTPException, Request, status

from app.config import settings


_RATE_LOCK = threading.Lock()
_USER_WINDOWS: Dict[str, Deque[float]] = {}
_IP_WINDOWS: Dict[str, Deque[float]] = {}
_WINDOW_SECONDS = 60.0


def reset_rate_limiter() -> None:
    """Clear in-memory rate-limit counters (used in automated tests)."""
    with _RATE_LOCK:
        _USER_WINDOWS.clear()
        _IP_WINDOWS.clear()


def extract_client_ip(request: Request) -> str:
    """Extract client IP safely without trusting arbitrary headers unless proxy trust is enabled."""
    if settings.trust_proxy_headers and request.client and settings.trusted_proxy_cidrs:
        try:
            networks = [ip_network(item.strip()) for item in settings.trusted_proxy_cidrs.split(",")]
            peer = ip_address(request.client.host)
            for hop in reversed(request.headers.get("x-forwarded-for", "").split(",")):
                if not any(peer in network for network in networks):
                    break
                peer = ip_address(hop.strip())
            return str(peer)
        except ValueError:
            pass
    if request.client and request.client.host:
        return str(request.client.host)[:64]
    return "unknown"


def _check_sliding_window(
    store: Dict[str, Deque[float]],
    key: str,
    limit: int,
    now: float,
) -> Tuple[bool, int]:
    """Return (allowed, retry_after_seconds) for a 60-second sliding window."""
    cutoff = now - _WINDOW_SECONDS
    dq = store.get(key)
    if dq is None:
        dq = deque()
        store[key] = dq
    while dq and dq[0] <= cutoff:
        dq.popleft()
    if len(dq) >= limit:
        oldest = dq[0]
        retry_after = max(1, int(math.ceil((oldest + _WINDOW_SECONDS) - now)))
        return False, retry_after
    dq.append(now)

    # Periodic lightweight cleanup of stale buckets to keep memory bounded
    if len(store) > 4096:
        stale = [k for k, v in store.items() if not v or v[-1] <= cutoff]
        for k in stale[:1024]:
            store.pop(k, None)
    return True, 0


def enforce_request_rate_limits(request: Request, *, uid: str, account_type: str) -> None:
    """Enforce per-user and conservative per-IP API request limits.

    Note: In-memory sliding windows are process-local. Under multi-replica Azure
    scaling, each replica enforces this bound independently; database-backed
    QuotaReservation handles cross-replica enforcement for expensive operations.
    """
    now = time.monotonic()
    user_limit = (
        settings.guest_max_api_requests_per_minute
        if account_type == "guest"
        else settings.investigator_max_api_requests_per_minute
    )
    client_ip = extract_client_ip(request)

    with _RATE_LOCK:
        ok_user, retry_user = _check_sliding_window(_USER_WINDOWS, f"u:{uid}", user_limit, now)
        if not ok_user:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "RATE_LIMIT_EXCEEDED",
                    "quota_type": "api_requests_per_minute",
                    "limit": user_limit,
                    "retry_after_seconds": retry_user,
                    "message": f"Too many API requests ({user_limit}/minute limit). Retry in {retry_user}s.",
                },
                headers={"Retry-After": str(retry_user)},
            )

        ok_ip, retry_ip = _check_sliding_window(
            _IP_WINDOWS, f"ip:{client_ip}", settings.ip_rate_limit_per_minute, now
        )
        if not ok_ip:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "IP_RATE_LIMIT_EXCEEDED",
                    "quota_type": "ip_requests_per_minute",
                    "limit": settings.ip_rate_limit_per_minute,
                    "retry_after_seconds": retry_ip,
                    "message": f"Network request rate limit reached. Retry in {retry_ip}s.",
                },
                headers={"Retry-After": str(retry_ip)},
            )
