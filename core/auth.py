"""
User authentication for the Scrap Yard Operations dashboard.

Stdlib-only (no extra dependencies):
- Password hashing: scrypt with a per-user random salt.
- UserStore: persistent JSON user registry (pass path=None for isolated tests).
- SessionManager: in-memory opaque session tokens (stored hashed) with expiry.
- LoginRateLimiter: per-username lockout after repeated failed logins.

Roles are ordered: viewer < operator < admin.
- viewer:   read-only dashboard access (yard state, recommendations, sim status).
- operator: commits placements, tunes furnace demand, drives the DES simulation.
- admin:    everything above plus yard clear/reset and user management.
"""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from pydantic import BaseModel, Field

DEFAULT_USERS_FILE = Path(__file__).resolve().parent.parent / "data" / "users.json"

SESSION_TTL_SECONDS = 12 * 60 * 60  # One plant shift
MIN_PASSWORD_LENGTH = 8
USERNAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{2,31}$")

# scrypt parameters (~16 MB memory, tens of ms per hash)
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


class Role(str, Enum):
    VIEWER = "viewer"
    OPERATOR = "operator"
    ADMIN = "admin"


ROLE_RANK: Dict[Role, int] = {Role.VIEWER: 0, Role.OPERATOR: 1, Role.ADMIN: 2}


def role_satisfies(role: Role, required: Role) -> bool:
    return ROLE_RANK[role] >= ROLE_RANK[required]


class AuthError(Exception):
    """Raised for invalid user-management operations (bad input, duplicates, etc.)."""


# ------------------------------------------------------------------------------
# Password hashing
# ------------------------------------------------------------------------------

def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def hash_password(password: str) -> str:
    """Returns an encoded scrypt hash: scrypt$n$r$p$salt$hash."""
    salt = os.urandom(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_SCRYPT_DKLEN
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algo, n, r, p, salt_b64, hash_b64 = encoded.split("$")
        if algo != "scrypt":
            return False
        expected = base64.b64decode(hash_b64)
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=base64.b64decode(salt_b64),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


# Used to equalize login timing when the username does not exist.
_DUMMY_HASH = hash_password(secrets.token_hex(16))


def validate_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AuthError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password) > 256:
        raise AuthError("Password must be at most 256 characters.")


def normalize_username(username: str) -> str:
    name = username.strip().lower()
    if not USERNAME_PATTERN.match(name):
        raise AuthError(
            "Username must be 3-32 characters: lowercase letters, digits, '.', '_' or '-', "
            "starting with a letter or digit."
        )
    return name


# ------------------------------------------------------------------------------
# Users
# ------------------------------------------------------------------------------

class UserRecord(BaseModel):
    username: str
    display_name: str = ""
    role: Role = Role.VIEWER
    password_hash: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class PublicUser(BaseModel):
    """User fields safe to return over the API (never includes the hash)."""
    username: str
    display_name: str
    role: Role
    created_at: str

    @classmethod
    def from_record(cls, rec: UserRecord) -> "PublicUser":
        return cls(
            username=rec.username,
            display_name=rec.display_name or rec.username,
            role=rec.role,
            created_at=rec.created_at,
        )


class UserStore:
    """
    User registry persisted to JSON. Mirrors ScrapPlacementEngine's persistence:
    pass path=None in tests to keep everything in memory.
    """

    def __init__(self, path: Optional[Union[Path, str]] = DEFAULT_USERS_FILE):
        self.path: Optional[Path] = Path(path) if path else None
        self._users: Dict[str, UserRecord] = {}
        self._lock = threading.RLock()
        if self.path and self.path.exists():
            self._load()

    def _load(self):
        data = json.loads(self.path.read_text())
        self._users = {u["username"]: UserRecord.model_validate(u) for u in data.get("users", [])}

    def _save(self):
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"users": [u.model_dump(mode="json") for u in self._users.values()]}
        tmp = self.path.with_suffix(".tmp")
        # Owner-only permissions: the file holds password hashes.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp, self.path)

    def has_users(self) -> bool:
        return bool(self._users)

    def get(self, username: str) -> Optional[UserRecord]:
        return self._users.get(username.strip().lower())

    def list_users(self) -> List[UserRecord]:
        return sorted(self._users.values(), key=lambda u: u.username)

    def count_admins(self) -> int:
        return sum(1 for u in self._users.values() if u.role == Role.ADMIN)

    def create_user(
        self, username: str, password: str, role: Role = Role.VIEWER, display_name: str = ""
    ) -> UserRecord:
        name = normalize_username(username)
        validate_password(password)
        with self._lock:
            if name in self._users:
                raise AuthError(f"User '{name}' already exists.")
            rec = UserRecord(
                username=name,
                display_name=display_name.strip()[:64],
                role=role,
                password_hash=hash_password(password),
            )
            self._users[name] = rec
            self._save()
            return rec

    def delete_user(self, username: str) -> None:
        name = username.strip().lower()
        with self._lock:
            rec = self._users.get(name)
            if not rec:
                raise AuthError(f"User '{name}' not found.")
            if rec.role == Role.ADMIN and self.count_admins() <= 1:
                raise AuthError("Cannot delete the last remaining admin.")
            del self._users[name]
            self._save()

    def set_role(self, username: str, role: Role) -> UserRecord:
        name = username.strip().lower()
        with self._lock:
            rec = self._users.get(name)
            if not rec:
                raise AuthError(f"User '{name}' not found.")
            if rec.role == Role.ADMIN and role != Role.ADMIN and self.count_admins() <= 1:
                raise AuthError("Cannot demote the last remaining admin.")
            rec.role = role
            self._save()
            return rec

    def set_password(self, username: str, new_password: str) -> None:
        validate_password(new_password)
        name = username.strip().lower()
        with self._lock:
            rec = self._users.get(name)
            if not rec:
                raise AuthError(f"User '{name}' not found.")
            rec.password_hash = hash_password(new_password)
            self._save()

    def authenticate(self, username: str, password: str) -> Optional[UserRecord]:
        rec = self.get(username)
        if rec is None:
            verify_password(password, _DUMMY_HASH)  # constant-ish timing for unknown users
            return None
        return rec if verify_password(password, rec.password_hash) else None


