"""설비 기준 목록. 시드와 런타임(시계열 저장 전 설비 행 보장)이 함께 사용합니다.

설비 코드는 factory_common.cells 의 역할 + 셀 번호 규칙(CONV-01 … CONV-04)을 따릅니다.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from factory_common.cells import FAULT_ROLE, MAX_CELLS, all_equipment, cell_line_id, eq_code
from factory_common.models import Equipment

# 하위 호환: 셀 1 기준 고장 유형 → 설비 코드
FAULT_EQUIPMENT: dict[str, str] = {k: eq_code(role, 1) for k, role in FAULT_ROLE.items()}

FAULT_LABEL_KO: dict[str, str] = {
    "imbalance": "불균형",
    "bearing": "베어링 결함",
    "belt": "벨트 이상",
    "vacuum_leak": "진공 누설",
    "pad_contamination": "흡착 패드 오염",
}


def ensure_equipment(db: Session, line_id: str | None = None,
                     max_cells: int = MAX_CELLS) -> dict[str, int]:
    """기준 설비 행(셀 1~max_cells)이 없으면 만들고 {코드: id} 를 돌려줍니다(커밋 포함)."""
    existing = {e.code: e for e in db.scalars(select(Equipment))}
    created = False
    for code, name, eq_type, cell in all_equipment(max_cells):
        if code not in existing:
            eq = Equipment(code=code, name=name, equipment_type=eq_type,
                           line_id=cell_line_id(cell))
            db.add(eq)
            existing[code] = eq
            created = True
    if created:
        db.commit()
    return {code: eq.id for code, eq in existing.items()}
