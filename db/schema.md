# DB 스키마

모델 정의가 기준입니다: `services/common/factory_common/models/`.
마이그레이션은 `db/migrations/versions/` (Alembic), 테스트가 모델과 마이그레이션의 일치·되돌리기를 검사합니다.

- 운영 대상 DB: PostgreSQL 16 + TimescaleDB. 로컬 개발·테스트: SQLite (동일 마이그레이션).
- 수량은 정수(개/박스), 시각은 timezone 포함, 상태 값은 문자열 코드(`factory_common/enums.py`).
- PK 는 모두 `id`(정수). 아래 표는 핵심 컬럼만 적습니다.

## 리비전 0001 — ERP · MES · 감사 로그

### ERP
| 테이블 | 핵심 컬럼 | 비고 |
|---|---|---|
| `item` | code(UQ), name, item_type, uom | RAW / PACKAGING / FINISHED |
| `bom` | parent_item_id→item, component_item_id→item, qty_per | (parent, component) UQ |
| `customer` | code(UQ), name | |
| `sales_order` | order_no(UQ), customer_id→customer, status, due_date | |
| `sales_order_line` | sales_order_id→sales_order, item_id→item, qty, shipped_qty | |
| `inventory` | item_id→item(UQ), qty_on_hand | 품목당 1행 |
| `inventory_txn` | item_id→item, txn_type, qty(±), ref_type, ref_no, ts | 생산 입고는 ref_no = LOT 번호 |
| `production_plan` | plan_no(UQ), sales_order_line_id→sales_order_line, item_id→item, planned_qty, produced_qty, status, work_order_no | |
| `shipment` | shipment_no(UQ), sales_order_id→sales_order, status, shipped_at | |
| `shipment_line` | shipment_id→shipment, sales_order_line_id→sales_order_line, item_id→item, qty, lot_no | lot_no = MES 적재함 LOT |

### MES
| 테이블 | 핵심 컬럼 | 비고 |
|---|---|---|
| `work_order` | wo_no(UQ), plan_no(UQ), item_id→item, target_qty, good_qty, defect_qty, status | plan_no = ERP 전송 멱등 키 |
| `production_result` | work_order_id→work_order, lot_id→lot, good_qty, defect_qty, erp_synced | 실적 1건 = 적재함 1개 |
| `lot` | lot_no(UQ), lot_type, item_id→item, work_order_id→work_order, qty | |
| `lot_genealogy` | parent_lot_id→lot, child_lot_id→lot | parent = 담는 쪽. (parent, child) UQ |
| `quality_record` | work_order_id, lot_id, defect_code, qty, detail(JSON), ts | |
| `equipment` | code(UQ), name, equipment_type, line_id, state | |
| `equipment_state_log` | equipment_id→equipment, state, reason, ts | |
| `alarm` | equipment_id→equipment, code, severity, message, raised_at, cleared_at | |
| `maintenance_order` | mo_no(UQ), equipment_id→equipment, status, source, description | source: MANUAL / PDM_ALERT |

### 공통
| 테이블 | 핵심 컬럼 |
|---|---|
| `audit_log` | ts, service, actor, action, target, params(JSON) |

외래키 컬럼과 상태·시각 조회 컬럼에는 인덱스가 있습니다.

## 추적 경로

`lot`(WORKPIECE) → `lot_genealogy` → `lot`(BOX) → `lot_genealogy` → `lot`(CRATE)
→ `shipment_line.lot_no` → `shipment` → `sales_order`

## 리비전 0002 — 현장·시계열 · AI 계층

모델: `factory_common/models/ts.py`, `factory_common/models/ai.py`.
시계열 테이블은 하이퍼테이블 제약 때문에 대리키 없이 `(ts, …)` 복합 기본키를 씁니다.

