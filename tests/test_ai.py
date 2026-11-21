"""AI 키 · ERP/MES 도우미 · AI 생산계획 · AI 로 분석하기 — 외부 호출 없이(규칙 기반 · 가짜 클라이언트)."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from factory_ai import keystore, llm_client
from factory_app.ai import parse_plan_request
from tests.test_line_e2e import Plant, start_line

FAKE_KEY = "sk-ant-api03-" + "x" * 40 + "AbCd"


def test_parse_plan_request() -> None:
    r = parse_plan_request("오늘 레드 20, 블루색 10박스 설비 3대 6시간")
    assert r["lines"] == {"RED": 20, "BLU": 10} and r["cell_count"] == 3
    assert r["shift_hours"] == 6.0 and not r["from_orders"]
    assert parse_plan_request("미출고 수주 전부 처리")["from_orders"]
    assert parse_plan_request("white 5 green 7")["lines"] == {"WHT": 5, "GRN": 7}


def test_key_file_formats_and_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    for text in (FAKE_KEY, f"# key\nANTHROPIC_API_KEY={FAKE_KEY}\n",
                 json.dumps({"api_key": FAKE_KEY})):
        assert keystore.parse_key_file(text) == ("anthropic", FAKE_KEY)
    with pytest.raises(ValueError):
        keystore.parse_key_file("hello world")
    keystore.save_key("anthropic", FAKE_KEY, "my.key")
    raw = (tmp_path / "secrets" / keystore.FILE_NAME).read_bytes()
    assert FAKE_KEY.encode() not in raw  # 원문 저장 안 함(Windows: DPAPI)
    loaded = keystore.load_key()
    assert loaded is not None and loaded.api_key == FAKE_KEY
    assert llm_client.resolve() == ("anthropic", FAKE_KEY, "file")
    keystore.delete_key()
    assert llm_client.resolve()[0] == "rules"


def test_key_api_never_returns_raw_key(plant: Plant) -> None:
    c = plant.client
    assert c.get("/api/ai/status").json()["provider"] == "rules"
    bad = c.post("/api/ai/key", json={"content": "no key in here", "label": "x"})
    assert bad.status_code == 422
    r = c.post("/api/ai/key", json={"content": f"ANTHROPIC_API_KEY={FAKE_KEY}", "label": "k.env"})
    assert r.status_code == 201, r.text
    st = r.json()
    assert st["provider"] == "anthropic" and st["source"] == "file" and st["key_registered"]
    assert FAKE_KEY not in r.text and st["key_masked"].endswith("AbCd")
    audit = c.get("/api/ai/status").text
    assert FAKE_KEY not in audit
    assert c.delete("/api/ai/key").json()["provider"] == "rules"


def test_rules_assistant_and_ai_plan(plant: Plant) -> None:
    c = plant.client
    r = c.post("/api/ai/chat", json={"channel": "ERP", "message": "재고랑 미출고 수주 알려줘"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["provider"] == "rules" and "재고 품목" in body["reply"] and "미출고 수주" in body["reply"]
    assert {"get_inventory", "list_sales_orders"} <= set(body["tools"])
    mes = c.post("/api/ai/chat", json={"channel": "MES", "message": "설비 상태",
                                       "conversation_id": body["conversation_id"]}).json()
    assert mes["conversation_id"] != body["conversation_id"]  # 채널이 다르면 새 대화
    assert "설비" in mes["reply"]

    plan = c.post("/api/ai/chat", json={"channel": "PLAN",
                                        "message": "오늘 레드 30, 블루 20, 그린 10 만들어줘"}).json()
    sc = plan["schedule"]
    assert sc and sc["status"] == "DRAFT" and sc["source"] == "AI"
    assert {ln["color"]: ln["qty"] for ln in sc["lines"]} == {"RED": 30, "BLU": 20, "GRN": 10}
    assert sc["allocation"]["cells_used"] >= 3  # 설비 1대 = 한 번에 한 색
    assert "설비 #1" in plan["reply"] and "계획 확정" in plan["reply"]
    # 두 번째 턴: 같은 대화에 이어서, 설비 수 고정
    again = c.post("/api/ai/chat", json={"channel": "PLAN", "message": "레드 8 설비 1대",
                                         "conversation_id": plan["conversation_id"]}).json()
    assert again["conversation_id"] == plan["conversation_id"]
    assert again["schedule"]["allocation"]["cells_used"] == 1
    conv = c.get(f"/api/ai/conversations/{plan['conversation_id']}").json()
    assert [m["role"] for m in conv["messages"]] == ["user", "assistant"] * 2
    assert conv["messages"][1]["schedule_id"] == sc["id"]
    # 확정 · 생산 시작은 사람이: AI 는 초안만 만들었음
    assert c.get(f"/api/erp/schedules/{sc['id']}").json()["status"] == "DRAFT"


class _FakeMessages:
    """도구 호출 1회 → 최종 답. 실제 API 형태(content 블록 · stop_reason · usage)를 흉내 냅니다."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def create(self, **kw: Any) -> Any:
        self.calls.append(kw)
        usage = SimpleNamespace(input_tokens=100, output_tokens=20)
        if len(self.calls) == 1:
            block = SimpleNamespace(type="tool_use", id="tu_1", name="create_schedule_draft",
                                    input={"name": "AI 테스트", "lines": [
                                        {"color": "YEL", "qty": 12}, {"color": "WHT", "qty": 6}]})
            return SimpleNamespace(content=[block], stop_reason="tool_use", usage=usage)
        last = kw["messages"][-1]["content"][0]
        assert last["type"] == "tool_result" and "is_error" not in last, last
        text = SimpleNamespace(type="text", text="초안을 만들었습니다. 검토 후 계획 확정을 눌러 주세요.")
        return SimpleNamespace(content=[text], stop_reason="end_turn", usage=usage)


