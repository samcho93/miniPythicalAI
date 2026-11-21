"""현장·시계열 테이블 (CLAUDE.md 6.3). PostgreSQL 에서는 TimescaleDB 하이퍼테이블로 전환합니다.

하이퍼테이블 제약(유니크 인덱스에 시간 컬럼 포함) 때문에 대리키 없이 (ts, ...) 복합 기본키를 씁니다.
모든 레코드는 line_id·equipment_id·ts 와 운전조건(cond_*)을 함께 저장합니다(5.3).
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from factory_common.models.base import Base


def ts_pk() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), primary_key=True)


def equipment_pk() -> Mapped[int]:
    return mapped_column(ForeignKey("equipment.id"), primary_key=True)


class PlcTagLog(Base):
    __tablename__ = "plc_tag_log"

    ts: Mapped[datetime] = ts_pk()
    tag: Mapped[str] = mapped_column(String(40), primary_key=True)
    line_id: Mapped[str] = mapped_column(String(40), primary_key=True)  # 설비(셀)마다 같은 태그
    value: Mapped[float]


class RobotState(Base):
    __tablename__ = "robot_state"

    ts: Mapped[datetime] = ts_pk()
    equipment_id: Mapped[int] = equipment_pk()
    line_id: Mapped[str] = mapped_column(String(40))
    state: Mapped[str] = mapped_column(String(20))
    safety: Mapped[str | None] = mapped_column(String(20))
    joints: Mapped[list[float] | None] = mapped_column(JSON)  # UR 관절각(rad)
    tcp: Mapped[list[float] | None] = mapped_column(JSON)  # 델타 엔드이펙터 (x,y,z)
    currents: Mapped[list[float] | None] = mapped_column(JSON)
    temps: Mapped[list[float] | None] = mapped_column(JSON)


class SensorReading(Base):
    __tablename__ = "sensor_reading"

    ts: Mapped[datetime] = ts_pk()
    equipment_id: Mapped[int] = equipment_pk()
    metric: Mapped[str] = mapped_column(String(40), primary_key=True)
    line_id: Mapped[str] = mapped_column(String(40))
    value: Mapped[float]
    unit: Mapped[str] = mapped_column(String(10))
    cond_speed: Mapped[float | None]  # 컨베이어 속도(m/s)
    cond_running: Mapped[bool | None]  # 라인 운전 중 여부(부하)
    work_order_no: Mapped[str | None] = mapped_column(String(40))


class VibrationWindow(Base):
    """진동 파형 윈도우 메타. 파형 자체는 객체 저장소(object_key, float32 npy)에 둡니다."""

    __tablename__ = "vibration_window"

    ts: Mapped[datetime] = ts_pk()  # 윈도우 시작 시각
    equipment_id: Mapped[int] = equipment_pk()
    line_id: Mapped[str] = mapped_column(String(40))
    sample_rate_hz: Mapped[int]
    n_samples: Mapped[int]
    rms: Mapped[float]
    object_key: Mapped[str] = mapped_column(String(200))
    cond_speed: Mapped[float | None]
    cond_running: Mapped[bool | None]
    work_order_no: Mapped[str | None] = mapped_column(String(40))


class VisionDetection(Base):
    """카메라 A 피킹 검출 결과(트랙 등록 시점)."""

    __tablename__ = "vision_detection"

    ts: Mapped[datetime] = ts_pk()
    track_id: Mapped[int] = mapped_column(primary_key=True)
    equipment_id: Mapped[int] = mapped_column(ForeignKey("equipment.id"), primary_key=True,
                                              index=True)  # 설비(셀)마다 트랙 번호가 따로
    line_id: Mapped[str] = mapped_column(String(40))
    x: Mapped[float]
    y: Mapped[float]
    theta_deg: Mapped[float]
    length: Mapped[float]
    width: Mapped[float]
    confidence: Mapped[float]
    encoder: Mapped[int]
    status: Mapped[str] = mapped_column(String(20))  # ACCEPTED / REJECTED


class ImageAsset(Base):
    __tablename__ = "image_asset"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    equipment_id: Mapped[int] = mapped_column(ForeignKey("equipment.id"), index=True)
    target: Mapped[str] = mapped_column(String(40))  # belt / pad / pick
    object_key: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(40), default="image/jpeg")


class VisionPdmEvent(Base):
    """카메라 B 예지보전 비전 측정(벨트 사행, 흡착 패드 오염)."""

    __tablename__ = "vision_pdm_event"

    ts: Mapped[datetime] = ts_pk()
    equipment_id: Mapped[int] = equipment_pk()  # 감시 대상 설비
    target: Mapped[str] = mapped_column(String(40), primary_key=True)
    line_id: Mapped[str] = mapped_column(String(40))
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON)
    image_asset_id: Mapped[int | None] = mapped_column(ForeignKey("image_asset.id"))


HYPERTABLES = [
    "plc_tag_log",
    "robot_state",
    "sensor_reading",
    "vibration_window",
    "vision_detection",
    "vision_pdm_event",
]
