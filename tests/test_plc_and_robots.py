"""4단계: PLC 맵·MC 프로토콜 어댑터·시퀀스, UR 기구학 — 시뮬레이션 검증(실장비 미검증)."""

import csv
import math
from collections.abc import Iterator

import numpy as np
import pytest

from factory_common.bus import InProcessBus
from factory_common.lineconfig import load_line_config, load_plc_map
from factory_common.settings import Settings
from factory_edge.adapters.mc import McPlcAdapter, pack_bits, unpack_bits
from factory_edge.adapters.sim import read_all_tags
from factory_edge.factory import build_gateway
from factory_sim.kinematics import TOOL_DOWN, UrKinematics
from factory_sim.mcserver import McSimServer
from factory_sim.plc import ERROR, READY, RUNNING, SimPlc
from factory_sim.world import FactorySim
from tests.conftest import ROOT


def test_plc_map_has_no_duplicate_addresses() -> None:
    pm = load_plc_map()
    used: dict[tuple[str, int], str] = {}
    for tag in pm.tags.values():
        width = tag.length if tag.type == "block" else (2 if tag.type == "dword" else 1)
        for i in range(width):
            key = (tag.kind, tag.address + i)
            assert key not in used, f"{tag.name} 와 {used[key]} 주소 중복: {tag.device}"
            used[key] = tag.name


def test_label_csv_matches_map() -> None:
    """plc/ 의 CSV 는 plc_map.yaml 에서 생성된 것과 같아야 합니다(단일 진실 원천)."""
    pm = load_plc_map()
    with (ROOT / "plc" / "io_list.csv").open(encoding="utf-8-sig") as f:
        rows = {r["label"]: r for r in csv.DictReader(f)}
    assert set(rows) == set(pm.tags)
    for name, tag in pm.tags.items():
        assert rows[name]["device"] == tag.device


def test_bit_packing_roundtrip() -> None:
    bits = [1, 0, 1, 1, 0]
    assert unpack_bits(pack_bits(bits), len(bits)) == bits


@pytest.fixture()
def mc_pair() -> Iterator[tuple[SimPlc, McPlcAdapter, McSimServer]]:
    cfg, pm = load_line_config(), load_plc_map()
    plc = SimPlc(pm, cfg)
    server = McSimServer(plc).start()
    adapter = McPlcAdapter(pm, server.host, server.port)
    yield plc, adapter, server
    adapter.close()
    server.stop()


def test_mc_protocol_read_write(mc_pair: tuple[SimPlc, McPlcAdapter, McSimServer]) -> None:
    plc, mc, _ = mc_pair
    pm = load_plc_map()
    plc.set("ESTOP_OK", True)
    plc.set("LAMP_RED", True)
    plc.set("CNT_GOOD", 1234)
    plc.set("S_VACUUM", -695)
    plc.set_dword("ENCODER", 123_456_789)
    tags = mc.read_all()
    assert tags == read_all_tags(pm, plc)
    assert tags["ENCODER"] == 123_456_789 and tags["S_VACUUM"] == -695
    mc.write("CMD_START", True)
    mc.write("PDM_LEVEL", 2)
    mc.write_block("PICK_QUEUE", [1, -2, 3])
    assert plc.on("CMD_START") and plc.get("PDM_LEVEL") == 2
    assert plc.read_device("D", pm["PICK_QUEUE"].address, 3) == [1, -2, 3]


def test_gateway_runs_line_over_mc_protocol() -> None:
    """게이트웨이의 실제 PLC 어댑터(MC 3E) 경로로 라인을 돌려도 박스 적재까지 진행된다."""
    settings = Settings(plc_transport="mc")
    gw, cleanup = build_gateway(load_line_config(), load_plc_map(), InProcessBus(), settings)
    try:
        dt = 0.05
        gw.tick(dt)
        gw.command("start")
        for _ in range(int(45 / dt)):
            gw.tick(dt)
        snap = gw.snapshot()
        assert snap.line.state == "RUNNING"
        assert snap.line.counters.good >= 8 and snap.line.counters.crate_count >= 1
    finally:
        for c in cleanup:
            c.close() if hasattr(c, "close") else c.stop()


def run(sim: FactorySim, seconds: float, dt: float = 0.05) -> None:
    for _ in range(int(seconds / dt)):
        sim.step(dt)


def test_sequence_states_and_interlocks() -> None:
    sim = FactorySim(load_line_config(), load_plc_map(), seed=3)
    run(sim, 0.2)
    assert sim.plc.get("LINE_STATE") == READY
    sim.plc.set("CMD_START", True)
    run(sim, 0.2)
    assert sim.plc.get("LINE_STATE") == RUNNING and sim.plc.on("LAMP_GREEN")
    sim.io["door"] = False
    run(sim, 0.2)
    assert sim.plc.get("LINE_STATE") == ERROR and sim.plc.get("ERROR_CODE") == 2
    assert not sim.plc.on("CONV_RUN") and not sim.plc.on("BOX_CONV_RUN")
    sim.plc.set("CMD_RESET", True)
    run(sim, 0.2)
    assert sim.plc.get("LINE_STATE") == ERROR  # 도어가 열린 동안 리셋 불가
    sim.io["door"] = True
    sim.plc.set("CMD_RESET", True)
    run(sim, 0.2)
    assert sim.plc.get("LINE_STATE") == READY


