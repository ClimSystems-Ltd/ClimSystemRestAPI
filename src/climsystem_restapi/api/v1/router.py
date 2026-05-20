from fastapi import APIRouter

from climsystem_restapi.api.v1.endpoints.files import router as files_router
from climsystem_restapi.api.v1.endpoints.health import router as health_router

api_router = APIRouter()
api_router.include_router(health_router, prefix="/health", tags=["health"])
api_router.include_router(files_router, prefix="/files", tags=["files"])
