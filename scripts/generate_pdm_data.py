"""학습용 데이터를 시뮬레이터로 빠르게 생성합니다(실시간보다 빠름, 웹 서버 불필요).

    python scripts/generate_pdm_data.py --minutes 30 --faults --train

정상 운전 → (옵션) 고장 유형별 주입·종료 반복 → 특징 추출 → (옵션) 데이터셋 생성·학습.
DATABASE_URL 이 가리키는 DB 에 기록합니다(기본: factory_dev.db). 실행 중인 서버와 같은 DB 를 쓰지 마세요.
"""

import argparse
import sys
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from factory_ai.train import create_dataset, train_models
from factory_app.main import create_app
from factory_app.runtime import Runtime
from factory_common.db import session_factory
from factory_common.models import FeatureWindow

FAULTS = ["bearing", "imbalance", "belt", "vacuum_leak", "pad_contamination"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=20, help="정상 운전 시간(분)")
    ap.add_argument("--faults", action="store_true", help="고장 유형별 주입 구간 추가")
    ap.add_argument("--fault-minutes", type=float, default=3)
    ap.add_argument("--train", action="store_true", help="데이터셋 생성 후 학습")
    args = ap.parse_args()

    app = create_app(start_runtime=False)
    with TestClient(app) as client:
        client.headers["X-Actor"] = "data-generator"
        app.state.peer = client
        origin = datetime.now(UTC).replace(microsecond=0)
        rt = Runtime(client, store=app.state.object_store, origin=origin)
        app.state.runtime = rt
        rt.advance(0.5)
        rt.gateway.command("start")
        print(f"정상 운전 {args.minutes}분 생성 중...", flush=True)
        rt.advance(args.minutes * 60)
        if args.faults:
            for fault in FAULTS:
                print(f"고장 주입: {fault}", flush=True)
                ev = rt.inject_fault(fault, 0.7, args.fault_minutes * 60)
                rt.advance(args.fault_minutes * 60)
                rt.clear_fault(ev.id)
                rt.advance(60)  # 회복 구간
        rt.recorder.flush()
        rt.run_ai()
        with session_factory()() as db:
            n = db.scalar(select(func.count()).select_from(FeatureWindow))
            print(f"feature_window: {n}개")
            if args.train:
                end = rt.gateway.now()
                ds = create_dataset(db, f"gen-{origin:%Y%m%d-%H%M%S}",
                                    origin - timedelta(seconds=1), end, ["CONV-01", "DELTA-01"])
                print(f"데이터셋 {ds.name}: {ds.label_counts}")
                for m in train_models(db, rt.store, ds):
                    print(f"  {m.name} v{m.version} [{m.status}] {m.metrics}")
        rt.bus.close()
    return None


if __name__ == "__main__":
    sys.exit(main())
