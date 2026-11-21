"""설비(셀) 구성: 작업대 1대 = 셀 1개 = 컨베이어 · 델타 · UR3 · 공압 · 카메라 A/B 가 모두 있는 독립 라인.

셀은 1~MAX_CELLS 대로 바꿀 수 있고, 설비 코드는 역할 + 셀 번호로 만듭니다(예: CONV-02, CAM-A-03).
셀마다 line_id 가 다르고(line1~line4) MQTT 토픽 · 시계열 레코드도 셀 단위로 나뉩니다.

제품(색상): 공작물은 같은 직사각형에 색만 5종. 설비 1대는 한 번에 한 색을 생산합니다.
"""

import copy
import re
from dataclasses import dataclass

from factory_common.lineconfig import LineConfig

MAX_CELLS = 4

# 역할: (코드 접두어, 이름, 설비 유형)
ROLES: dict[str, tuple[str, str, str]] = {
    "LINE": ("LINE", "미니공장 설비", "LINE"),
    "CONV": ("CONV", "공급 컨베이어", "CONVEYOR"),
    "DELTA": ("DELTA", "델타 로봇", "DELTA_ROBOT"),
    "UR3": ("UR3", "UR3 협동로봇", "UR_ROBOT"),
    "AIR": ("AIR", "공압 유닛", "PNEUMATIC"),
    "CAMA": ("CAM-A", "카메라 A (공작물 검출)", "CAMERA"),
    "CAMB": ("CAM-B", "카메라 B (예지보전 비전)", "CAMERA"),
}
ROLE_KO: dict[str, str] = {
    "LINE": "설비", "CONV": "컨베이어", "DELTA": "델타 로봇", "UR3": "UR3", "AIR": "공압",
    "CAMA": "카메라 A", "CAMB": "카메라 B",
}
_PREFIX_ROLE = {prefix: role for role, (prefix, _, _) in ROLES.items()}
_CODE_RE = re.compile(r"^(?P<prefix>[A-Z0-9-]+?)-(?P<cell>\d{2})$")

# 예지보전 고장 유형 → 대상 역할
FAULT_ROLE: dict[str, str] = {
    "imbalance": "CONV",
    "bearing": "CONV",
    "belt": "CONV",
    "vacuum_leak": "DELTA",
    "pad_contamination": "DELTA",
}
PDM_ROLES = ("CONV", "DELTA")


def eq_code(role: str, cell: int = 1) -> str:
    return f"{ROLES[role][0]}-{cell:02d}"


def parse_code(code: str) -> tuple[str, int] | None:
    """설비 코드 → (역할, 셀 번호). 형식이 아니면 None."""
    m = _CODE_RE.match(code)
    if not m or m.group("prefix") not in _PREFIX_ROLE:
        return None
    return _PREFIX_ROLE[m.group("prefix")], int(m.group("cell"))


def role_of(code: str) -> str | None:
    p = parse_code(code)
    return p[0] if p else None


def cell_of(code: str) -> int | None:
    p = parse_code(code)
    return p[1] if p else None


def cell_line_id(cell: int) -> str:
    return f"line{cell}"


def equipment_label(code: str) -> str:
    """사람이 읽는 설비 이름: '컨베이어 #2'."""
    p = parse_code(code)
    return f"{ROLE_KO[p[0]]} #{p[1]}" if p else code


def equipment_name(code: str) -> str:
    """정식 이름: '공급 컨베이어 #2'."""
    p = parse_code(code)
    return f"{ROLES[p[0]][1]} #{p[1]}" if p else code


def fault_equipment(fault_type: str, cell: int) -> str:
    return eq_code(FAULT_ROLE[fault_type], cell)


def all_equipment(max_cells: int = MAX_CELLS) -> list[tuple[str, str, str, int]]:
    """(코드, 이름, 유형, 셀) — 설비 기준정보. 셀 수를 줄여도 기준정보는 남겨 이력을 보존합니다."""
    out = []
    for cell in range(1, max_cells + 1):
        for role, (_, name, eq_type) in ROLES.items():
            out.append((eq_code(role, cell), f"{name} #{cell}", eq_type, cell))
    return out


def cell_config(base: LineConfig, cell: int) -> LineConfig:
    """line.yaml(셀 1대 기준)을 셀 n 용으로: line_id · 설비 코드만 바꾸고 치수 · 좌표는 셀 로컬 그대로."""
    data = copy.deepcopy(base.data)
    data["line_id"] = cell_line_id(cell)
    data["cell"] = cell
    for section, role in (("conveyor", "CONV"), ("delta", "DELTA"), ("ur", "UR3"),
                          ("camera_a", "CAMA"), ("camera_b", "CAMB")):
        data[section]["equipment_code"] = eq_code(role, cell)
    data["equipment"] = {role: eq_code(role, cell) for role in ROLES}
    return LineConfig(data)


# ------------------------------------------------------------------ 제품(색상)
@dataclass(frozen=True)
class ProductColor:
    key: str  # WHT, RED ...
    name_ko: str
    hex: str  # 화면 표시 색
    bgr: tuple[int, int, int]  # 합성 카메라 영상 색(밝기 포함)


COLORS: dict[str, ProductColor] = {c.key: c for c in (
    ProductColor("WHT", "화이트", "#eef0f2", (236, 238, 240)),
    ProductColor("RED", "레드", "#d93a3a", (58, 58, 220)),
    ProductColor("YEL", "옐로", "#f2c230", (48, 196, 245)),
    ProductColor("GRN", "그린", "#2fae5b", (90, 178, 48)),
    ProductColor("BLU", "블루", "#2f6fd6", (220, 120, 47)),
)}
DEFAULT_COLOR = "WHT"


def product_code(color: str) -> str:
    """완제품(공작물 4개입 박스) 품목 코드."""
    return f"FG-BOX4-{color}"


def piece_code(color: str) -> str:
    """공작물(원자재) 품목 코드."""
    return f"WP-RECT-{color}"


def color_of_item(item_code: str | None) -> str | None:
    """FG-BOX4-RED / WP-RECT-RED → RED. 색 품목이 아니면 None."""
    if not item_code:
        return None
    tail = item_code.rsplit("-", 1)[-1]
    return tail if tail in COLORS else None