### 현장·시계열 (PostgreSQL 에서 하이퍼테이블, 1일 청크, 7일 후 압축, 삭제 정책 없음)
| 테이블 | 기본키 | 핵심 컬럼 |
|---|---|---|
| `plc_tag_log` | ts, tag | line_id, value (변화 시 기록) |
| `robot_state` | ts, equipment_id | state, safety, joints, tcp, currents, temps |
| `sensor_reading` | ts, equipment_id, metric | value, unit, cond_speed, cond_running, work_order_no |
| `vibration_window` | ts, equipment_id | sample_rate_hz, n_samples, rms, object_key(파형 .npy), cond_* |
| `vision_detection` | ts, track_id | equipment_id(CAM-A), x, y, theta_deg, length, width, confidence, encoder, status |
| `vision_pdm_event` | ts, equipment_id, target | metrics(JSON), image_asset_id→image_asset |
| `image_asset` | id | ts, equipment_id(CAM-B), target, object_key |

연속 집계: `sensor_reading_1m`(1분 avg/min/max/n).

### AI 계층
| 테이블 | 핵심 컬럼 |
|---|---|
| `fault_injection_event` | equipment_id, fault_type, severity(목표 강도), started_at, ended_at, source(manual/scheduled), ramp_s · start_severity(서서히 열화), resolved_by_mo_id→maintenance_order(정비로 해소) — **라벨의 출처** |
| `llm_advice` | equipment_id, alert_id→pdm_alert, provider(rules/anthropic), model, status(OK/ERROR/REFUSED), context(JSON 입력), prompt, advice(JSON 권고), raw_response, error, latency_ms, input/output_tokens, requested_by — 정비 권고 기록(재현 · 평가용) |
| `feature_window` | equipment_id, ts_start, ts_end, features(JSON), cond(JSON), label, fault_event_id→fault_injection_event, n_raw. (equipment_id, ts_start) UQ |
| `dataset_version` | name(UQ), start_ts, end_ts, equipment_codes, label_rule, n_windows, label_counts |
| `model_registry` | name+version(UQ), kind(anomaly/classifier), equipment_id, dataset_version_id→dataset_version, feature_names, metrics, threshold, artifact_key, status(CANDIDATE/PRODUCTION/ARCHIVED) |
| `inference_result` | (ts, equipment_id, model_id) PK, feature_window_id→feature_window, anomaly_score, level, predicted_fault, fault_probs, rul_hours(미사용) |
| `pdm_alert` | equipment_id, level, message, evidence, model_id, inference_ts, maintenance_order_id→maintenance_order, status(OPEN/ACK/CLOSED) |

### 데이터 경로 (단방향 추적)
`sensor_reading`·`vibration_window`·`vision_pdm_event` → `feature_window`(라벨 ← `fault_injection_event`)
→ `dataset_version`(기간·설비·라벨 규칙) → `model_registry` → `inference_result`(feature_window_id, model_id)
→ `pdm_alert`(model_id) → `maintenance_order`.

## 생산오더 · MES 기준정보 (0005)

| 테이블 | 의미 |
|---|---|
| `production_order` | ERP 생산오더: 계획 줄 → 목표 · 상태(CREATED/RELEASED/IN_PROCESS/TECO/CLOSED) · BOM 스냅샷(`components[]`: 소요 · 출고) · ATP 결과 · 작업지시 번호 |
| `production_confirmation` | MES 실적 확인(적재함 LOT, `lot_no` 유일): 합격 · 불합격 박스, 자재 이동(GI · GR · SCRAP), 검사 판정 |
| `master_import` | 기준정보 · 수요 파일 가져오기 이력(ERP/MES, 요약) |
| `work_center` | 작업장(설비 × 역할 FEED/VISION/PICK/LOAD/SHIP, 능력 박스/시간) |
| `routing` | 라우팅(품목 패턴 → 공정 op_no · 이름 · 역할 · 표준 시간) |
| `shift_calendar` | 근무 달력(근무일 · 근무조 · 휴식, 기본 1개) |
| `inspection_plan` | 검사 계획(품목 패턴 · 단위 CRATE · 항목 BOXES_PER_CRATE/PIECES_PER_BOX/DEFECT_RATE) |
| `wo_operation` | 작업지시 공정(작업장 · 상태 · 진행 수량) |
| `inspection_lot` | 검사 LOT(적재함 단위 측정값 · 판정 ACCEPT/REJECT) |

추가 컬럼: `work_order.pro_no · routing_code · components`, `sales_order.customer_po`.

