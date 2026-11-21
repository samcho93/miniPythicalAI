"""조작반(비상정지 · 리셋) · UR 2지 그리퍼 상태 — 시뮬레이션 검증."""

from tests.test_line_e2e import Plant, start_line


def _state(p: Plant, cell: int = 1) -> dict:  # type: ignore[type-arg]
    return p.client.get("/api/line/state", params={"cell": cell}).json()


def test_ur_gripper_closes_before_lift_and_opens_on_release(plant: Plant) -> None:
    p = plant
    start_line(p)
    seen: list[tuple[str, bool]] = []
    for _ in range(1400):  # 최대 140초: 박스 만재 → UR 적재 한 사이클
        p.runtime.advance(0.1)
        ur = _state(p)["ur"]
        cur = (ur["gripper"], ur["holding_box"])
        if not seen or seen[-1] != cur:
            seen.append(cur)
        if ("OPEN", False) in seen[1:] and any(g == "CLOSED" for g, _ in seen):
            break
    states = [g for g, _ in seen]
    i = states.index("CLOSING")
    assert states[i:i + 4] == ["CLOSING", "CLOSED", "OPENING", "OPEN"], seen
    # 박스는 손가락이 닫힌 뒤에만 들고, 여는 중까지 들고 있다가 열리면 놓음
    assert ("CLOSING", False) in seen and ("CLOSED", True) in seen and ("OPENING", True) in seen


def test_estop_then_release_needs_reset(plant: Plant) -> None:
    p = plant
    start_line(p)
    p.runtime.advance(3)
    r = p.client.post("/sim/io", json={"signal": "estop", "value": False, "cell": 1})
    assert r.status_code == 200, r.text
    p.runtime.advance(0.5)
    s = _state(p)
    assert s["line"]["state"] == "ERROR" and not s["line"]["interlocks"]["estop_ok"]
    assert _state(p, 2)["line"]["state"] == "RUNNING"  # 다른 설비는 영향 없음
    # 눌린 채로는 리셋 불가 → 당겨서 해제 후 리셋 → READY → 기동
    p.client.post("/sim/io", json={"signal": "estop", "value": True, "cell": 1})
    p.runtime.advance(0.5)
    assert _state(p)["line"]["state"] == "ERROR"  # 해제만으로는 복귀하지 않음
    r = p.client.post("/api/line/commands", json={"command": "reset", "confirm": True, "cell": 1})
    assert r.status_code == 202, r.text
    p.runtime.advance(0.5)
    assert _state(p)["line"]["state"] == "READY"
    audit = p.client.post("/api/line/commands",
                          json={"command": "start", "confirm": True, "cell": 1}).json()
    assert audit["audit_id"] > 0
    p.runtime.advance(0.5)
    assert _state(p)["line"]["state"] == "RUNNING"
