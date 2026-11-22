"""통합 백엔드 진입점: uvicorn factory_app.main:app --port 8000

ERP·MES·라인·시뮬레이터·예지보전·대시보드 API 를 한 프로세스에서 제공하고
게이트웨이 런타임(sim 또는 real)을 백그라운드 스레드로 실행합니다.
ERP↔MES 서비스 간 호출은 자기 자신(PEER_URL)으로 HTTP 를 보내 서비스 경계를 유지합니다.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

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
from factory_app.ai import router as ai_router
from factory_app.dashboard import router as dashboard_router
from factory_app.integration import router as integration_router
from factory_app.runtime import Runtime
from factory_common.api import health_router
from factory_common.objstore import create_object_store
from factory_common.settings import get_settings
from line_api.routes import router as line_router
from line_api.routes import sim_router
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
from pdm_api.explorer import router as pdm_db_router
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
    for module in (master, orders, inventory, plans, schedules, production_orders,
                   materials, shipments, data_exchange):
        app.include_router(module.router, prefix="/api/erp")
    for module in (work_orders, dispatch, results, equipment, oee, master_data,
                   mes_production_orders):
        app.include_router(module.router, prefix="/api/mes")
    app.include_router(integration_router)
    app.include_router(line_router)
    app.include_router(sim_router)
    app.include_router(pdm_router)
    app.include_router(pdm_db_router)
    app.include_router(dashboard_router)
    app.include_router(ai_router)
    if settings.web_dist:
        mount_web(app, Path(settings.web_dist))
    return app


API_PREFIXES = ("api/", "sim/", "health", "docs", "redoc", "openapi.json")


def mount_web(app: FastAPI, dist: Path) -> None:
    """빌드된 웹(web/dist)을 같은 포트에서 제공합니다. 화면 경로(/all 등)는 index.html 로(SPA)."""
    root = dist.resolve()
    index = root / "index.html"
    if not index.is_file():
        return

    @app.get("/{full_path:path}", include_in_schema=False)
    def web(full_path: str) -> FileResponse:
        if full_path.startswith(API_PREFIXES):
            raise HTTPException(404, "찾을 수 없습니다.")
        target = (root / full_path).resolve()
        if full_path and target.is_file() and target.is_relative_to(root):
            return FileResponse(target)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


app = create_app()
