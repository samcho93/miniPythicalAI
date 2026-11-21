"""추론·알람 엔진: 새 feature_window 를 운영(PRODUCTION) 모델로 평가 → inference_result
→ 연속 초과 시 pdm_alert → 콜백(정비 오더 생성, PLC 단계 신호, MQTT 발행).

AI 는 권고만 합니다. PLC 로는 단계(0 정상/1 주의/2 위험)만 전달하고 정지 판단은 PLC 가 합니다.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factory_ai.train import MIN_RUNNING, anomaly_scores, load_artifact
from factory_common.cells import cell_of, equipment_label
from factory_common.db import as_utc
from factory_common.equipment import FAULT_LABEL_KO
from factory_common.models import (
    Equipment,
    FeatureWindow,
    InferenceResult,
    ModelRegistry,
    PdmAlert,
)
from factory_common.objstore import ObjectStore
from factory_common.twin import PdmAlertBrief, PdmLevel, PdmState

LEVEL_ORDER: dict[str, int] = {"NORMAL": 0, "WARNING": 1, "CRITICAL": 2}
FEATURE_KO = {
    "vib_rms": "진동 RMS", "vib_kurtosis": "진동 첨도", "vib_crest": "진동 파고율",
    "vib_band_0_50": "진동 0~50Hz", "vib_band_50_200": "진동 50~200Hz",
    "vib_band_200_500": "진동 200~500Hz", "vib_band_500_1000": "진동 500~1000Hz",
    "current_mean": "전류 평균", "current_std": "전류 변동", "temp_mean": "온도",
    "belt_offset_abs": "벨트 사행", "vacuum_mean": "진공압", "pick_fail_rate": "픽 실패율",
    "pad_contamination": "흡착 패드 오염", "air_pressure_mean": "공급 에어압",
    "belt_wear": "벨트 마모(비전)", "motor_hotspot": "모터 핫스팟(열화상)",
}


@dataclass
class EqState:
    level: PdmLevel = "NORMAL"
    over: int = 0
    under: int = 0
    last_score: float = 0.0
    last_ts: datetime | None = None
    model_label: str | None = None


@dataclass
class LoadedModel:
    model_id: int
    label: str
    art: dict[str, Any]


@dataclass
class PdmEngine:
    store: ObjectStore
    warn_consecutive: int = 3
    critical_consecutive: int = 12
    on_alert: list[Callable[[PdmAlert, str], None]] = field(default_factory=list)
    # (셀 번호, 단계 0/1/2) — 셀(설비)마다 해당 셀 설비들의 최고 단계를 PLC 에 전달
    on_level: list[Callable[[int, int], None]] = field(default_factory=list)
    states: dict[str, EqState] = field(default_factory=dict)
    _models: dict[tuple[int, str], LoadedModel] = field(default_factory=dict)
    _cursor: int | None = None
    _plc_level: dict[int, int] = field(default_factory=dict)

    def _model(self, db: Session, eq_id: int, kind: str) -> LoadedModel | None:
        row = db.scalar(select(ModelRegistry).where(
            ModelRegistry.equipment_id == eq_id, ModelRegistry.kind == kind,
            ModelRegistry.status == "PRODUCTION").order_by(ModelRegistry.version.desc()))
        if row is None:
            return None
        cached = self._models.get((eq_id, kind))
        if cached is None or cached.model_id != row.id:
            cached = LoadedModel(row.id, f"{row.name} v{row.version}",
                                 load_artifact(self.store, row.artifact_key))
            self._models[(eq_id, kind)] = cached
        return cached

    def run(self, db: Session) -> int:
        """새 윈도우를 평가하고 처리한 수를 돌려줍니다."""
        if self._cursor is None:
            self._cursor = int(db.scalar(select(func.max(InferenceResult.feature_window_id)))
                               or 0)
        windows = db.scalars(select(FeatureWindow).where(FeatureWindow.id > self._cursor)
                             .order_by(FeatureWindow.id)).all()
        codes = {e.id: e.code for e in db.scalars(select(Equipment))}
        done = 0
        for fw in windows:
            self._cursor = fw.id
            if not fw.features or fw.cond.get("running_ratio", 0) < MIN_RUNNING:
                continue
            anomaly = self._model(db, fw.equipment_id, "anomaly")
            if anomaly is None:
                continue
            names = anomaly.art["feature_names"]
            x = np.array([[fw.features.get(n, 0.0) for n in names]])
            score = float(anomaly_scores(anomaly.art, x)[0])
            probs: dict[str, float] | None = None
            predicted: str | None = None
            clf = self._model(db, fw.equipment_id, "classifier")
            if clf is not None:
                cx = np.array([[fw.features.get(n, 0.0) for n in clf.art["feature_names"]]])
                p = clf.art["model"].predict_proba(cx)[0]
                probs = {str(c): round(float(v), 4)
                         for c, v in zip(clf.art["model"].classes_, p, strict=True)}
                faults = {k: v for k, v in probs.items() if k != "normal"}
                if faults:
                    predicted = max(faults, key=lambda k: faults[k])
            code = codes[fw.equipment_id]
            st = self.states.setdefault(code, EqState())
            prev = st.level
            if score >= 1.0:
                st.over, st.under = st.over + 1, 0
            else:
                st.under, st.over = st.under + 1, 0
            if st.over >= self.critical_consecutive:
                st.level = "CRITICAL"
            elif st.over >= self.warn_consecutive and st.level == "NORMAL":
                st.level = "WARNING"
            elif st.under >= self.warn_consecutive:
                st.level = "NORMAL"
            st.last_score, st.last_ts, st.model_label = score, as_utc(fw.ts_end), anomaly.label
            db.add(InferenceResult(
                ts=fw.ts_end, equipment_id=fw.equipment_id, model_id=anomaly.model_id,
                feature_window_id=fw.id, anomaly_score=round(score, 4), level=st.level,
                predicted_fault=predicted if score >= 1.0 else None, fault_probs=probs,
            ))
            if LEVEL_ORDER[st.level] > LEVEL_ORDER[prev]:
                self._raise_alert(db, fw, code, st, anomaly, predicted)
            done += 1
        db.commit()
        per_cell: dict[int, int] = {}
        for c, s in self.states.items():
            cell = cell_of(c) or 1
            per_cell[cell] = max(per_cell.get(cell, 0), LEVEL_ORDER[s.level])
        for cell, level in per_cell.items():
            if level != self._plc_level.get(cell, 0):
                self._plc_level[cell] = level
                for cb in self.on_level:
                    cb(cell, level)
        return done

    def _raise_alert(
        self, db: Session, fw: FeatureWindow, code: str, st: EqState, model: LoadedModel,
        predicted: str | None,
    ) -> None:
        names = model.art["feature_names"]
        x = np.array([fw.features.get(n, 0.0) for n in names])
        z = (x - model.art["mean"]) / model.art["std"]
        top = np.argsort(-np.abs(z))[:3]
        evidence = [{"feature": names[i], "label": FEATURE_KO.get(names[i], names[i]),
                     "value": round(float(x[i]), 4), "z": round(float(z[i]), 2)} for i in top]
        guess = f" ({FAULT_LABEL_KO.get(predicted, predicted)} 의심)" if predicted else ""
        level_ko = "위험" if st.level == "CRITICAL" else "주의"
        message = f"[{level_ko}] {equipment_label(code)} 이상 징후{guess}"
        alert = db.scalar(select(PdmAlert).where(PdmAlert.equipment_id == fw.equipment_id,
                                                 PdmAlert.status != "CLOSED"))
        if alert is None:
            alert = PdmAlert(equipment_id=fw.equipment_id, level=st.level, message=message,
                             evidence=evidence, model_id=model.model_id,
                             inference_ts=fw.ts_end, status="OPEN")
            db.add(alert)
        else:  # 같은 설비의 열린 알람은 단계만 올립니다.
            alert.level, alert.message, alert.evidence = st.level, message, evidence
        db.flush()
        for cb in self.on_alert:
            cb(alert, code)

    def pdm_state(self, db: Session) -> PdmState:
        rows = db.execute(
            select(PdmAlert, Equipment.code).join(Equipment, Equipment.id == PdmAlert.equipment_id)
            .where(PdmAlert.status != "CLOSED").order_by(PdmAlert.id.desc()).limit(10)
        ).all()
        levels: dict[str, PdmLevel] = {c: s.level for c, s in self.states.items()}
        overall: PdmLevel = max(levels.values(), key=lambda v: LEVEL_ORDER[v], default="NORMAL")
        return PdmState(
            level=overall, equipment_levels=levels,
            alerts=[PdmAlertBrief(id=a.id, equipment_code=c, level=_level(a.level),
                                  message=a.message) for a, c in rows],
        )


def _level(value: str) -> PdmLevel:
    if value == "CRITICAL":
        return "CRITICAL"
    return "NORMAL" if value == "NORMAL" else "WARNING"
