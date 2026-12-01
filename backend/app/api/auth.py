"""One shared demo login. A signed, httpOnly cookie; credentials come from the environment.

This is the minimal protection the brief asks for: it keeps strangers from burning the
model credits. It is not a user system."""

import secrets
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, Request, Response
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


def _signer(settings: Settings) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings.session_secret, salt="demo-session")


def require_auth(request: Request) -> str:
    token = request.cookies.get(COOKIE)
    if not token:
        raise ApiError(401, "not_authenticated", "Please sign in.")
    try:
        data = _signer(get_settings()).loads(token, max_age=MAX_AGE)
    except (BadSignature, SignatureExpired) as exc:
        raise ApiError(
            401, "not_authenticated", "Your session expired. Please sign in again."
        ) from exc
    return str(data["u"])


def _throttle(ip: str) -> None:
    """5 attempts per minute per address: enough to stop guessing, never in a human's way."""
    now = time.monotonic()
    window = _attempts[ip]
    while window and now - window[0] > 60:
        window.popleft()
    if len(window) >= 5:
        raise ApiError(429, "too_many_attempts", "Too many sign-in attempts. Wait a minute.")
    window.append(now)


@router.post("/login", response_model=UserResponse)
async def login(body: LoginRequest, request: Request, response: Response) -> UserResponse:
    settings = get_settings()
    _throttle(request.client.host if request.client else "unknown")
    ok_user = secrets.compare_digest(body.username.encode(), settings.auth_username.encode())
    ok_pass = secrets.compare_digest(body.password.encode(), settings.auth_password.encode())
    if not (ok_user and ok_pass):
        raise ApiError(401, "invalid_credentials", "Wrong username or password.")
    token = _signer(settings).dumps({"u": body.username})
    response.set_cookie(
        COOKIE,
        token,
        max_age=MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/",
    )
    return UserResponse(username=body.username)


@router.post("/logout")
async def logout(response: Response) -> dict[str, str]:
    response.delete_cookie(COOKIE, path="/")
    return {"status": "signed_out"}


@router.get("/me", response_model=UserResponse)
async def me(user: str = Depends(require_auth)) -> UserResponse:
    return UserResponse(username=user)
