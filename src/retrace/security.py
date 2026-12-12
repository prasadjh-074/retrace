from dataclasses import dataclass
from hashlib import sha256
import hmac
import re
import secrets
from time import time
from uuid import UUID, uuid4

from argon2 import PasswordHasher, exceptions as argon_errors
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator

from .db import audit

PASSWORDS = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
DUMMY_HASH = PASSWORDS.hash(secrets.token_hex(32))
BEARER = HTTPBearer(auto_error=False)
EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
PII = re.compile(r"[\w.+-]+@[\w.-]+\.[\w-]+|(?<!\w)\+?\d[\d. ()-]{7,}\d(?!\w)")
TOKEN_PATTERN = re.compile(r"[a-zA-Z0-9_-]{43}\Z")


@dataclass(frozen=True)
class User:
    id: UUID
    display_name: str
    role: str
    station_code: str | None


class Credentials(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str) -> str:
        value = value.strip().casefold()
        if not EMAIL.fullmatch(value):
            raise ValueError("Enter a valid email address.")
        return value


class Registration(Credentials):
    display_name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=12, max_length=128)


def redact(text: str) -> str:
    return PII.sub("[redacted]", text)


def token_digest(token: str) -> bytes:
    return sha256(token.encode()).digest()


def authenticate(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(BEARER)) -> User:
    if credentials is None or not TOKEN_PATTERN.fullmatch(credentials.credentials):
        raise HTTPException(401, "Sign in to continue.", headers={"WWW-Authenticate": "Bearer"})
    with request.app.state.db.connection() as conn:
        row = conn.execute("""SELECT u.id,u.display_name,u.role,u.station_code
            FROM sessions s JOIN users u ON u.id=s.user_id
            WHERE s.token_hash=%s AND s.expires_at>now() AND u.active""",
            (token_digest(credentials.credentials),)).fetchone()
    if not row:
        raise HTTPException(401, "Session expired or invalid.", headers={"WWW-Authenticate": "Bearer"})
    return User(**row)


def roles(*permitted: str):
    def check(user: User = Depends(authenticate)) -> User:
        if user.role not in permitted:
            raise HTTPException(403, "This role cannot perform that action.")
        return user
    return check


def scope(user: User, station: str) -> None:
    if user.role != "admin" and user.station_code != station:
        raise HTTPException(404, "Record not found at this station.")


def rate_limit(db, bucket: str, subject: str, max_hits: int, seconds: int) -> None:
    start = int(time()) // seconds * seconds
    with db.connection() as conn:
        row = conn.execute("""INSERT INTO rate_windows (bucket,subject,window_start) VALUES (%s,%s,%s)
            ON CONFLICT (bucket,subject,window_start) DO UPDATE SET hits=rate_windows.hits+1
            RETURNING hits""", (bucket, sha256(subject.encode()).hexdigest(), start)).fetchone()
    if row["hits"] > max_hits:
        raise HTTPException(429, "Too many requests. Try again later.",
                            headers={"Retry-After": str(max(1, int(start + seconds - time())))})


def client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def insert_user(conn, email: str, password: str, name: str, role: str, station: str | None = None):
    row = conn.execute("""INSERT INTO users (id,email,display_name,password_hash,role,station_code)
                          VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (email) DO NOTHING RETURNING id""",
                       (uuid4(), email, name, PASSWORDS.hash(password), role, station)).fetchone()
    if row:
        audit(conn, "user.created", row["id"], row["id"], station)
    return row


def verify_user(row, supplied: str) -> bool:
    try:
        valid = PASSWORDS.verify(row["password_hash"] if row else DUMMY_HASH, supplied)
    except (argon_errors.VerificationError, argon_errors.InvalidHashError):
        return False
    return bool(valid and row and row["active"])


def sign_photo(key: str, user: UUID, photo: UUID, variant: str, expires: int) -> str:
    message = f"{user}:{photo}:{variant}:{expires}".encode()
    return hmac.new(key.encode(), message, "sha256").hexdigest()


def verify_photo(key: str, user: UUID, photo: UUID, variant: str, expires: int, sig: str) -> bool:
    return time() <= expires <= time() + 300 and hmac.compare_digest(sign_photo(key, user, photo, variant, expires), sig)
