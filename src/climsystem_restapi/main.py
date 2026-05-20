from fastapi import FastAPI

from climsystem_restapi.api.v1.router import api_router
from climsystem_restapi.core.config import settings


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.project_name,
        version=settings.project_version,
        debug=settings.debug,
        openapi_url=f"{settings.api_v1_prefix}/openapi.json",
        docs_url="/docs",
        redoc_url="/redoc",
    )
    app.include_router(api_router, prefix=settings.api_v1_prefix)

    @app.get("/", tags=["system"], summary="Service entry point")
    async def root() -> dict[str, str]:
        return {
            "service": settings.project_name,
            "version": settings.project_version,
            "environment": settings.environment,
        }

    return app


app = create_app()


def run() -> None:
    import uvicorn

    uvicorn.run(
        "climsystem_restapi.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.reload,
        factory=False,
    )
