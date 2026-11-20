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

## 아직 없는 테이블 (해당 단계에서 마이그레이션 추가)

| 단계 | 테이블 |
|---|---|
| 6 | 하이퍼테이블: `plc_tag_log`, `robot_state`, `sensor_reading`, `vibration_window`, `vision_detection`, `vision_pdm_event`, `image_asset`, `fault_injection_event`, `feature_window` |
| 7 | `dataset_version`, `model_registry`, `inference_result`, `pdm_alert` |

TimescaleDB 전용 구문(하이퍼테이블·연속 집계·압축 정책)은 PostgreSQL 일 때만 실행되도록 작성할 예정입니다.
