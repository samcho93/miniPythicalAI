# 웹 ↔ 백엔드 API 계약 (line · sim · pdm · dashboard)

ERP·MES 는 OpenAPI(`/api/erp/docs`, `/api/mes/docs`) 가 기준입니다. 이 문서는 나머지 API 의 계약입니다.
개발 시 백엔드는 **단일 프로세스 `factory_app` (포트 8000)** 로 모든 `/api/*`, `/sim/*` 를 제공합니다.
웹 개발 서버(Vite 5173)는 `/api`, `/sim` 을 8000 으로 프록시합니다(WebSocket 포함).

공통: 변경·명령 요청에는 `X-Actor: <이름>` 헤더를 붙입니다. 오류 본문은 `{"detail": "한국어 메시지"}`.

## 1. 라인 `/api/line`

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/line/state` | 최신 `LineSnapshot` (아래) |
| WS | `/api/line/ws?hz=10` | `LineSnapshot` JSON 을 초당 hz 회(1~30) 푸시. 연결 직후 1회 즉시 전송 |
| GET | `/api/line/config` | `config/line.yaml` 내용 그대로(JSON). 3D 배치·치수·용량 |
| POST | `/api/line/commands` | 상위 명령. 본문 `{"command": "start"\|"stop"\|"pause"\|"resume"\|"reset", "confirm": true}` → `202 {"accepted": true, "command": "...", "audit_id": 12}`. `confirm` 이 true 가 아니면 `400`, `X-Actor` 없으면 `401`, real 모드에서 안전 점검 미확인이면 `403` |
| GET | `/api/line/events?limit=50` | 최근 라인 이벤트 `[{ts, type, equipment_code, message}]` (최신순). type: `STATE`, `BOX_FULL`, `BOX_LOADED`, `CRATE_SHIPPED`, `ALARM`, `COMMAND`, `PDM`, `MES` |
| GET | `/api/line/cameras` | `[{id: "a"\|"b", name, equipment_code, stream_url, snapshot_url}]` |
| GET | `/api/line/cameras/{id}/stream` | MJPEG (`multipart/x-mixed-replace`). `<img src>` 로 바로 표시. 카메라 A 는 검출 오버레이 포함 |
| GET | `/api/line/cameras/{id}/snapshot` | JPEG 1장 |
| GET | `/api/line/sensors` | 최신 센서값 `[SensorValue]` (스냅샷의 `sensors` 와 동일) |
| GET | `/api/line/sensors/history?equipment_code=CONV-01&metric=vib_rms&minutes=10` | `[{ts, value}]` (오름차순) |

### LineSnapshot

기준 정의: `services/common/factory_common/twin.py`. 예시: `docs/samples/line_snapshot.json`.

- 길이 m, 관절각 rad, `theta_deg` 는 도(공작물 긴 변과 +X 축의 각, −90~90).
- `line.state`: `IDLE` `READY` `RUNNING` `PAUSED` `ERROR`. `line.error_text` 는 한국어.
- `workpieces`: 비전이 검출한 뒤 엔코더로 추적 중인 벨트 위 공작물만 포함(카메라 이전 구간은 없음). `TARGETED` = 다음 픽 대상.
- `delta.{x,y,z}`: 엔드이펙터 중심 월드 좌표. `holding_id` 가 있으면 공작물을 들고 있음(`holding_theta_deg` 로 표시).
- `box.station_state`: `ARRIVING`/`LEAVING` 동안 `station_x` 가 이동. `station_count` 만큼 슬롯을 채워 표시. `ur_pick_present` 면 UR 픽 위치에 만재 박스 표시.
- `ur.joints`: UR 표준 DH 기준 6축. `holding_box` 면 TCP 에 박스를 붙여 표시.
- `crate.count` 만큼 박스 적층, `SHIPPING` 동안 `crate.x` 가 `ship_to` 쪽으로 이동.
- `sensors[].metric`: CONV-01 `vib_rms`(g) `current`(A) `temp`(°C) `belt_offset`(mm) / DELTA-01 `current` `temp` `vacuum`(kPa) `pick_fail_rate`(%) `pad_contamination`(%) / AIR-01 `pressure`(MPa) / UR3-01 `current_max`(A) `temp_max`(°C)
- `pdm.equipment_levels`: `{설비코드: NORMAL|WARNING|CRITICAL}`, `pdm.alerts`: 열린 알람 요약.

## 2. 시뮬레이터 `/sim` (HW_MODE=sim 에서만 존재, real 에서는 404)

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/sim/faults` | `[{id, equipment_code, fault_type, severity, started_at, ended_at}]` 최신순(최대 50) |
| POST | `/sim/faults` | `{"fault_type": ..., "severity": 0.0~1.0, "duration_s": null\|초}` → 201 이벤트. fault_type: `imbalance` `bearing` `belt` (CONV-01), `vacuum_leak` `pad_contamination` (DELTA-01) |
| DELETE | `/sim/faults/{id}` | 고장 종료 → 200 이벤트 |
| GET | `/sim/io` | `{"estop": true, "door": true, "air": true, "ur_protective": false}` (가상 스위치 상태, true = 정상) |
| POST | `/sim/io` | `{"signal": "estop"\|"door"\|"air"\|"ur_protective", "value": bool, "cell": n}` 가상 하드웨어 스위치 조작(실습용, 감사 로그). 3D 조작반의 비상정지 버튼도 이 입력을 바꿈 |
| POST | `/sim/faults/random` | `{"cell": n\|null, "target": "CONV"\|"DELTA"\|null, "blind": true, "window_s": [5, 120]}` → 202 `{request_id, blind, cell\|null, message}`. 유형 · 강도 · 진행 속도 · 발생 시각은 서버가 시드 없는 난수(`SystemRandom`)로 정함 |
| GET | `/sim/faults/pending` | `{"count": n}` 예약 대기 수(설비 · 내용 비공개) |
| POST | `/sim/faults/{id}/reveal` | 블라인드 고장 내용 공개(감사 로그). 블라인드 고장은 해소 · 공개 전까지 `fault_type`/`severity`/`ramp_s` 가 null |

