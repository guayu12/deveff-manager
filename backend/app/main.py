from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine, inspect, text
from sqlalchemy.orm import sessionmaker
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api import (
    ai,
    defects,
    deployments,
    health,
    insights,
    merge_queue,
    requirements,
    sync,
    uat_support,
    versions,
    workbench,
)
from app.collector.sync_runner import recover_stale_running_syncs
from app.core.config import get_settings
from app.core.database import begin_immediate_if_sqlite
from app.core.database import engine as default_engine
from app.core.security import verify_local_mutation_origin
from app.services.mirror_merge_service import reconcile_mirror_with_workbench


def create_app(db_engine: Engine | None = None) -> FastAPI:
    settings = get_settings()
    active_engine = db_engine or default_engine

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # Enforce SQLite WAL & FK pragmas on startup (schema is managed by Alembic)
        with active_engine.connect() as conn:
            if active_engine.dialect.name == "sqlite":
                conn.execute(text("PRAGMA journal_mode=WAL;"))
                conn.execute(text("PRAGMA foreign_keys=ON;"))
                conn.execute(text("PRAGMA busy_timeout=5000;"))
            tables = set(inspect(conn).get_table_names())
        startup_session = sessionmaker(
            bind=active_engine, autoflush=False, autocommit=False, expire_on_commit=False
        )
        if "sync_runs" in tables:
            with startup_session() as db:
                recover_stale_running_syncs(db)
        if {"shenbing_mirror_items", "sync_merge_candidates", "requirements"} <= tables:
            # Persist refreshed decisions before serving the first queue request.
            with startup_session() as db, begin_immediate_if_sqlite(db):
                reconcile_mirror_with_workbench(db)
                db.commit()
        yield

    app = FastAPI(
        title="DevEff Manager API",
        version="0.2.0",
        description=(
            "Local-first Phase 1 MVP engineering effectiveness & scheduling workbench "
            "(FastAPI + SQLite WAL + Offline Playwright MCP + OpenCode ACP)."
        ),
        lifespan=lifespan,
    )

    # Prevent DNS rebinding against 127.0.0.1 local service
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost", "testserver"],
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    api_prefix = "/api/v1"
    csrf_deps = [Depends(verify_local_mutation_origin)]
    app.include_router(health.router, prefix=api_prefix)
    app.include_router(sync.router, prefix=api_prefix, dependencies=csrf_deps)
    app.include_router(workbench.router, prefix=api_prefix)
    app.include_router(requirements.router, prefix=api_prefix, dependencies=csrf_deps)
    app.include_router(versions.router, prefix=api_prefix, dependencies=csrf_deps)
    app.include_router(merge_queue.router, prefix=api_prefix, dependencies=csrf_deps)
    app.include_router(defects.router, prefix=api_prefix, dependencies=csrf_deps)
    app.include_router(uat_support.router, prefix=api_prefix, dependencies=csrf_deps)
    app.include_router(ai.router, prefix=api_prefix, dependencies=csrf_deps)
    app.include_router(insights.router, prefix=api_prefix)
    app.include_router(deployments.router, prefix=api_prefix, dependencies=csrf_deps)

    # Optional single-process mode: serve prebuilt frontend/dist when enabled and present
    dist = settings.frontend_dist_dir
    if settings.serve_frontend_dist and dist.exists():
        index = dist / "index.html"

        @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
        @app.api_route("/index.html", methods=["GET", "HEAD"], include_in_schema=False)
        def frontend_index() -> HTMLResponse:
            # Windows ZIP overlays can preserve index.html's timestamp and size across builds.
            # Serve the current asset references without StaticFiles' metadata-based 304.
            try:
                html = index.read_bytes()
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail="Not Found") from exc
            return HTMLResponse(html, headers={"Cache-Control": "no-store"})

        favicon = dist / "favicon.svg"
        if favicon.is_file():
            @app.get("/favicon.ico", include_in_schema=False)
            def legacy_favicon() -> FileResponse:
                return FileResponse(favicon, media_type="image/svg+xml")

        app.mount(
            "/",
            StaticFiles(directory=str(dist), html=True),
            name="frontend-static",
        )

    return app


app = create_app()
