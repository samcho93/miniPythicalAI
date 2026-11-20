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

## 6. 이후 단계에서 추가할 것

MQTT 토픽 페이로드(`factory/{line_id}/...`), line-api WebSocket 상태 메시지, pdm-api 계약.