def test_claude_tool_loop_with_fake_client(plant: Plant, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = SimpleNamespace(messages=_FakeMessages())
    monkeypatch.setattr(llm_client, "resolve", lambda: ("anthropic", FAKE_KEY, "file"))
    monkeypatch.setattr(llm_client, "client", lambda timeout_s=120.0: fake)
    r = plant.client.post("/api/ai/chat", json={"channel": "PLAN", "message": "노랑 12 흰색 6"})
    body = r.json()
    assert body["provider"] == "anthropic" and body["tools"] == ["create_schedule_draft"]
    assert body["schedule"]["status"] == "DRAFT" and body["input_tokens"] == 200
    first = fake.messages.calls[0]
    names = {t["name"] for t in first["tools"]}
    assert "create_schedule_draft" in names and "list_work_orders" in names
    assert first["model"] == "claude-opus-5-5" and first["thinking"] == {"type": "adaptive"}
    # ERP 도우미에는 쓰기 도구가 없음
    plant.client.post("/api/ai/chat", json={"channel": "ERP", "message": "hi"})
    erp_tools = {t["name"] for t in fake.messages.calls[2]["tools"]}
    assert not erp_tools & {"create_schedule_draft", "reallocate_schedule"}


def test_pdm_analysis_rules_without_labels(plant: Plant) -> None:
    p = plant
    start_line(p)
    p.runtime.advance(150)
    f = p.client.post("/sim/faults", json={"fault_type": "bearing", "severity": 0.9})
    assert f.status_code == 201
    p.runtime.advance(60)
    r = p.client.post("/api/pdm/analysis", json={"hours": 1, "cell": 1, "note": "수업 1"})
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["provider"] == "rules" and a["status"] == "OK" and a["note"] == "수업 1"
    res = a["result"]
    codes = [x["equipment_code"] for x in res["findings"]]
    assert codes and codes[0] == "CONV-01", res
    assert res["overall"] in ("WATCH", "WARNING", "CRITICAL")
    full = p.client.get(f"/api/pdm/analysis/{a['id']}").json()
    ctx = json.dumps(full["context"])
    assert "bearing" not in ctx and "fault_event_id" not in ctx  # 정답 라벨 누설 없음
    assert {e["equipment_code"] for e in full["context"]["equipment"]} == {"CONV-01", "DELTA-01"}
    p.client.patch(f"/api/pdm/analysis/{a['id']}", json={"note": "베어링 점검 완료"})
    assert p.client.get("/api/pdm/analysis").json()[0]["note"] == "베어링 점검 완료"