def test_pdm_level_is_advisory_only() -> None:
    sim = FactorySim(load_line_config(), load_plc_map(), seed=3)
    run(sim, 0.2)
    sim.plc.set("CMD_START", True)
    sim.plc.set("PDM_LEVEL", 2)
    run(sim, 5)
    assert sim.plc.get("LINE_STATE") == RUNNING  # 위험 단계여도 정지는 PLC 로직 판단
    assert sim.plc.on("BUZZER") and sim.plc.on("LAMP_YELLOW")


def test_ur_kinematics_roundtrip() -> None:
    cfg = load_line_config()
    kin = UrKinematics(cfg["ur"])
    box, crate = cfg["box"], cfg["crate"]
    targets = [
        [*box["ur_pick_pos"], box["stand_z"] + box["size"][2]],
        [*crate["pos"], crate["floor_z"] + box["size"][2]],
        [*crate["pos"], crate["floor_z"] + cfg.crate_capacity * box["size"][2]],
    ]
    for target in targets:
        q = kin.ik(np.array(target))
        t = kin.fk(q)
        assert np.allclose(t[:3, 3], target, atol=1e-4)
        assert np.allclose(t[:3, 2], TOOL_DOWN[:, 2], atol=1e-3)  # 툴 축이 아래를 향함
        assert all(-math.pi <= v <= math.pi for v in q)


def test_no_jog_api_exists() -> None:
    """웹 API 에 로봇 조깅·좌표 이동 엔드포인트가 없어야 합니다(불변 원칙 3)."""
    from factory_app.main import create_app

    paths = list(create_app(start_runtime=False).openapi()["paths"])
    assert "/api/line/commands" in paths
    forbidden = ("jog", "move", "movej", "movel", "speed", "teach", "servo")
    assert not [p for p in paths if any(w in p.lower() for w in forbidden)]


def test_ur_dashboard_whitelist() -> None:
    from factory_edge.adapters.real import UrDashboardClient

    client = UrDashboardClient("127.0.0.1", port=9)
    with pytest.raises(PermissionError):
        client.send("movej([0,0,0,0,0,0])")


def test_real_mode_commands_need_safety_ack(database: str) -> None:
    from fastapi.testclient import TestClient

    from factory_app.main import create_app

    class FakeGateway:
        def command(self, name: str) -> None:
            raise AssertionError("호출되면 안 됨")

    class FakeRuntime:
        settings = Settings(hw_mode="real", safety_checklist_ack="")
        gateway = FakeGateway()

    app = create_app(start_runtime=False)
    app.state.runtime = FakeRuntime()
    with TestClient(app) as client:
        r = client.post("/api/line/commands", json={"command": "start", "confirm": True},
                        headers={"X-Actor": "t"})
    assert r.status_code == 403


def test_real_mode_rejects_sim_routes(database: str) -> None:
    from fastapi.testclient import TestClient

    from factory_app.main import create_app

    class FakeRuntime:
        settings = Settings(hw_mode="real")
        sim = None

    app = create_app(start_runtime=False)
    app.state.runtime = FakeRuntime()
    with TestClient(app) as client:
        assert client.post("/sim/faults", json={"fault_type": "bearing"}).status_code == 404


def test_infeed_conveyor_never_stops_during_box_exchange() -> None:
    """운전 중 공급 컨베이어는 박스 교체 중에도 멈추지 않고, 만재 박스와 빈 박스가 함께 이동한다."""
    gw, cleanup = build_gateway(load_line_config(), load_plc_map(), InProcessBus(), Settings())
    try:
        dt = 0.05
        gw.tick(dt)
        gw.command("start")
        gw.tick(dt)
        exchanges, stopped = 0, 0
        prev_step = gw.tags["BOX_STEP"]
        for _ in range(int(150 / dt)):
            gw.tick(dt)
            t = gw.tags
            if t["LINE_STATE"] == RUNNING and not t["CONV_RUN"]:
                stopped += 1
            if prev_step == 2 and t["BOX_STEP"] == 1:
                exchanges += 1
            prev_step = t["BOX_STEP"]
        snap = gw.snapshot()
        assert snap.line.state == "RUNNING"
        assert stopped == 0
        assert exchanges >= 15  # 150초 ≈ 공작물 85개 ≈ 박스 21개
        c = snap.line.counters
        assert c.crates_shipped >= 3
        assert c.defect <= 0.05 * c.infeed, c  # 교체 중에도 델타가 파지·대기해 미픽이 적음
    finally:
        for c in cleanup:
            c.close() if hasattr(c, "close") else c.stop()
