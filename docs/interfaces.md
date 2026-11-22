# 서비스 인터페이스 정의

전체 REST 스키마는 각 서비스의 OpenAPI 문서가 기준입니다
(`/api/erp/docs`, `/api/mes/docs`). 이 문서는 **서비스 경계를 넘는 계약**과 공통 규칙만 다룹니다.

## 1. 공통 규칙

| 항목 | 규칙 |
|---|---|
| 요청자 | `X-Actor` 헤더(없으면 `anonymous`). 인증 방식 확정(CLAUDE.md 12장 9번) 전 임시 수단 |
| 감사 로그 | 모든 변경 API 는 `audit_log` 에 서비스·요청자·동작·대상·파라미터 기록 |
| 오류 | `404` 대상 없음 / `409` 상태·재고·중복 충돌 / `422` 입력 오류 / `502` 상대 서비스 실패 |
| 헬스체크 | `GET /health`(프로세스), `GET /health/ready`(DB 연결) |
| 수량 단위 | 완제품 = **박스**(공작물 4개입). 실적 1건 = 적재함 1개 |

## 2. ERP → MES: 생산오더 릴리스(다운로드)

ERP(L4)는 무엇을 · 얼마나 · 언제까지와 자재를, MES(L3)는 실행(작업지시 · 공정 · 설비 · 검사)을 맡습니다.

1. 생산계획서 「생산 시작」(`POST /api/erp/schedules/{id}/release`, 또는 `POST /api/erp/plans/{id}/release`)
   → 계획 줄마다 **생산오더**(`production_order`, `PRO-000001`, 상태 `CREATED`)와 BOM 스냅샷.
2. **자재 가용성(ATP)**: 소요 − (현재고 − 다른 릴리스 오더의 예약). 부족하면 `409`
   `{"detail": {"code": "MATERIAL_SHORTAGE", "atp": {...}, "message": ...}}` — 생산오더는 `CREATED` 로 남고,
   구매 발주 · 입고 뒤 다시 릴리스합니다. `{"allow_shortage": true}` 로 강제 릴리스(감사 기록).
3. 릴리스 → MES 로 다운로드, 생산오더 `RELEASED`(자재 예약 시작):

```
POST /api/mes/production-orders
{ "pro_no": "PRO-000001", "item_code": "FG-BOX4-RED", "qty": 20, "priority": 1,
  "due_date": "2026-11-23",
  "components": [{"item_code": "WP-RECT-RED", "qty_per": 4}, {"item_code": "PK-BOX", "qty_per": 1}],
  "splits": [{"key": "PP-000001", "qty": 20, "cell_no": 1, "seq": 0,
              "planned_start": "...", "planned_end": "..."}] }
→ 201 { "pro_no": "PRO-000001", "work_orders": ["WO-000001"] }
```

- 스키마: `factory_common.contracts.ProductionOrderDownload`. **멱등 키 = split.key**(작업지시 `plan_no`).
- MES 는 split 마다 작업지시를 만들고 라우팅(`routing`, 품목 패턴)으로 공정(`wo_operation`)을 전개합니다.
  작업장 = 공정 역할 × 배정 설비(`WC-PICK-01`). 작업지시 시작 → 공정 진행, 완료 → 공정 완료.
- 기존 `POST /api/mes/work-orders`(`WorkOrderCreate`)는 MES 단독 작업지시용으로 남아 있습니다(생산오더 없음).

## 3. MES → ERP: 실적 확인(자재 출고 · 완제품 입고)

적재함 LOT 실적(`POST /api/mes/results`)마다 MES 가 검사 계획으로 **검사 LOT**(`inspection_lot`)을 만들고
(적재함 박스 수 · 박스당 공작물 수 · 픽 실패율) ERP 로 실적을 확인합니다.

```
POST /api/erp/production-orders/confirmations
{ "pro_no": "PRO-000001", "wo_no": "WO-000001", "lot_no": "CR-...-0001",
  "yield_qty": 5, "scrap_qty": 0, "inspection": "ACCEPT", "final": false,
  "movements": [{"item_code": "WP-RECT-RED", "movement": "GI", "qty": 21},
                {"item_code": "PK-BOX", "movement": "GI", "qty": 5},
                {"item_code": "FG-BOX4-RED", "movement": "GR", "qty": 5}] }
→ 201 { "duplicate": false, "conf_no": "CF-000001", "order": {...} }
```

