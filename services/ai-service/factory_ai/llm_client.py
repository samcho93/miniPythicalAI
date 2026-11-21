"""AI 제공자 결정 · Claude 클라이언트(플랫폼 공용: 정비 권고 · 예지보전 분석 · ERP/MES 도우미 · AI 생산계획).

우선순위: ① 화면에서 등록한 키 파일(keystore, 이 PC 하나) → Claude
          ② .env 의 LLM_PROVIDER=anthropic + ANTHROPIC_API_KEY → Claude
          ③ 그 밖 → 규칙 기반(외부 호출 없음)
LLM_PROVIDER=rules 를 명시하면 키 파일이 있어도 규칙 기반으로 고정합니다(오프라인 실습용).
"""

import os
from typing import Any

from factory_ai import keystore

DEFAULT_MODEL = "claude-opus-5-5"


def resolve() -> tuple[str, str | None, str | None]:
    """(provider, api_key, source). provider = anthropic | rules, source = file | env | None."""
    forced = os.environ.get("LLM_PROVIDER", "").strip().lower()
    if forced == "rules":
        return "rules", None, None
    stored = keystore.load_key()
    if stored is not None and stored.provider == "anthropic":
        return "anthropic", stored.api_key, "file"
    if forced == "anthropic":
        return "anthropic", os.environ.get("ANTHROPIC_API_KEY"), "env"
    return "rules", None, None


def model_name() -> str:
    return os.environ.get("LLM_MODEL") or DEFAULT_MODEL


def client(timeout_s: float = 120.0) -> Any | None:
    """Claude 클라이언트(키가 없거나 SDK 가 없으면 None)."""
    provider, key, _ = resolve()
    if provider != "anthropic":
        return None
    try:
        import anthropic
    except ImportError:
        return None
    return anthropic.Anthropic(api_key=key, timeout=timeout_s) if key else \
        anthropic.Anthropic(timeout=timeout_s)


def status() -> dict[str, Any]:
    provider, key, source = resolve()
    stored = keystore.load_key()
    return {
        "provider": provider, "model": model_name() if provider == "anthropic" else "rules-v1",
        "llm": provider == "anthropic", "source": source,
        "key_registered": stored is not None,
        "key_masked": keystore.mask(stored.api_key) if stored else None,
        "key_label": stored.label if stored else None,
        "key_updated_at": stored.updated_at if stored else None,
        "encryption": keystore.encryption_note(),
        "forced_rules": os.environ.get("LLM_PROVIDER", "").strip().lower() == "rules",
        "env_key": bool(os.environ.get("ANTHROPIC_API_KEY")) and source == "env",
    }
