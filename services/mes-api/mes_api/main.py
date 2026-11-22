import httpx
from fastapi import FastAPI

from factory_common.api import health_router
from factory_common.settings import get_settings
from mes_api.routers import (
    dispatch,
    equipment,
    master_data,
    oee,
    results,
    work_orders,
)
from mes_api.routers import (
    production_orders as mes_production_orders,
)

PREFIX = "/api/mes"


def create_app() -> FastAPI:
    app = FastAPI(
        title="MES API",
        version="0.1.0",
        docs_url=f"{PREFIX}/docs",
        openapi_url=f"{PREFIX}/openapi.json",
    )
    # 상대 서비스(ERP) 클라이언트. 테스트에서는 app.state.peer 를 교체합니다.
    app.state.peer = httpx.Client(base_url=get_settings().erp_api_url, timeout=5.0)

    app.include_router(health_router("mes-api"))
    for module in (work_orders, dispatch, results, equipment, oee, master_data,
                   mes_production_orders):
        app.include_router(module.router, prefix=PREFIX)
    return app


app = create_app()
