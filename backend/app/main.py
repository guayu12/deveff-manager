from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine, inspect
from sqlalchemy.orm import sessionmaker
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api import (
    accounts,
    auth,
    defects,
    deployments,
    health,
    insights,
    merge_queue,
    push,
    requirements,
    sync,
    uat_support,
    versions,
    workbench,
)
from app.core.config import Settings, get_settings
from app.core.database import begin_immediate_if_sqlite, build_engine
from app.core.security import get_current_account, require_manager_role, verify_web_origin
from app.services.mirror_merge_service import reconcile_mirror_with_workbench

API_ROOT = "/api/v1"


def create_app(db_engine: Engine | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    active_engine = db_engine or build_engine(settings.resolved_database_url)
    factory = sessionmaker(bind=active_engine, autoflush=False, expire_on_commit=False)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        tables = set(inspect(active_engine).get_table_names())
        if not {"accounts", "sessions", "shenbing_mirror_items", "sync_merge_candidates"} <= tables:
            raise RuntimeError("Database schema is missing. Run deveff.sh init first.")
        with factory() as db, begin_immediate_if_sqlite(db):
            reconcile_mirror_with_workbench(db)
            db.commit()
        try:
            yield
        finally:
            if db_engine is None:
                active_engine.dispose()

    development = settings.deveff_env == "development"
    app = FastAPI(
        title="DevEff Manager API",
        docs_url="/docs" if development else None,
        redoc_url="/redoc" if development else None,
        openapi_url="/openapi.json" if development else None,
        lifespan=lifespan,
    )
    app.state.session_factory = factory
    app.state.settings = settings
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[settings.web_host], www_redirect=False)

    @app.middleware("http")
    async def prevent_api_caching(
        request: Request, call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        if request.url.path.startswith(f"{API_ROOT}/"):
            response.headers["Cache-Control"] = "private, no-store"
        if (
            request.url.path in push.PUSH_PATHS
            and request.headers.get("origin") == push.EXTENSION_ORIGIN
        ):
            response.headers["Access-Control-Allow-Origin"] = push.EXTENSION_ORIGIN
            response.headers["Access-Control-Allow-Credentials"] = "true"
            response.headers.add_vary_header("Origin")
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        relative = request.url.path.removeprefix(API_ROOT)
        if relative.startswith(("/auth/", "/accounts")) or relative == "/insights/devex":
            return JSONResponse({"detail": "请求字段无效，请检查输入格式"}, status_code=422)
        details = [
            {"loc": issue["loc"], "msg": issue["msg"], "type": issue["type"]}
            for issue in exc.errors()
        ]
        return JSONResponse({"detail": details}, status_code=422)

    web = [Depends(verify_web_origin)]
    signed_in = [Depends(get_current_account), *web]
    app.include_router(health.router, prefix=API_ROOT)
    app.include_router(auth.router, prefix=API_ROOT, dependencies=web)
    app.include_router(accounts.router, prefix=API_ROOT, dependencies=web)
    app.include_router(push.router, prefix=API_ROOT)
    app.include_router(merge_queue.router, prefix=API_ROOT, dependencies=[
        Depends(require_manager_role), *web,
    ])
    for router in (
        sync.router, workbench.router, requirements.router, versions.router, defects.router,
        uat_support.router, insights.router, deployments.router,
    ):
        app.include_router(router, prefix=API_ROOT, dependencies=signed_in)

    dist = settings.frontend_dist_dir
    if settings.serve_frontend_dist and (dist / "index.html").is_file():

        @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
        @app.api_route("/index.html", methods=["GET", "HEAD"], include_in_schema=False)
        def frontend_index() -> HTMLResponse:
            try:
                html = (dist / "index.html").read_bytes()
            except FileNotFoundError as exc:
                raise HTTPException(404, "Not Found") from exc
            return HTMLResponse(html, headers={"Cache-Control": "no-store"})

        favicon = dist / "favicon.svg"
        if favicon.is_file():
            @app.api_route("/favicon.ico", methods=["GET", "HEAD"], include_in_schema=False)
            @app.api_route("/favicon.svg", methods=["GET", "HEAD"], include_in_schema=False)
            def frontend_favicon() -> FileResponse:
                return FileResponse(favicon, media_type="image/svg+xml")

        if (dist / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=dist / "assets"), name="frontend-assets")

    return app


app = create_app()
