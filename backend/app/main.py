"""FastAPI application entrypoint and router registration."""

from contextlib import asynccontextmanager
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.seed import seed_defaults
from app.db.session import Base, get_engine, get_session_factory


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize DB tables (dev/test) and seed default global templates/agents/profiles."""
    configure_logging()
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with get_session_factory()() as db:
        await seed_defaults(db)
    yield


def create_app() -> FastAPI:
    """Create configured FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title="ClipForge Hybrid Multi-Agent API",
        version="2.0.0",
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/v1/docs",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_origin, "http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = req_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        return response

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        req_id = getattr(request.state, "request_id", str(uuid.uuid4()))
        if isinstance(exc.detail, dict) and "code" in exc.detail:
            body = {"error": {**exc.detail, "request_id": exc.detail.get("request_id") or req_id}}
        else:
            body = {
                "error": {
                    "code": "http_error",
                    "message": str(exc.detail),
                    "details": [],
                    "request_id": req_id,
                }
            }
        return JSONResponse(status_code=exc.status_code, content=body)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        req_id = getattr(request.state, "request_id", str(uuid.uuid4()))
        details = [
            {"field": ".".join(str(x) for x in err.get("loc", [])), "issue": err.get("msg", "invalid")}
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "Request validation failed.",
                    "details": details,
                    "request_id": req_id,
                }
            },
        )

    # Register v1 routers
    from app.api.v1 import auth, health, notifications, projects, sources  # noqa: PLC0415

    prefix = "/api/v1"
    app.include_router(health.router, prefix=prefix)
    app.include_router(auth.router, prefix=prefix)
    app.include_router(projects.router, prefix=prefix)
    app.include_router(sources.router, prefix=prefix)
    app.include_router(notifications.router, prefix=prefix)

    # Optional Stage 2-7 routers registered dynamically as implemented
    for mod_name in ("workflows", "usage", "clips", "approvals", "exports", "publishing", "analytics"):
        try:
            mod = __import__(f"app.api.v1.{mod_name}", fromlist=["router"])
            app.include_router(mod.router, prefix=prefix)
        except ImportError:
            pass

    return app


app = create_app()
