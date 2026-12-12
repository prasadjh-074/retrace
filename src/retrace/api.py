from contextlib import asynccontextmanager
import hmac
import logging
import secrets
from time import perf_counter
from typing import Annotated

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from psycopg import OperationalError
from psycopg_pool import PoolTimeout

from .claims import router as claims
from .config import Settings
from .db import get_pool
from .inventory import router as inventory
from .operations import metrics_counts, router as operations
from .security import (
    BEARER, Credentials, Registration, User, authenticate, client_key, insert_user, rate_limit, token_digest,
    verify_user,
)
from .store import PrivateStore

log = logging.getLogger(__name__)
REQUESTS = Counter("retrace_http_requests", "HTTP requests", ["method", "route", "status"])
LATENCY = Histogram("retrace_http_seconds", "HTTP response header latency", ["method", "route"])


class RequestLimit:
    def __init__(self, app, maximum: int):
        self.app = app
        self.maximum = maximum

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        declared = headers.get(b"content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > self.maximum):
            await JSONResponse({"detail": "Request exceeds the upload limit."}, status_code=413)(scope, receive, send)
            return
        consumed = 0

        async def limited_receive():
            nonlocal consumed
            message = await receive()
            consumed += len(message.get("body", b""))
            if consumed > self.maximum:
                raise HTTPException(413, "Request exceeds the upload limit.")
            return message

        await self.app(scope, limited_receive, send)


def create_app(settings: Settings | None = None, *, object_store=None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app):
        app.state.db = get_pool(settings.database_url)
        app.state.db.open(wait=True, timeout=8)
        app.state.settings = settings
        app.state.store = object_store or PrivateStore(settings)
        try:
            yield
        finally:
            app.state.db.close()

    app = FastAPI(title="RETRACE API", version="0.1.0", lifespan=lifespan)
    app.include_router(inventory)
    app.include_router(claims)
    app.include_router(operations)
    app.add_middleware(RequestLimit, maximum=34 * 1024 * 1024)
    viewer = Annotated[User, Depends(authenticate)]

    @app.middleware("http")
    async def observe(request: Request, call_next):
        start = perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["Server-Timing"] = f"app;dur={(perf_counter() - start) * 1000:.3f}"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Frame-Options"] = "DENY"
            if request.url.path.startswith("/api"):
                response.headers["Cache-Control"] = "private, no-store"
            return response
        finally:
            route = getattr(request.scope.get("route"), "path", "unmatched")
            REQUESTS.labels(request.method, route, str(status)).inc()
            LATENCY.labels(request.method, route).observe(perf_counter() - start)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # Validation responses never repeat submitted passwords or private evidence.
        safe = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return JSONResponse({"detail": safe}, status_code=422)

    @app.exception_handler(BotoCoreError)
    @app.exception_handler(ClientError)
    @app.exception_handler(OperationalError)
    @app.exception_handler(PoolTimeout)
    async def dependency_error(request, exc):
        log.warning("Dependency unavailable (%s).", type(exc).__name__)
        return JSONResponse({"detail": "A required service is temporarily unavailable."}, status_code=503)

    @app.get("/healthz")
    def health():
        return {"status": "up"}

    @app.get("/readyz")
    def readiness(request: Request):
        with request.app.state.db.connection() as conn:
            conn.execute("SELECT 1 FROM schema_migrations LIMIT 1")
        request.app.state.store.initialize_bucket()
        return {"status": "ready"}

    @app.get("/metrics", include_in_schema=False)
    def metrics(request: Request):
        expected = settings.metrics_token
        if expected and not hmac.compare_digest(
            request.headers.get("Authorization", ""), f"Bearer {expected.get_secret_value()}"
        ):
            raise HTTPException(401, "Metrics credentials required.")
        with request.app.state.db.connection() as conn:
            metrics_counts(conn)
        return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})

    @app.post("/api/auth/register", status_code=201)
    def register(payload: Registration, request: Request):
        db = request.app.state.db
        rate_limit(db, "register", client_key(request), 10, 3600)
        with db.connection() as conn:
            row = insert_user(conn, payload.email, payload.password, payload.display_name, "passenger")
        if not row:
            raise HTTPException(409, "Could not register this account.")
        return {"id": row["id"]}

    @app.post("/api/auth/login")
    def login(payload: Credentials, request: Request):
        db = request.app.state.db
        rate_limit(db, "login.ip", client_key(request), 30, 900)
        rate_limit(db, "login.account", payload.email, 10, 900)
        with db.connection() as conn:
            row = conn.execute("""SELECT id,display_name,role,station_code,password_hash,active FROM users WHERE email=%s""",
                               (payload.email,)).fetchone()
            if not verify_user(row, payload.password):
                raise HTTPException(401, "Invalid credentials.")
            token = secrets.token_urlsafe(32)
            conn.execute("INSERT INTO sessions VALUES (%s,%s,now()+make_interval(hours=>%s))",
                         (token_digest(token), row["id"], settings.session_hours))
        return {"token": token, "user": {key: row[key] for key in ("id", "display_name", "role", "station_code")}}

    @app.get("/api/auth/me")
    def me(user: viewer):
        return user

    @app.post("/api/auth/logout", status_code=204)
    def logout(request: Request, user: viewer, auth=Depends(BEARER)):
        with request.app.state.db.connection() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash=%s AND user_id=%s",
                         (token_digest(auth.credentials), user.id))
        return Response(status_code=204)

    return app