## 3. 예지보전 `/api/pdm`

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/pdm/health` | `[{equipment_code, name, level, health (0~1), anomaly_score, model: "anomaly-CONV-01 v2"\|null, ts}]` |
| GET | `/api/pdm/alerts?status=OPEN` | `[{id, equipment_code, level, message, evidence: [{feature, value, z}], status: OPEN\|ACK\|CLOSED, created_at, maintenance_order_no}]` |
| POST | `/api/pdm/alerts/{id}/ack` | 알람 확인 → 알람 객체 |
| POST | `/api/pdm/alerts/{id}/close` | 알람 종료 → `{id, status}` |
| POST | `/api/pdm/alerts/{id}/link` | 정비 오더 연결 `{"maintenance_order_no": "MO-000001"}` (게이트웨이 자동 연동용) |
| GET | `/api/pdm/inference?equipment_code=CONV-01&minutes=30` | `[{ts, anomaly_score, level, predicted_fault, fault_probs}]` (오름차순). anomaly_score ≥ 1 이 임계 초과 |
| GET | `/api/pdm/features?equipment_code=CONV-01&limit=100` | `[{id, ts_start, ts_end, label, features: {...}, cond: {...}}]` 최신순. label: `normal`, 고장 유형, `recovery`(고장 종료 후 90초, 학습 제외). features 가 비어 있으면 평가 제외 구간(`cond.skip_reason`) |
| GET | `/api/pdm/datasets` · POST | 목록 / 생성 `{"name": "...", "minutes": 60}` → `{id, name, start_ts, end_ts, n_windows, label_counts}` |
| GET | `/api/pdm/models` | `[{id, name, version, kind: anomaly\|classifier, equipment_code, status: CANDIDATE\|PRODUCTION\|ARCHIVED, metrics, threshold, created_at}]` |
| POST | `/api/pdm/models/train` | `{"dataset_version_id": 1}` → 설비별 모델 학습·등록, `[모델]` 반환(수 초 소요) |
| POST | `/api/pdm/models/{id}/promote` | 운영 모델로 지정 |

### 예지보전 DB · AI 분석 (`pdm_api/explorer.py`)

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/pdm/overview?days=7&cell=` | 날짜 × 설비 요약 `days[{date, equipment_code, windows, scored, score_mean, score_max, over, alerts, faults, maintenance, labels}]`, `trend{code: [{ts, score}]}` |
| GET | `/api/pdm/db/tables` | 테이블별 단계(원시 → 특징 → 라벨 → 데이터셋 → 모델 → 추론 → 알람 → 조치) · 행 수 · 기간 |
| GET | `/api/pdm/db/{table}?equipment_code=&frm=&to=&limit=` | 행 보기(최대 500) |
| GET | `/api/pdm/export/features.csv?equipment_code=&frm=&to=` | 학습용 표(시각 · 설비 · 운전조건 · 특징 · label · fault_event_id), UTF-8 BOM |
| POST | `/api/pdm/analysis` | `{"hours": 24, "cell": n\|null, "equipment_code": null, "note": null}` → 진단 기록(`PdmDiagnosis`: summary, overall NORMAL/WATCH/WARNING/CRITICAL, findings[], healthy[], data_notes, next_steps[]). 입력에 고장 라벨 없음 |
| GET | `/api/pdm/analysis` · `/{id}` | 기록 목록 / 상세(입력 컨텍스트 포함) |
| PATCH | `/api/pdm/analysis/{id}` | `{"note": "..."}` 점검 메모 기록 |