- 스키마: `factory_common.contracts.ProductionConfirmationIn`. **멱등 키 = `lot_no`**.
- 자재 출고(GI) = BOM × 박스(원자재는 픽 실패 폐기분 포함), 완제품 입고(GR) = 합격 박스.
  불합격(REJECT) LOT 은 입고하지 않고 `scrap_qty` 로, 라인은 그 LOT 을 출고하지 않습니다.
- ERP: 재고 이력(`ref_type=production_order`), 생산오더 `components[].issued` · `confirmed_qty` 누적,
  첫 확인에 `IN_PROCESS`, 목표 달성 시 **TECO**(남은 예약 해제, 계획 `COMPLETED`). `POST …/teco` · `…/close` 수동.
- ERP 장애 시 MES 실적은 `erp_synced=false` 로 남고 `POST /api/mes/results/{id}/sync` 로 재전송합니다.
- 생산오더가 없는 작업지시(MES 단독)는 예전처럼 `POST /api/erp/inventory/production-receipts`(백플러시)로 반영합니다.

## 3.1 기준정보 · 수요 파일 (예시: `docs/samples/`)

| 형식 | 가져오기 | 내용 |
|---|---|---|
| `minifactory.erp-master.v1` | `POST /api/erp/data/import {file_name, content, dry_run}` | items · boms · customers · suppliers · stock(mode=set: 실사 재고로 맞춤) · sales_orders(`customer_po` 기준 1회) |
| `minifactory.mes-master.v1` | `POST /api/mes/master/import` | work_centers(템플릿 × 설비) · routings(공정 · 표준 시간) · shift_calendar · inspection_plans |

- `dry_run=true`(기본)는 검증 · 미리 보기만, 오류가 있으면 적용하지 않습니다(422). 이력 `master_import`.
- 예시: `GET /api/erp/data/examples[/{key}]`(erp_master, erp_demand), `GET /api/mes/master/examples[/{key}]`(mes_master).
- 내보내기: `GET /api/erp/data/export?include=master|all`, `GET /api/mes/master/export`.
- MES 기준정보가 비어 있으면 시드가 `mes_master` 예시로 채웁니다.

## 4. 트랜잭션 규칙

서비스 간 HTTP 호출 동안에는 DB 트랜잭션을 열어 두지 않습니다(호출 전 커밋 → 호출 → 결과 반영).
두 서비스에 걸친 일관성은 위 멱등 키와 재전송으로 맞춥니다.

## 5. 상태 코드

| 대상 | 값 |
|---|---|
| 수주 | `OPEN` → `IN_PRODUCTION` → `PARTIALLY_SHIPPED` → `SHIPPED` |
| 생산계획 | `DRAFT` → `RELEASED` → `COMPLETED` |
| 출고 | `PENDING` → `CONFIRMED` |
| 작업오더 | `WAITING`(대기) → `RUNNING`(진행) → `COMPLETED`(완료) / `ABORTED`(중단) |
| LOT 유형 | `WORKPIECE`, `BOX`, `CRATE` |
| 재고 이력 | `RECEIPT`, `ISSUE`, `SHIPMENT`, `ADJUST` |

## 6. 웹 ↔ 백엔드 (라인·시뮬레이터·예지보전·대시보드)

`docs/web_api_contract.md` 와 스냅샷 예시 `docs/samples/line_snapshot.json` 이 기준입니다.
스냅샷 스키마 원본: `services/common/factory_common/twin.py`.

## 7. MQTT 토픽 (게이트웨이 → 레코더·라인 API)

규칙 `factory/{line_id}/{domain}/{entity}/{metric}`. `MQTT_URL` 이 없으면 같은 토픽을 프로세스 내부 버스로 주고받습니다.
모든 페이로드는 JSON, 시각 `ts` 는 ISO 8601(UTC).

