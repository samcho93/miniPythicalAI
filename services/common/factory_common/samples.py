"""예시 파일(docs/samples): ERP 기준정보 · 수요, MES 기준정보. 화면의 '예시 불러오기'와 시드에서 씁니다."""

import json
import os
from pathlib import Path
from typing import Any

SAMPLES: dict[str, dict[str, str]] = {
    "erp_master": {"domain": "ERP", "file": "erp_master.example.json",
                   "title": "ERP 기준정보(품목 · BOM · 거래처 · 기초 재고)"},
    "erp_demand": {"domain": "ERP", "file": "erp_demand.example.json",
                   "title": "이번 주 고객 수주(수요)"},
    "mes_master": {"domain": "MES", "file": "mes_master.example.json",
                   "title": "MES 기준정보(작업장 · 라우팅 · 근무 달력 · 검사 계획)"},
}


def samples_dir() -> Path:
    env = os.environ.get("SAMPLES_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[3] / "docs" / "samples"


def list_samples(domain: str) -> list[dict[str, str]]:
    return [{"key": k, "title": v["title"], "file": v["file"]}
            for k, v in SAMPLES.items() if v["domain"] == domain]


def load_sample(key: str) -> dict[str, Any]:
    meta = SAMPLES.get(key)
    if meta is None:
        raise KeyError(key)
    data: dict[str, Any] = json.loads((samples_dir() / meta["file"]).read_text(encoding="utf-8"))
    return data
