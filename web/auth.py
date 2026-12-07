"""
Authentication routes and FastAPI dependencies for the dashboard.

Clients authenticate with either:
- the HttpOnly `yard_session` cookie set by /api/auth/login (browser dashboard), or
- an `Authorization: Bearer <token>` header (scripts / API clients).

The module-level `service` is looked up at request time, so tests can swap it
for an isolated in-memory AuthService.
"""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from problem2.core.auth import (
    AuthError,
    AuthService,
    PublicUser,
    Role,
    UserRecord,
    role_satisfies,
)

SESSION_COOKIE = "yard_session"

# First-admin setup is only allowed from the server machine itself: run_demo.py
# binds to 0.0.0.0, so anyone on the LAN could otherwise claim the admin account.
SETUP_ALLOWED_HOSTS = {"127.0.0.1", "::1", "localhost"}

service = AuthService()

router = APIRouter(prefix="/api", tags=["auth"])


# --- Request models ---

class LoginRequest(BaseModel):
    username: str
    password: str


class SetupRequest(BaseModel):
    username: str
    password: str
    display_name: str = ""


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class CreateUserRequest(BaseModel):
    username: str
    password: str
    role: Role = Role.VIEWER
    display_name: str = ""


class UpdateUserRequest(BaseModel):
    role: Optional[Role] = None
    password: Optional[str] = None


# --- Dependencies ---

def extract_token(request: Request) -> Optional[str]:
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip() or None
    return request.cookies.get(SESSION_COOKIE)


def get_optional_user(request: Request) -> Optional[UserRecord]:
    token = extract_token(request)
    if not token:
        return None
    sess = service.sessions.get(token)
    if not sess:
        return None
    # Role is read from the store on every request, so role changes and
    # deletions take effect immediately.
    return service.users.get(sess.username)


def get_current_user(request: Request) -> UserRecord:
    user = get_optional_user(request)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_role(required: Role):
    def dependency(user: UserRecord = Depends(get_current_user)) -> UserRecord:
        if not role_satisfies(user.role, required):
            raise HTTPException(
                status_code=403,
                detail=f"This action requires the '{required.value}' role (you are '{user.role.value}').",
            )
        return user

    return dependency


require_viewer = require_role(Role.VIEWER)
require_operator = require_role(Role.OPERATOR)
require_admin = require_role(Role.ADMIN)


# --- Helpers ---

def _start_session(request: Request, response: Response, user: UserRecord) -> dict:
    token, sess = service.sessions.create(user.username)
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=service.sessions.ttl_seconds,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
        path="/",
    )
    return {
        "user": PublicUser.from_record(user).model_dump(mode="json"),
        "token": token,
        "expires_at": sess.expires_at,
    }


# --- Session endpoints ---

@router.get("/auth/status")
def auth_status(request: Request):
    """Public: tells the login page whether first-run setup is needed and who is signed in."""
    user = get_optional_user(request)
    return {
        "needs_setup": not service.users.has_users(),
        "authenticated": user is not None,
        "user": PublicUser.from_record(user).model_dump(mode="json") if user else None,
    }


@router.post("/auth/setup")
def initial_setup(req: SetupRequest, request: Request, response: Response):
    """Creates the first admin account. Only works while no users exist, and only from localhost."""
    client_host = request.client.host if request.client else ""
    if client_host not in SETUP_ALLOWED_HOSTS:
        raise HTTPException(
            status_code=403,
            detail="Initial setup must be performed from the server machine (http://localhost).",
        )
    if service.users.has_users():
        raise HTTPException(status_code=409, detail="Setup already completed. Please sign in.")
    try:
        user = service.users.create_user(req.username, req.password, Role.ADMIN, req.display_name)
    except AuthError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _start_session(request, response, user)


@router.post("/auth/login")
def login(req: LoginRequest, request: Request, response: Response):
    retry_after = service.rate_limiter.retry_after(req.username)
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail=f"Too many failed attempts. Try again in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )
    user = service.users.authenticate(req.username, req.password)
    if user is None:
        service.rate_limiter.record_failure(req.username)
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    service.rate_limiter.record_success(req.username)
    return _start_session(request, response, user)


@router.post("/auth/logout")
def logout(request: Request, response: Response):
    token = extract_token(request)
    if token:
        service.sessions.revoke(token)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"success": True}


@router.get("/auth/me")
def me(user: UserRecord = Depends(get_current_user)):
    return PublicUser.from_record(user).model_dump(mode="json")


@router.post("/auth/change-password")
def change_password(req: ChangePasswordRequest, request: Request, user: UserRecord = Depends(get_current_user)):
    if not service.users.authenticate(user.username, req.current_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    try:
        service.users.set_password(user.username, req.new_password)
    except AuthError as e:
        raise HTTPException(status_code=400, detail=str(e))
    # Sign out every other device using the old password.
    service.sessions.revoke_user(user.username, except_token=extract_token(request))
    return {"success": True, "message": "Password updated."}


# --- User management (admin) ---

@router.get("/users")
def list_users(_: UserRecord = Depends(require_admin)) -> List[dict]:
    return [PublicUser.from_record(u).model_dump(mode="json") for u in service.users.list_users()]


@router.post("/users", status_code=201)
def create_user(req: CreateUserRequest, _: UserRecord = Depends(require_admin)):
    try:
        user = service.users.create_user(req.username, req.password, req.role, req.display_name)
    except AuthError as e:
        status = 409 if "already exists" in str(e) else 400
        raise HTTPException(status_code=status, detail=str(e))
    return PublicUser.from_record(user).model_dump(mode="json")


@router.patch("/users/{username}")
def update_user(username: str, req: UpdateUserRequest, admin: UserRecord = Depends(require_admin)):
    if service.users.get(username) is None:
        raise HTTPException(status_code=404, detail=f"User '{username}' not found.")
    try:
        if req.role is not None:
            service.users.set_role(username, req.role)
        if req.password is not None:
            service.users.set_password(username, req.password)
            service.sessions.revoke_user(username.strip().lower())
    except AuthError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return PublicUser.from_record(service.users.get(username)).model_dump(mode="json")


@router.delete("/users/{username}")
def delete_user(username: str, admin: UserRecord = Depends(require_admin)):
    name = username.strip().lower()
    if name == admin.username:
        raise HTTPException(status_code=400, detail="You cannot delete your own account.")
    if service.users.get(name) is None:
        raise HTTPException(status_code=404, detail=f"User '{name}' not found.")
    try:
        service.users.delete_user(name)
    except AuthError as e:
        raise HTTPException(status_code=400, detail=str(e))
    service.sessions.revoke_user(name)
    return {"success": True}
