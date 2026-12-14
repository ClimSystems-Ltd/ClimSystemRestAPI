from fastapi import APIRouter

from climsystem_restapi.api.v1.endpoints.apidata import router as apidata_router
from climsystem_restapi.api.v1.endpoints.health import router as health_router
from climsystem_restapi.api.v1.endpoints.reports import router as reports_router

api_router = APIRouter()
api_router.include_router(health_router, prefix="/health", tags=["health"])
api_router.include_router(apidata_router, prefix="/files", tags=["apidata"])
api_router.include_router(reports_router, prefix="/reports", tags=["reports"])
