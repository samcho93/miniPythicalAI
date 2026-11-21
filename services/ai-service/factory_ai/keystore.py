"""AI API 키 보관(이 PC 에 하나). 사용자가 올린 키 파일에서 키를 꺼내 암호화해 저장합니다.

- 위치: SECRETS_DIR(기본: DATABASE 와 같은 data 폴더 → 없으면 ./data) / ai_key.bin
- Windows: DPAPI(CryptProtectData, 현재 Windows 사용자 범위)로 암호화 — 다른 계정 · 다른 PC 에서는 풀 수 없음
- 그 밖의 OS: 암호화 없이 저장하되 파일 권한을 소유자 전용(600)으로(화면 · 로그 · API 응답에는 절대 원문 없음)
키는 커밋 · 로그 · 화면 어디에도 원문으로 내보내지 않습니다(불변 원칙 5). 
화면에는 앞뒤 일부만 가려서 보여 줍니다.
"""

import base64
import ctypes
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

FILE_NAME = "ai_key.bin"
MAGIC_DPAPI = b"MFK1D"  # DPAPI 로 암호화
MAGIC_PLAIN = b"MFK1P"  # 암호화 없음(비 Windows)
ANTHROPIC_RE = re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}")


@dataclass
class StoredKey:
    provider: str
    api_key: str
    label: str
    updated_at: str


def secrets_dir() -> Path:
    env = os.environ.get("SECRETS_DIR")
    if env:
        return Path(env)
    obj = os.environ.get("OBJECT_DIR")  # run.bat: data\objects → data
    if obj:
        return Path(obj).resolve().parent
    return Path.cwd() / "data"


def _path() -> Path:
    return secrets_dir() / FILE_NAME


# --- DPAPI (Windows) -----------------------------------------------------------
class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    src = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    desc = ctypes.c_wchar_p("minifactory-ai-key") if protect else None
    ok = fn(ctypes.byref(src), desc, None, None, None, 0, ctypes.byref(out))
    if not ok:
        raise OSError("DPAPI 처리에 실패했습니다(다른 Windows 계정에서 저장한 키일 수 있음).")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def _seal(payload: bytes) -> bytes:
    if sys.platform == "win32":
        return MAGIC_DPAPI + _dpapi(payload, True)
    return MAGIC_PLAIN + base64.b64encode(payload)


def _open(blob: bytes) -> bytes:
    if blob.startswith(MAGIC_DPAPI):
        return _dpapi(blob[len(MAGIC_DPAPI):], False)
    if blob.startswith(MAGIC_PLAIN):
        return base64.b64decode(blob[len(MAGIC_PLAIN):])
    raise ValueError("알 수 없는 키 파일 형식입니다.")


# --- 공개 API -------------------------------------------------------------------
def parse_key_file(content: str) -> tuple[str, str]:
    """키 파일 내용 → (provider, api_key). 텍스트(키 한 줄) · .env(ANTHROPIC_API_KEY=…) · JSON 지원."""
    text = content.strip().lstrip("﻿")
    if text.startswith("{"):
        try:
            data: dict[str, Any] = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError("JSON 형식이 올바르지 않습니다.") from exc
        key = str(data.get("api_key") or data.get("ANTHROPIC_API_KEY") or data.get("key") or "")
        text = key
    m = ANTHROPIC_RE.search(text)
    if not m:
        raise ValueError("Anthropic API 키(sk-ant-…)를 찾지 못했습니다. 키 한 줄, "
                         "ANTHROPIC_API_KEY=… 줄, 또는 {\"api_key\": \"…\"} 형식의 파일을 올리세요.")
    return "anthropic", m.group(0)


def save_key(provider: str, api_key: str, label: str = "") -> StoredKey:
    stored = StoredKey(provider=provider, api_key=api_key, label=label[:80],
                       updated_at=datetime.now(UTC).isoformat())
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(stored.__dict__).encode()
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(_seal(payload))
    if sys.platform != "win32":
        os.chmod(tmp, 0o600)
    tmp.replace(path)
    return stored


def load_key() -> StoredKey | None:
    path = _path()
    if not path.is_file():
        return None
    try:
        data = json.loads(_open(path.read_bytes()))
    except (OSError, ValueError):
        return None
    return StoredKey(**data)


def delete_key() -> bool:
    path = _path()
    if path.is_file():
        path.unlink()
        return True
    return False


def mask(key: str) -> str:
    return f"{key[:10]}…{key[-4:]}" if len(key) > 16 else "…"


def encryption_note() -> str:
    return ("Windows DPAPI(현재 사용자) 암호화" if sys.platform == "win32"
            else "소유자 전용 파일 권한(암호화 없음)")