# ------------------------------------------------------------------------------
# Sessions
# ------------------------------------------------------------------------------

class Session(BaseModel):
    username: str
    created_at: float
    expires_at: float


class SessionManager:
    """
    Opaque bearer tokens kept in memory. Only a SHA-256 of each token is stored,
    so a memory dump of the session table cannot be replayed. Sessions are lost on
    server restart (users simply sign in again).
    """

    def __init__(self, ttl_seconds: int = SESSION_TTL_SECONDS, clock=time.time):
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._sessions: Dict[str, Session] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create(self, username: str) -> Tuple[str, Session]:
        token = secrets.token_urlsafe(32)
        now = self._clock()
        sess = Session(username=username, created_at=now, expires_at=now + self.ttl_seconds)
        with self._lock:
            self._purge_expired(now)
            self._sessions[self._key(token)] = sess
        return token, sess

    def get(self, token: str) -> Optional[Session]:
        if not token:
            return None
        key = self._key(token)
        with self._lock:
            sess = self._sessions.get(key)
            if sess and sess.expires_at <= self._clock():
                del self._sessions[key]
                return None
            return sess

    def revoke(self, token: str) -> None:
        with self._lock:
            self._sessions.pop(self._key(token), None)

    def revoke_user(self, username: str, except_token: Optional[str] = None) -> None:
        keep = self._key(except_token) if except_token else None
        with self._lock:
            for key in [k for k, s in self._sessions.items() if s.username == username and k != keep]:
                del self._sessions[key]

    def _purge_expired(self, now: float) -> None:
        for key in [k for k, s in self._sessions.items() if s.expires_at <= now]:
            del self._sessions[key]


# ------------------------------------------------------------------------------
# Brute-force protection
# ------------------------------------------------------------------------------

class LoginRateLimiter:
    """Locks a username for `lockout_seconds` after `max_failures` within `window_seconds`."""

    def __init__(self, max_failures: int = 5, window_seconds: int = 900, lockout_seconds: int = 300, clock=time.time):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self.lockout_seconds = lockout_seconds
        self._clock = clock
        self._failures: Dict[str, List[float]] = {}
        self._locked_until: Dict[str, float] = {}
        self._lock = threading.Lock()

    def retry_after(self, username: str) -> int:
        """Seconds until the username may try again (0 if not locked)."""
        key = username.strip().lower()
        with self._lock:
            until = self._locked_until.get(key, 0.0)
            remaining = until - self._clock()
            if remaining <= 0:
                self._locked_until.pop(key, None)
                return 0
            return int(remaining) + 1

    def record_failure(self, username: str) -> None:
        key = username.strip().lower()
        now = self._clock()
        with self._lock:
            recent = [t for t in self._failures.get(key, []) if now - t < self.window_seconds]
            recent.append(now)
            if len(recent) >= self.max_failures:
                self._locked_until[key] = now + self.lockout_seconds
                recent = []
            self._failures[key] = recent

    def record_success(self, username: str) -> None:
        key = username.strip().lower()
        with self._lock:
            self._failures.pop(key, None)
            self._locked_until.pop(key, None)


class AuthService:
    """Bundles the auth components the web layer uses (swappable in tests)."""

    def __init__(
        self,
        user_store: Optional[UserStore] = None,
        sessions: Optional[SessionManager] = None,
        rate_limiter: Optional[LoginRateLimiter] = None,
    ):
        self.users = user_store if user_store is not None else UserStore()
        self.sessions = sessions if sessions is not None else SessionManager()
        self.rate_limiter = rate_limiter if rate_limiter is not None else LoginRateLimiter()
