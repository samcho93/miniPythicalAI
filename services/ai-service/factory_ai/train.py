"""데이터셋 생성 → 학습 → 평가 → model_registry 등록.

- 이상탐지(anomaly): 운전 중 정상 윈도우로 StandardScaler + IsolationForest 학습.
  점수는 학습 데이터의 중앙값 → 0, 99.5 백분위 → 1.0 이 되도록 정규화(1.0 이상 = 임계 초과).
- 고장 분류(classifier): 라벨(고장 유형)이 2종 이상 있으면 RandomForest 학습.
- 평가: 시간순 70/30 분할로 정상 오탐률, 고장 검출률, 고장별 검출 지연.
  운전조건 변화 강인성은 시뮬레이터 속도가 고정이라 아직 평가하지 않습니다(metrics 에 명시).
"""

import io
from datetime import datetime, timedelta
from typing import Any

import joblib
import numpy as np
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factory_common.db import as_utc
from factory_common.models import DatasetVersion, Equipment, FeatureWindow, ModelRegistry
from factory_common.objstore import ObjectStore

MIN_RUNNING = 0.5
EXCLUDED_LABELS = ("recovery",)  # 고장 직후 잔류 구간: 학습·평가 제외
# 이산적이거나 정상 분산이 거의 0 인 특징의 z-점수 분모 하한(단위는 특징 단위)
STD_FLOOR = {"pick_fail_rate": 5.0, "pad_contamination": 1.5, "belt_offset_abs": 0.6,
             "belt_wear": 1.5, "motor_hotspot": 1.5,
             "temp_mean": 1.0, "current_std": 0.02}


def create_dataset(
    db: Session, name: str, start: datetime, end: datetime, equipment_codes: list[str]
) -> DatasetVersion:
    eq_ids = [e.id for e in db.scalars(select(Equipment).where(
        Equipment.code.in_(equipment_codes)))]
    rows = db.execute(
        select(FeatureWindow.label, func.count())
        .where(FeatureWindow.equipment_id.in_(eq_ids), FeatureWindow.ts_start >= start,
               FeatureWindow.ts_end <= end)
        .group_by(FeatureWindow.label)
    ).all()
    counts = {label: int(n) for label, n in rows}
    ds = DatasetVersion(
        name=name, start_ts=start, end_ts=end, equipment_codes=equipment_codes,
        label_rule={"source": "fault_injection_event", "rule": "window_midpoint_in_fault",
                    "min_running_ratio": MIN_RUNNING},
        n_windows=sum(counts.values()), label_counts=counts,
    )
    db.add(ds)
    db.commit()
    return ds


def _load(db: Session, ds: DatasetVersion, eq_id: int) -> list[FeatureWindow]:
    rows = db.scalars(
        select(FeatureWindow)
        .where(FeatureWindow.equipment_id == eq_id, FeatureWindow.ts_start >= ds.start_ts,
               FeatureWindow.ts_end <= ds.end_ts)
        .order_by(FeatureWindow.ts_start)
    ).all()
    return [r for r in rows if r.features and r.cond.get("running_ratio", 0) >= MIN_RUNNING
            and r.label not in EXCLUDED_LABELS]


def _next_version(db: Session, name: str) -> int:
    return int(db.scalar(select(func.max(ModelRegistry.version)).where(
        ModelRegistry.name == name)) or 0) + 1


def _register(
    db: Session, store: ObjectStore, name: str, kind: str, eq_id: int, ds: DatasetVersion,
    feature_names: list[str], metrics: dict[str, Any], threshold: float | None,
    artifact: dict[str, Any],
) -> ModelRegistry:
    version = _next_version(db, name)
    key = f"models/{name}/v{version}.joblib"
    buf = io.BytesIO()
    joblib.dump(artifact, buf)
    store.put(key, buf.getvalue())
    has_prod = db.scalar(select(ModelRegistry.id).where(
        ModelRegistry.name == name, ModelRegistry.status == "PRODUCTION")) is not None
    model = ModelRegistry(
        name=name, version=version, kind=kind, equipment_id=eq_id, dataset_version_id=ds.id,
        feature_names=feature_names, metrics=metrics, threshold=threshold, artifact_key=key,
        status="CANDIDATE" if has_prod else "PRODUCTION",
    )
    db.add(model)
    db.commit()
    return model


def load_artifact(store: ObjectStore, key: str) -> dict[str, Any]:
    data: dict[str, Any] = joblib.load(io.BytesIO(store.get(key)))
    return data


def anomaly_scores(art: dict[str, Any], x: np.ndarray) -> np.ndarray:
    """IsolationForest 점수와 특징별 z-점수 최댓값 중 큰 쪽(둘 다 1.0 = 임계)."""
    raw = -art["model"].score_samples(art["scaler"].transform(x))
    s_if = (raw - art["a_median"]) / max(art["a_thr"] - art["a_median"], 1e-9)
    z = np.abs((x - art["mean"]) / art["std"]).max(axis=1)
    return np.asarray(np.maximum(s_if, z / art.get("z_limit", np.inf)))


