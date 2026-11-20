# 실습 시나리오 (시뮬레이터 기준)

모두 하드웨어 없이 `HW_MODE=sim` 으로 진행합니다. 웹: http://localhost:5173 (개발) 또는 compose 의 웹 포트.

## 1. 주문에서 출고까지 (ERP → MES → 라인 → ERP)
1. `/erp` 수주 탭: 고객 C-001, 품목 FG-BOX4, 수량 10 박스 입력.
2. 생산계획 탭: 수주 라인으로 계획 생성 → **MES 전송**.
3. `/line`: **기동**(확인 대화상자). 작업오더는 첫 적재함 출고 때 자동 시작됩니다(`line.yaml` `reporting.auto_start_work_order`).
4. 관찰: 공작물 검출(카메라 A 오버레이) → 델타 픽 → 박스 4개 → UR 적재 → 적재함 5박스 → 출고.
5. `/mes`: 실적·LOT 추적(적재함 LOT 입력 → 박스 → 공작물), `/erp`: 출고 확정·재고, `/dashboard`: OEE.

## 2. 안전·이상 대응
1. `/line` 시뮬레이터 패널에서 **비상정지 버튼** 누름 → 라인 ERROR, 적색등, MES 알람.
2. 리셋을 눌러도 복귀하지 않음을 확인(원인 미해소) → 비상정지 해제 → 리셋 → 기동.
3. 같은 방법으로 도어 열림, 에어압 저하, UR 보호정지를 실습합니다.

## 3. 예지보전 (데이터 → 학습 → 알람 → 정비)
1. 정상 운전 5분 이상(특징 윈도우가 쌓임: `GET /api/pdm/features?equipment_code=CONV-01`).
2. `POST /api/pdm/datasets {"minutes": 10}` → `POST /api/pdm/models/train {"dataset_version_id": n}`.
3. 시뮬레이터 패널에서 **베어링 결함**(강도 0.8) 주입 → 15~60초 후 주의/위험 알람.
4. 확인: `/dashboard` 알람·건강도, `/mes` 정비 오더(출처 PDM_ALERT), `/line` 황색등(라인은 계속 운전 — AI 는 권고만).
5. 고장 종료 → 다시 데이터 수집 → 고장 라벨 포함 데이터셋으로 재학습하면 분류 모델(`classifier-*`)도 생성됩니다.

## 4. 데이터 탐색 (AI 실습)
- 원시: `sensor_reading`, `vibration_window`(파형은 `data/objects/vibration/...npy`), `vision_pdm_event`
- 특징·라벨: `feature_window`(label 은 `fault_injection_event` 에서 자동 부여)
- 모델·추론: `model_registry`, `inference_result`, `pdm_alert`
- 빠른 데이터 생성: `python scripts/generate_pdm_data.py --minutes 30 --faults` (실시간보다 약 10~20배 빠름)