## 4. AI 에이전트 `/api/ai` (`factory_app/ai.py`)

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/ai/status` | `{provider: anthropic\|rules, model, source: file\|env\|null, key_registered, key_masked, encryption}` — 원문 키는 절대 돌려주지 않음 |
| POST | `/api/ai/key` | `{"content": "<키 파일 내용>", "label": "파일명"}` 키 한 줄 / `ANTHROPIC_API_KEY=…` / `{"api_key": "…"}`. 이 PC 에 하나, Windows DPAPI 암호화(`data/ai_key.bin`, 커밋 금지) |
| DELETE | `/api/ai/key` | 키 삭제 |
| POST | `/api/ai/chat` | `{"channel": "ERP"\|"MES"\|"PLAN", "message": "...", "conversation_id": n\|null}` → `{conversation_id, reply, provider, tools[], schedule\|null}`. 도구로 ERP · MES · 라인 API 조회. 쓰기 도구는 PLAN 의 계획서 초안 작성 · 배정 재계산뿐(확정 · 생산 시작은 사람) |
| GET | `/api/ai/conversations?channel=` · `/{id}` · DELETE | 대화 기록(`ai_conversation`) |

## 5. 대시보드

`GET /api/dashboard/summary` →

```json
{
  "ts": "2026-11-21T02:00:00Z",
  "line": {"state": "RUNNING", "hw_mode": "sim", "error_text": ""},
  "kpi": {"oee": 0.71, "availability": 0.92, "performance": 0.79, "quality": 0.98,
          "produced_boxes": 35, "planned_boxes": 50, "defect_rate": 0.02, "window_hours": 8},
  "hourly": [{"bucket": "2026-11-21T01:00:00Z", "good": 12, "defect": 1}],
  "work_orders": {"waiting": 1, "running": 1, "completed": 3, "aborted": 0},
  "logistics": {"box_count": 2, "box_capacity": 4, "crate_count": 3, "crate_capacity": 5,
                "crates_shipped": 4, "shipments_pending": 0, "shipments_confirmed": 4},
  "equipment": [{"code": "CONV-01", "name": "공급 컨베이어", "state": "RUNNING",
                 "health": 0.93, "pdm_level": "NORMAL"}],
  "alerts": [{"id": 1, "equipment_code": "CONV-01", "level": "WARNING", "message": "...",
              "created_at": "...", "maintenance_order_no": "MO-000001", "status": "OPEN"}]
}
```

- `hourly`: `?bucket_min=60`(기본) 단위 최근 12개 구간. good = 양품 박스 수, defect = 불량 공작물 수.
- OEE 상세는 `GET /api/mes/oee?hours=8` → `{availability, performance, quality, oee, run_seconds, planned_seconds, good_pieces, defect_pieces, window_hours}`.
