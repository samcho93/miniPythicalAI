"""config/line.yaml, config/plc_map.yaml 로더. 주소·치수는 코드에 하드코딩하지 않고 여기서만 읽습니다."""

import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml


def config_dir() -> Path:
    """설정 디렉터리. CONFIG_DIR 환경변수 → 현재 폴더의 config → 저장소 루트의 config 순."""
    env = os.environ.get("CONFIG_DIR")
    if env:
        return Path(env)
    cwd = Path.cwd() / "config"
    if cwd.is_dir():
        return cwd
    return Path(__file__).resolve().parents[3] / "config"


class LineConfig:
    """line.yaml 래퍼. cfg["delta"]["home"] 또는 cfg.get("delta.home") 로 접근합니다."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def get(self, path: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @property
    def line_id(self) -> str:
        return str(self.data["line_id"])

    @property
    def box_capacity(self) -> int:
        return int(self.data["BOX_CAPACITY"])

    @property
    def crate_capacity(self) -> int:
        return int(self.data["CRATE_CAPACITY"])


@lru_cache
def load_line_config() -> LineConfig:
    with (config_dir() / "line.yaml").open(encoding="utf-8") as f:
        return LineConfig(yaml.safe_load(f))


# --- PLC 맵 ------------------------------------------------------------------
@dataclass(frozen=True)
class PlcTag:
    name: str
    device: str  # 원본 표기 (예: X1F, D100)
    kind: str  # X / Y / M / D
    address: int  # 정수 주소 (X/Y 는 xy_radix 로 해석)
    type: str  # bit / word / block
    comment: str
    scale: float = 1.0
    unit: str = ""
    length: int = 1
    ext: bool = False


class PlcMap:
    def __init__(self, data: dict[str, Any]) -> None:
        self.meta: dict[str, Any] = data["plc"]
        self.xy_radix = int(self.meta.get("xy_radix", 16))
        self.tags: dict[str, PlcTag] = {}
        for name, spec in data["tags"].items():
            kind, address = self.parse_device(spec["device"])
            self.tags[name] = PlcTag(
                name=name,
                device=spec["device"],
                kind=kind,
                address=address,
                type=spec["type"],
                comment=spec.get("comment", ""),
                scale=float(spec.get("scale", 1.0)),
                unit=spec.get("unit", ""),
                length=int(spec.get("length", 1)),
                ext=bool(spec.get("ext", False)),
            )

    def parse_device(self, device: str) -> tuple[str, int]:
        m = re.fullmatch(r"([XYMD])([0-9A-Fa-f]+)", device)
        if not m:
            raise ValueError(f"지원하지 않는 디바이스 표기: {device}")
        kind = m.group(1)
        radix = self.xy_radix if kind in "XY" else 10
        return kind, int(m.group(2), radix)

    def __getitem__(self, name: str) -> PlcTag:
        return self.tags[name]

    def by_kind(self, kind: str) -> list[PlcTag]:
        return sorted((t for t in self.tags.values() if t.kind == kind), key=lambda t: t.address)


@lru_cache
def load_plc_map() -> PlcMap:
    with (config_dir() / "plc_map.yaml").open(encoding="utf-8") as f:
        return PlcMap(yaml.safe_load(f))
