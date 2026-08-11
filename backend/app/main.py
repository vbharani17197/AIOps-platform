"""Application entrypoint: FastAPI app factory."""
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import ai_analysis, alerts, analytics, anomalies, auth, evaluation, feedback, health, incidents, ingest, knowledge, llm_status, remediation, simulate, telemetry
from app.core.config import get_settings
from app.core.logging import configure_logging

settings = get_settings()
configure_logging(settings.LOG_LEVEL)
logger = logging.getLogger(__name__)


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.APP_NAME,
        version="0.1.0",
        openapi_url=f"{settings.API_V1_PREFIX}/openapi.json",
        docs_url="/docs",
    )

    # Development CORS. Tighten allowed origins for real deployments.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://localhost:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    max_body = 2 * 1024 * 1024  # 2 MB request-size guardrail

    @app.middleware("http")
    async def limit_body_size(request: Request, call_next):
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > max_body:
            return JSONResponse(status_code=413, content={"detail": "request body too large"})
        return await call_next(request)

    app.include_router(health.router, prefix=settings.API_V1_PREFIX)
    app.include_router(auth.router, prefix=settings.API_V1_PREFIX)
    app.include_router(ingest.router, prefix=settings.API_V1_PREFIX)
    app.include_router(telemetry.router, prefix=settings.API_V1_PREFIX)
    app.include_router(simulate.router, prefix=settings.API_V1_PREFIX)
    app.include_router(anomalies.router, prefix=settings.API_V1_PREFIX)
    app.include_router(alerts.router, prefix=settings.API_V1_PREFIX)
    app.include_router(incidents.router, prefix=settings.API_V1_PREFIX)
    app.include_router(knowledge.router, prefix=settings.API_V1_PREFIX)
    app.include_router(llm_status.router, prefix=settings.API_V1_PREFIX)
    app.include_router(ai_analysis.router, prefix=settings.API_V1_PREFIX)
    app.include_router(remediation.router, prefix=settings.API_V1_PREFIX)
    app.include_router(analytics.router, prefix=settings.API_V1_PREFIX)
    app.include_router(feedback.router, prefix=settings.API_V1_PREFIX)
    app.include_router(evaluation.router, prefix=settings.API_V1_PREFIX)

    logger.info("application initialised env=%s", settings.APP_ENV)
    return app


app = create_app()