def train_models(
    db: Session, store: ObjectStore, ds: DatasetVersion, warn_consecutive: int = 3,
    seed: int = 0,
) -> list[ModelRegistry]:
    out: list[ModelRegistry] = []
    for code in ds.equipment_codes:
        eq = db.scalar(select(Equipment).where(Equipment.code == code))
        if eq is None:
            continue
        rows = _load(db, ds, eq.id)
        normal = [r for r in rows if r.label == "normal"]
        if len(normal) < 20:
            continue
        names = sorted(normal[0].features)
        x_all = np.array([[r.features.get(n, 0.0) for n in names] for r in rows])
        labels = np.array([r.label for r in rows])
        is_normal = labels == "normal"
        x_norm = x_all[is_normal]
        cut = int(len(x_norm) * 0.7)
        x_tr, x_val = x_norm[:cut], x_norm[cut:]
        scaler = StandardScaler().fit(x_tr)
        model = IsolationForest(n_estimators=200, contamination="auto", random_state=seed)
        model.fit(scaler.transform(x_tr))
        raw_tr = -model.score_samples(scaler.transform(x_tr))
        mean = x_tr.mean(axis=0)
        floor = np.array([STD_FLOOR.get(n, 1e-3) for n in names])
        std = np.maximum(np.maximum(x_tr.std(axis=0), 0.02 * np.abs(mean)), floor)
        z_tr = np.abs((x_tr - mean) / std).max(axis=1)
        art = {"scaler": scaler, "model": model, "feature_names": names, "mean": mean,
               "std": std, "a_median": float(np.median(raw_tr)),
               "a_thr": float(np.quantile(raw_tr, 0.995)),
               "z_limit": max(6.0, 1.3 * float(np.quantile(z_tr, 0.99)))}
        score_all = anomaly_scores(art, x_all)
        score_val = anomaly_scores(art, x_val) if len(x_val) else np.array([])
        metrics: dict[str, Any] = {
            "n_train": int(len(x_tr)), "n_val_normal": int(len(x_val)),
            "false_positive_rate": float(np.mean(score_val >= 1.0)) if len(x_val) else None,
            "robustness_condition_change": "미평가(시뮬레이터 속도 고정)",
        }
        faults: dict[str, list[float]] = {}
        delays: list[float] = []
        by_event: dict[int, list[tuple[datetime, float]]] = {}
        for r, s in zip(rows, score_all, strict=True):
            if r.label != "normal":
                faults.setdefault(r.label, []).append(float(s >= 1.0))
                if r.fault_event_id is not None:
                    by_event.setdefault(r.fault_event_id, []).append((as_utc(r.ts_end), s))
        for points in by_event.values():
            points.sort()
            hits = 0
            for ts, s in points:
                hits = hits + 1 if s >= 1.0 else 0
                if hits >= warn_consecutive:
                    delays.append((ts - points[0][0]).total_seconds())
                    break
        metrics["recall_by_fault"] = {k: float(np.mean(v)) for k, v in faults.items()}
        metrics["fault_events"] = len(by_event)
        metrics["detected_events"] = len(delays)
        metrics["mean_detection_delay_s"] = float(np.mean(delays)) if delays else None
        out.append(_register(db, store, f"anomaly-{code}", "anomaly", eq.id, ds, names,
                             metrics, 1.0, art))

        fault_labels = [lb for lb, v in faults.items() if len(v) >= 5]
        if fault_labels:
            mask = np.isin(labels, ["normal", *fault_labels])
            x_c, y_c = x_all[mask], labels[mask]
            x_a, x_b, y_a, y_b = train_test_split(x_c, y_c, test_size=0.3, random_state=seed,
                                                  stratify=y_c)
            clf = RandomForestClassifier(n_estimators=200, random_state=seed,
                                         class_weight="balanced").fit(x_a, y_a)
            pred = clf.predict(x_b)
            per_class = {str(c): float(np.mean(pred[y_b == c] == c)) for c in np.unique(y_b)}
            out.append(_register(
                db, store, f"classifier-{code}", "classifier", eq.id, ds, names,
                {"accuracy": float(np.mean(pred == y_b)), "recall_by_class": per_class,
                 "classes": list(map(str, clf.classes_)), "n_test": int(len(y_b))},
                None, {"model": clf, "feature_names": names},
            ))
    return out


def auto_bootstrap(db: Session, store: ObjectStore, now: datetime, codes: list[str],
                   min_normal: int = 120, lookback_min: float = 60.0) -> list[str]:
    """운영 모델이 없는 설비를 정상 데이터로 자동 학습 · 운영 등록합니다(정상 데이터만으로 시작).

    대상 설비마다 최근 lookback_min 분의 운전 중 정상 윈도우가 min_normal 개 이상이면 데이터셋을 만들고
    학습해 운영(PRODUCTION)으로 올립니다. 설비를 늘린 직후에도 데이터가 모이면 스스로 시작됩니다.
    """
    done: list[str] = []
    end = as_utc(now)
    start = end - timedelta(minutes=lookback_min)
    for code in codes:
        eq = db.scalar(select(Equipment).where(Equipment.code == code))
        if eq is None or db.scalar(select(ModelRegistry.id).where(
                ModelRegistry.equipment_id == eq.id, ModelRegistry.kind == "anomaly",
                ModelRegistry.status == "PRODUCTION")) is not None:
            continue
        n_normal = db.scalar(select(func.count()).select_from(FeatureWindow).where(
            FeatureWindow.equipment_id == eq.id, FeatureWindow.label == "normal",
            FeatureWindow.ts_end >= start)) or 0
        if n_normal < min_normal:
            continue
        ds = create_dataset(db, f"auto-{code}-{end:%Y%m%d-%H%M%S}", start, end, [code])
        made = train_models(db, store, ds)
        for m in made:
            for other in db.scalars(select(ModelRegistry).where(
                    ModelRegistry.name == m.name, ModelRegistry.status == "PRODUCTION")):
                other.status = "ARCHIVED"
            m.status = "PRODUCTION"
        db.commit()
        if made:
            done.append(code)
    return done
