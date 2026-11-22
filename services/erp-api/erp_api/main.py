import httpx
from fastapi import FastAPI

from erp_api.routers import (
    data_exchange,
    inventory,
    master,
    materials,
    orders,
    plans,
    production_orders,
    schedules,
    shipments,
)
from factory_common.api import health_router
from factory_common.settings import get_settings

PREFIX = "/api/erp"


def create_app() -> FastAPI:
    app = FastAPI(
        title="ERP API",
        version="0.1.0",
        docs_url=f"{PREFIX}/docs",
        openapi_url=f"{PREFIX}/openapi.json",
    )
    # 상대 서비스(MES) 클라이언트. 테스트에서는 app.state.peer 를 교체합니다.
    app.state.peer = httpx.Client(base_url=get_settings().mes_api_url, timeout=5.0)

    app.include_router(health_router("erp-api"))
    for module in (master, orders, inventory, plans, schedules, production_orders,
                   materials, shipments, data_exchange):
        app.include_router(module.router, prefix=PREFIX)
    return app


app = create_app()
