"""상태·유형 코드. DB 에는 문자열로 저장하고, 한국어 표시는 웹 UI 에서 매핑합니다."""

from enum import StrEnum


class ItemType(StrEnum):
    RAW = "RAW"  # 공작물(원자재)
    PACKAGING = "PACKAGING"  # 포장재
    FINISHED = "FINISHED"  # 완제품


class OrderStatus(StrEnum):
    OPEN = "OPEN"
    IN_PRODUCTION = "IN_PRODUCTION"
    PARTIALLY_SHIPPED = "PARTIALLY_SHIPPED"
    SHIPPED = "SHIPPED"


class TxnType(StrEnum):
    RECEIPT = "RECEIPT"  # 생산 입고
    ISSUE = "ISSUE"  # BOM 자재 출고(백플러시)
    SHIPMENT = "SHIPMENT"  # 고객 출고
    ADJUST = "ADJUST"  # 재고 조정


class PlanStatus(StrEnum):
    DRAFT = "DRAFT"
    RELEASED = "RELEASED"  # MES 작업오더 전송 완료
    COMPLETED = "COMPLETED"


class ScheduleStatus(StrEnum):
    DRAFT = "DRAFT"  # 작성 · 편집 중
    CONFIRMED = "CONFIRMED"  # 계획 확정(검토 완료)
    RELEASED = "RELEASED"  # MES 작업지시 · 설비 배정 전송(생산 시작)
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class PurchaseStatus(StrEnum):
    OPEN = "OPEN"
    PARTIAL = "PARTIAL"
    RECEIVED = "RECEIVED"
    CANCELLED = "CANCELLED"


class ShipmentStatus(StrEnum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"


class WorkOrderStatus(StrEnum):
    WAITING = "WAITING"  # 대기
    RUNNING = "RUNNING"  # 진행
    COMPLETED = "COMPLETED"  # 완료
    ABORTED = "ABORTED"  # 중단


class LotType(StrEnum):
    WORKPIECE = "WORKPIECE"
    BOX = "BOX"
    CRATE = "CRATE"


class EquipmentState(StrEnum):
    IDLE = "IDLE"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    ERROR = "ERROR"
    MAINTENANCE = "MAINTENANCE"
    CHANGEOVER = "CHANGEOVER"  # 품목(색) 전환
    OFF = "OFF"  # 사용 안 함(셀 비활성)


class Severity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class MaintenanceStatus(StrEnum):
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    CLOSED = "CLOSED"
