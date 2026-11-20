"""라인 설비 기준 목록. 시드와 런타임(시계열 저장 전 설비 행 보장)이 함께 사용합니다."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from factory_common.models import Equipment

# (코드, 이름, 유형)
DEFAULT_EQUIPMENT: list[tuple[str, str, str]] = [
    ("LINE-01", "미니공장 라인", "LINE"),
    ("CONV-01", "공급 컨베이어", "CONVEYOR"),
    ("DELTA-01", "델타 로봇", "DELTA_ROBOT"),
    ("UR3-01", "UR3 협동로봇", "UR_ROBOT"),
    ("AIR-01", "공압 유닛", "PNEUMATIC"),
    ("CAM-A", "카메라 A (공작물 검출)", "CAMERA"),
    ("CAM-B", "카메라 B (예지보전 비전)", "CAMERA"),
]

FAULT_EQUIPMENT: dict[str, str] = {
    "imbalance": "CONV-01",
    "bearing": "CONV-01",
    "belt": "CONV-01",
    "vacuum_leak": "DELTA-01",
    "pad_contamination": "DELTA-01",
}

FAULT_LABEL_KO: dict[str, str] = {
    "imbalance": "불균형",
    "bearing": "베어링 결함",
    "belt": "벨트 이상",
    "vacuum_leak": "진공 누설",
    "pad_contamination": "흡착 패드 오염",
}


def ensure_equipment(db: Session, line_id: str) -> dict[str, int]:
    """기준 설비 행이 없으면 만들고 {코드: id} 를 돌려줍니다(커밋 포함)."""
    existing = {e.code: e for e in db.scalars(select(Equipment))}
    created = False
    for code, name, eq_type in DEFAULT_EQUIPMENT:
        if code not in existing:
            eq = Equipment(code=code, name=name, equipment_type=eq_type, line_id=line_id)
            db.add(eq)
            existing[code] = eq
            created = True
    if created:
        db.commit()
    return {code: eq.id for code, eq in existing.items()}