| 토픽 | 주기 | 페이로드 |
|---|---|---|
| `factory/line1/line/snapshot` | 10 Hz | `{seq, ts}` (전체 스냅샷은 `GET /api/line/state`·WS) |
| `factory/line1/line/event` | 발생 시 | `{ts, type, equipment_code, message, ...}` type: `STATE`(+state, error_code, error_text), `BOX_FULL`(+box), `BOX_LOADED`(+box), `CRATE_SHIPPED`(+crate{lot_no, boxes[{lot_no, pieces[]}]}, defect_total), `COMMAND`, `ALARM`, `PDM`, `MES` |
| `factory/line1/plc/tag/{TAG}` | 변화 시 | `{ts, tag, value}` (LINE_STATE, ERROR_CODE, CNT_*, BOX_COUNT, CRATE_COUNT, CRATES_SHIPPED, PDM_LEVEL) |
| `factory/line1/sensor/{EQ}/{metric}` | 1 s | `{ts, equipment_code, metric, value, unit, cond{speed, running, work_order_no}}` |
| `factory/line1/sensor/{EQ}/vibration` | 2 s | `{ts, equipment_code, sample_rate_hz, wave_b64(float32 LE), cond}` |
| `factory/line1/robot/{UR3-01\|DELTA-01}/state` | 1 s | `{ts, equipment_code, state, safety, joints, tcp, currents, temps}` |
| `factory/line1/vision/pick/detection` | 트랙 확정 시 | `{ts, track_id, x, y, theta_deg, length, width, confidence, encoder, status}` |
| `factory/line1/vision/pdm/{belt\|pad}` | 10 s | `{ts, equipment_code, target, metrics{belt_offset_mm \| pad_contamination_pct}, jpeg_b64}` |
| `factory/line1/pdm/alert` | 알람 발생·상향 시 | `{id, equipment_code, level, message, evidence[]}` |

## 8. 라인 → MES/ERP 자동 보고 (`factory_app/mes_link.py`)

| 라인 이벤트 | 호출 |
|---|---|
| `CRATE_SHIPPED` | 진행 중 작업오더(없으면 대기 오더 자동 시작, 둘 다 없으면 보류·재시도) → `POST /api/mes/results`(적재함 LOT, 박스 LOT) → 공작물 LOT `POST /api/mes/lots`(parent=박스) → 미픽 불량 `POST /api/mes/quality`(MISSED_PICK) → 계획의 수주 라인으로 `POST /api/erp/shipments` + confirm |
| `STATE` | `POST /api/mes/equipment/{code}/state`, ERROR 진입 시 `POST /api/mes/alarms`, 해제 시 clear |
| PdM 알람 | `POST /api/mes/maintenance`(source=PDM_ALERT) → `POST /api/pdm/alerts/{id}/link` |

## 9. 하드웨어 어댑터 (`factory_edge/adapters/base.py`)

`PlcAdapter`, `DeltaRobotAdapter(pick/place/home/get_state)`, `UrAdapter(get_state/dashboard)`,
`SensorAdapter`, `CameraAdapter`, `PdmCameraAdapter`. sim 구현은 `adapters/sim.py`,
실제는 `adapters/mc.py`(MC 3E) · `adapters/real.py`(UR Dashboard/RTDE, OpenCV, 델타 스텁).

## 10. 무작위 유지보수 포인트 (`factory_app/maintenance_sim.py`, sim 전용)

- 설정 `config/line.yaml` `maintenance_sim`: 평균 간격(지수분포) · 최소 간격 · 첫 발생 시각 · 유형별 가중치 · 최종 강도 범위 · 진행 시간 범위.
- 발생 시 `fault_injection_event`(source=`scheduled`, `ramp_s`, `start_severity`) 기록 → 특징 창 라벨의 출처.
  시뮬레이터 강도는 `start_severity` → `severity` 로 `ramp_s` 동안 선형 증가(RUL 학습용 진행형 열화).
- MES 정비 오더가 `CLOSED` 되면 그 설비의 진행 중 열화를 끝내고 `resolved_by_mo_id` 기록(`resolve_on_maintenance`).
- `GET /sim/maintenance-plan` → `{enabled, config, next_in_s, active_fault_ids, generated}`.
  `POST /sim/faults` 는 `ramp_s` 를 받아 수동으로도 진행형 열화를 넣을 수 있음.

## 11. 예지보전 카메라 용도 (`factory_vision/pdm_vision.py` `PURPOSES`)

| 용도(`camera_b.purposes`) | 대상 설비 | 측정값(metrics 키 → 센서 · 특징) |
|---|---|---|
| `belt_tracking` | CONV-01 | `belt_offset_mm` → `belt_offset` / `belt_offset_abs` |
| `pad_inspection` | DELTA-01 | `pad_contamination_pct` → `pad_contamination` |
| `belt_wear` | CONV-01 | `belt_wear_pct` → `belt_wear` |
| `motor_thermal` | CONV-01 | `motor_hotspot_c` → `motor_hotspot` (열화상, 20~120 °C 선형) |

- 어댑터: `PdmCameraAdapter.grab(purpose) -> Image | None`. MQTT `factory/{line}/vision/pdm/{purpose}`.

## 12. LLM 정비 권고 (`factory_ai/llm.py`, `/api/pdm/llm/*`)

