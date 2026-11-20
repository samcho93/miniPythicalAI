"""통합 백엔드 진입점: uvicorn factory_app.main:app --port 8000

ERP·MES·라인·시뮬레이터·예지보전·대시보드 API 를 한 프로세스에서 제공하고
게이트웨이 런타임(sim 또는 real)을 백그라운드 스레드로 실행합니다.
ERP↔MES 서비스 간 호출은 자기 자신(PEER_URL)으로 HTTP 를 보내 서비스 경계를 유지합니다.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI

from erp_api.routers import inventory, master, orders, plans, shipments
from factory_app.dashboard import router as dashboard_router
from factory_app.runtime import Runtime
from factory_common.api import health_router
from factory_common.objstore import create_object_store
from factory_common.settings import get_settings
from line_api.routes import router as line_router
from line_api.routes import sim_router
from mes_api.routers import equipment, oee, results, work_orders
from pdm_api.routes import router as pdm_router


def create_app(start_runtime: bool = True, peer: Any = None) -> FastAPI:
    """start_runtime=False 면 런타임을 만들지 않습니다(테스트에서 직접 주입)."""
    settings = get_settings()
    peer_url = settings.peer_url or f"http://127.0.0.1:{settings.port}"

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if start_runtime:
            rt = Runtime(app.state.peer, store=app.state.object_store)
            app.state.runtime = rt
            rt.start()
        yield
        rt_ = getattr(app.state, "runtime", None)
        if rt_ is not None and start_runtime:
            rt_.stop()

    app = FastAPI(title="스마트 미니팩토리 API", version="0.2.0", lifespan=lifespan)
    app.state.peer = peer or httpx.Client(base_url=peer_url, timeout=10.0)
    app.state.object_store = create_object_store()
    app.state.runtime = None
    app.include_router(health_router("factory-app"))
    for module in (master, orders, inventory, plans, shipments):
        app.include_router(module.router, prefix="/api/erp")
    for module in (work_orders, results, equipment, oee):
        app.include_router(module.router, prefix="/api/mes")
    app.include_router(line_router)
    app.include_router(sim_router)
    app.include_router(pdm_router)
    app.include_router(dashboard_router)
    return app


app = create_app()
