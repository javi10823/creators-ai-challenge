"""One shared demo login. A signed, httpOnly cookie; credentials come from the environment.

This is the minimal protection the brief asks for: it keeps strangers from burning the
model credits. It is not a user system."""

import secrets
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Request, Response
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel

from app.api.errors import ApiError
from app.config import Settings, get_settings

COOKIE = "session"
MAX_AGE = 7 * 24 * 3600
router = APIRouter(prefix="/api/auth", tags=["auth"])
_attempts: dict[str, deque[float]] = defaultdict(deque)


class LoginRequest(BaseModel):
    username: str
    password: str


class UserResponse(BaseModel):
    username: str
    role: str = "admin"


def _signer(settings: Settings) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings.session_secret, salt="demo-session")


def _session(request: Request) -> dict[str, str]:
    token = request.cookies.get(COOKIE)
    if not token:
        raise ApiError(401, "not_authenticated", "Please sign in.")
    try:
        data = _signer(get_settings()).loads(token, max_age=MAX_AGE)
    except (BadSignature, SignatureExpired) as exc:
        raise ApiError(
            401, "not_authenticated", "Your session expired. Please sign in again."
        ) from exc
    # Cookies issued before roles existed belong to the demo login, which is the admin.
    return {"u": str(data["u"]), "r": str(data.get("r", "admin"))}


def require_auth(request: Request) -> str:
    return _session(request)["u"]


def require_admin(request: Request) -> str:
    """Creator side, Inspector and metrics: floors and internal rules live here. A brand-role
    session (a real brand would get this one) must never reach them, least of all approvals."""
    sess = _session(request)
    if sess["r"] != "admin":
        raise ApiError(403, "forbidden", "This area is for the creator and the team.")
    return sess["u"]


def _throttle(key: str, limit: int = 5) -> None:
    """`limit` attempts per minute per key (address, and separately user name, since an address
    header can be spoofed): enough to stop guessing, never in a human's way."""
    now = time.monotonic()
    if len(_attempts) > 5000:  # bounded memory: drop keys whose window has emptied
        for k in [k for k, w in _attempts.items() if not w or now - w[-1] > 60]:
            del _attempts[k]
    window = _attempts[key]
    while window and now - window[0] > 60:
        window.popleft()
    if len(window) >= limit:
        raise ApiError(429, "too_many_attempts", "Too many sign-in attempts. Wait a minute.")
    window.append(now)


@router.post("/login", response_model=UserResponse)
async def login(body: LoginRequest, request: Request, response: Response) -> UserResponse:
    settings = get_settings()
    _throttle(request.client.host if request.client else "unknown")
    _throttle("user:" + body.username.casefold()[:64], limit=10)
    role = None
    for name, pw, r in (
        (settings.auth_username, settings.auth_password, "admin"),
        (settings.brand_username, settings.brand_password, "brand"),
    ):
        if not pw:
            continue  # a role with no password is disabled
        ok_user = secrets.compare_digest(body.username.encode(), name.encode())
        ok_pass = secrets.compare_digest(body.password.encode(), pw.encode())
        if ok_user and ok_pass:
            role = r
    if role is None:
        raise ApiError(401, "invalid_credentials", "Wrong username or password.")
    token = _signer(settings).dumps({"u": body.username, "r": role})
    response.set_cookie(
        COOKIE,
        token,
        max_age=MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/",
    )
    return UserResponse(username=body.username, role=role)


@router.post("/logout")
async def logout(response: Response) -> dict[str, str]:
    response.delete_cookie(COOKIE, path="/")
    return {"status": "signed_out"}


@router.get("/me", response_model=UserResponse)
async def me(request: Request) -> UserResponse:
    sess = _session(request)
    return UserResponse(username=sess["u"], role=sess["r"])