- 제공자 `LLM_PROVIDER`: `rules`(기본, 외부 호출 없음) / `anthropic`(Claude, 기본 모델 `claude-opus-5-5`, `LLM_MODEL` · `LLM_EFFORT`).
  새 제공자는 `Advisor` 프로토콜(`advise(ctx, prompt) -> AdviceResult`)만 구현하면 됩니다.
- `GET /api/pdm/llm/status`, `GET /api/pdm/llm/context?alert_id=|equipment_code=` (LLM 입력 JSON: 설비 · 알람 · 근거 · 최근 추론 · 최신 특징 · 운전조건 · 정비 이력, 학습 라벨 제외),
  `POST /api/pdm/llm/advice {alert_id?|equipment_code?}` (감사 로그), `GET /api/pdm/llm/advice?alert_id=`.
- 출력 형식 `MaintenanceAdvice`: summary, urgency(LOW/MEDIUM/HIGH), likely_causes[], recommended_actions[], checks_before_restart[], notes.
  Claude 는 구조화 출력(JSON 스키마)으로 받고, 실패 · 거절 시 규칙 기반 권고를 대신 저장합니다(status 로 구분).
- 불변 원칙 4: 권고만 하며 PLC 정지 · 감속 · 안전 회로에는 관여하지 않습니다.

## 13. AI 키 · 에이전트 (`factory_ai/keystore.py`, `factory_ai/llm_client.py`, `factory_app/ai.py`)

- 제공자 결정(`llm_client.resolve`): ① 화면에서 등록한 키 파일 → Claude ② `.env` `LLM_PROVIDER=anthropic` + `ANTHROPIC_API_KEY` → Claude
  ③ 그 밖 → 규칙 기반. `LLM_PROVIDER=rules` 를 명시하면 키가 있어도 규칙 기반(오프라인 실습).
  정비 권고 · 예지보전 분석 · ERP/MES 도우미 · AI 생산계획이 모두 같은 결정을 씁니다.
- 키 보관: PC 하나에 키 하나. `SECRETS_DIR`(기본 `data/`) `ai_key.bin`, Windows 는 DPAPI(현재 사용자)로 암호화, 그 밖 OS 는 소유자 전용 권한.
  API · 로그 · 감사 로그에는 가린 값(`sk-ant-api…AbCd`)만 남깁니다.
- 에이전트: Claude 도구 사용 루프(최대 8회, adaptive thinking). 도구는 자기 자신(peer)으로 HTTP 를 보내 서비스 경계를 유지합니다.
  채널별 도구: ERP(요약 · 수주 · 재고 · MRP · 계획서 · 작업지시 · 설비 상태), MES(작업지시 · 디스패치 · OEE · 알람/정비 · 설비 상태),
  PLAN(조회 + `create_schedule_draft` · `reallocate_schedule`). 키가 없거나 호출이 실패하면 규칙 기반 응답(키워드 조회, 계획 문장 해석).
- 대화는 `ai_conversation`(채널 · 메시지 · 사용 도구 · 만든 계획서 id), 진단은 `pdm_analysis`(입력 컨텍스트 · 결과 · 메모 · 토큰)에 남습니다.

## 14. 3D 조작반 · HMI · 그리퍼

- 조작반 버튼(기동 · 정지 · 리셋)은 3D 에서 클릭하면 확인 대화상자 → `POST /api/line/commands`(감사 로그). 로봇을 움직이는 조작은 없습니다.
- 비상정지 버튼(버섯형, 누르면 잠김): 시뮬레이션에서는 `/sim/io estop` 가상 입력을 끊고/복귀시킵니다. 해제 후 리셋 · 기동이 필요합니다.
  실장비 모드에서는 웹이 안전 회로를 대신할 수 없으므로 현장 버튼을 쓰도록 안내하고, 소프트웨어 정지 명령만 보낼 수 있습니다(불변 원칙 2).
- HMI 모니터: 상태 줄 + 카메라 A(검출) · B(예지보전) 2분할. 서버 모드는 선택한 설비만 `/api/line/cameras/{a|b}/snapshot` 을 0.7초마다 받고,
  목 모드 · 정적 데모는 합성 영상을 그립니다.
- UR 그리퍼: 2지 평행 그리퍼가 열린 트레이의 긴 벽 바깥을 집습니다. `UrState.gripper` = OPEN → CLOSING(파지 시간) → CLOSED(박스 들기)
  → OPENING(놓기) → OPEN. 실장비는 그리퍼 I/O 확정 전까지 `UNKNOWN`(화면은 `holding_box` 로 대신 표시).

