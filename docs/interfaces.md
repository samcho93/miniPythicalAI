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

## 2. ERP → MES: 작업오더 전송

`POST /api/erp/plans/{id}/release` 가 내부적으로 호출합니다.

```
POST /api/mes/work-orders
{ "plan_no": "PP-000001", "item_code": "FG-BOX4", "target_qty": 10 }
→ 201 (신규) | 200 (같은 plan_no 가 이미 있으면 기존 작업오더 반환)
```

- 스키마: `factory_common.contracts.WorkOrderCreate`
- **멱등 키 = `plan_no`**. ERP 가 응답을 못 받고 재전송해도 작업오더는 1개입니다.
- MES 호출 실패 시 ERP 는 `502` 를 반환하고 계획은 `DRAFT` 로 남습니다(재전송 가능).

## 3. MES → ERP: 생산 입고

`POST /api/mes/results` 로 실적이 확정되면 MES 가 호출합니다.

```
POST /api/erp/inventory/production-receipts
{ "item_code": "FG-BOX4", "qty": 5, "lot_no": "CR-WO-000001-001",
  "work_order_no": "WO-000001", "work_order_completed": false }
→ 200 { "lot_no", "item_code", "qty", "qty_on_hand", "duplicate" }
```

- 스키마: `factory_common.contracts.ProductionReceipt`
- ERP 처리: 완제품 입고(RECEIPT) + BOM 자재 백플러시(ISSUE) + 생산계획 `produced_qty` 누적,
  `work_order_completed=true` 면 계획 `COMPLETED`
- **멱등 키 = `lot_no`**. 같은 LOT 재요청은 `duplicate=true` 로 응답하고 재고를 다시 올리지 않습니다.
- ERP 장애 시: MES 실적은 저장되고 `erp_synced=false` 로 남습니다.
  `GET /api/mes/results?erp_synced=false` 로 조회, `POST /api/mes/results/{id}/sync` 로 재전송합니다.
- 백플러시는 자재 재고가 음수가 되어도 막지 않습니다(생산은 이미 끝난 사실이므로). 자재 부족은 재고 조회로 확인합니다.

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

