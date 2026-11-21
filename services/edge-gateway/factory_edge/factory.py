"""HW_MODE 에 따라 어댑터를 조립합니다. 비즈니스 로직은 어댑터 종류를 알 필요가 없습니다."""

import time
from datetime import datetime
from typing import Any

from factory_common.bus import EventBus
from factory_common.lineconfig import LineConfig, PlcMap
from factory_common.settings import Settings
from factory_edge.adapters.base import PlcAdapter
from factory_edge.adapters.sim import (
    SimCameraA,
    SimCameraB,
    SimDeltaAdapter,
    SimPlcAdapter,
    SimSensorAdapter,
    SimUrAdapter,
)
from factory_edge.gateway import Adapters, Gateway


def build_gateway(
    cfg: LineConfig, plc_map: PlcMap, bus: EventBus, settings: Settings,
    origin: datetime | None = None,
) -> tuple[Gateway, Any]:
    """(게이트웨이, 정리 대상 목록)을 돌려줍니다."""
    cleanup: list[Any] = []
    if settings.hw_mode == "sim":
        from factory_sim.world import FactorySim

        sim = FactorySim(cfg, plc_map, seed=settings.sim_seed)
        plc: PlcAdapter = SimPlcAdapter(sim, plc_map)
        if settings.plc_transport == "mc":  # 실제 PLC 어댑터 경로를 시뮬 PLC 로 시험
            from factory_edge.adapters.mc import McPlcAdapter
            from factory_sim.mcserver import McSimServer

            server = McSimServer(sim.plc).start()
            plc = McPlcAdapter(plc_map, server.host, server.port)
            cleanup += [plc, server]
        adapters = Adapters(
            plc=plc, delta=SimDeltaAdapter(sim), ur=SimUrAdapter(sim),
            sensors=SimSensorAdapter(sim), camera_a=SimCameraA(sim), camera_b=SimCameraB(sim),
            sim=sim,
        )
        return Gateway(cfg, plc_map, bus, adapters, "sim", origin=origin), cleanup

    # --- real (실장비 미검증) -----------------------------------------------------
    from factory_edge.adapters.mc import McPlcAdapter
    from factory_edge.adapters.real import (
        NoPdmCamera,
        OpenCvCamera,
        PlcSummarySensors,
        RealUrAdapter,
        StubDeltaAdapter,
    )

    if not settings.plc_host or not settings.ur_host:
        raise RuntimeError("HW_MODE=real 에는 .env 의 PLC_HOST, UR_HOST 가 필요합니다.")
    mc = McPlcAdapter(plc_map, settings.plc_host, settings.plc_port)
    cleanup.append(mc)
    start = time.monotonic()
    adapters = Adapters(
        plc=mc, delta=StubDeltaAdapter(),
        ur=RealUrAdapter(settings.ur_host, str(cfg["ur"]["program_name"])),
        sensors=PlcSummarySensors(mc.read_all, plc_map, int(cfg.get("cell", 1))),
        camera_a=OpenCvCamera(settings.camera_a_index, lambda: mc.read_all()["ENCODER"]),
        camera_b=NoPdmCamera(),
    )
    gw = Gateway(cfg, plc_map, bus, adapters, "real",
                 clock=lambda: time.monotonic() - start, origin=origin)
    return gw, cleanup
