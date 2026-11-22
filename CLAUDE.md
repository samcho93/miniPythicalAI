# CLAUDE.md — 스마트 미니팩토리 통합 플랫폼

웹 기반 **ERP · MES · 미니공장 라인 · 대시보드** 4개 화면과, 이를 연결하는 미니공장(MELSEC PLC + UR3 + 소형 Delta 로봇 + 비전)을 구축하는 프로젝트입니다. 교육·실습용이며, **하드웨어가 없어도 시뮬레이터로 전체 흐름이 돌아가야 합니다.**

이 문서는 Claude Code가 작업 전에 읽는 기준 문서입니다. 모호한 항목은 임의로 정하지 말고 `## 12. 결정 필요 항목`을 확인한 뒤 사용자에게 질문하세요.

---

## 1. 목표와 범위

### 1.1 4개 화면 (각각 독립 웹페이지 + 4분할 통합 화면)
| 경로 | 화면 | 핵심 내용 |
|---|---|---|
| `/dashboard` | 대시보드 | 생산 현황, OEE, 설비 상태, 예지보전 알람, 출고 현황 |
| `/erp` | ERP | 품목·BOM, 수주, 재고, 생산계획, 출고 관리 |
| `/mes` | MES | 작업지시, 실적, LOT 추적, 품질, 설비·알람, 정비 |
| `/line` | 미니공장 라인 | **3D 디지털트윈 전용**(컨베이어·델타·UR3·박스·적재함, 2D 화면 없음), PLC 상태, 카메라 영상, 센서 |
| `/pdm` | 예지보전 | 날짜 × 설비 보전 대시보드, DB 탐색 · 학습용 CSV, AI 로 분석하기(기록) |
| `/fault-sim` | 가상 고장 | 설비별 무작위(블라인드) 고장 · 가상 스위치 · 이력(sim 전용) |
| `/ai-plan` | AI 생산계획 | 챗봇 → 계획서 초안 · 설비 배정 → 사람이 확정 · 생산 시작 |
| `/site` | 현장 2분할 | 대시보드 + 공장 라인 (좌우/위아래 · 크기 · 자리 바꾸기 · 크게 보기) |
| `/ops` | 운영 2분할 | ERP + MES (같은 조작) |

- 각 화면은 **단독으로 열어도 완전히 동작**해야 합니다. 메뉴는 현장(대시보드 · 공장 라인)과 운영(ERP · MES)으로 나눕니다.
- 2분할은 각 페이지를 `?embed=1`로 iframe에 넣어 구성합니다(embed 모드는 내비게이션·헤더 숨김). 4분할(`/all`)은 없앴고
  `/all` 은 `/site` 로 안내합니다. 새 기능은 개별 페이지에 먼저 만들면 2분할에도 그대로 반영됩니다.

### 1.2 미니공장 공정
```
[무작위 정렬 공작물(직사각형) 공급] → 컨베이어
   → [카메라: 공작물 검출 (위치 x,y / 각도 θ)]
   → [델타 로봇: 컨베이어 트래킹 픽]
   → [포장박스에 4개씩 나란히 정렬 적재]
   → [UR3: 가득 찬 포장박스를 적재함에 적재]
   → [적재함 일정 수량 도달 → 출고]
```
- 박스당 공작물 수 = **4** (설정값 `BOX_CAPACITY`)
- 적재함당 박스 수 = 설정값 `CRATE_CAPACITY` (기본 5, 사용자 확인 필요)
- 출고 완료 시 MES 실적 확정 → ERP 출고·재고 반영 → 대시보드 갱신

### 1.3 데이터·AI
- 예지보전용 **센서 + 비전**을 추가하고, 모든 데이터를 별도 저장소에 저장합니다.
- 저장 데이터는 **AI 학습·추론에 바로 쓸 수 있는 DB 구조**(원시 → 특징 → 라벨 → 모델 → 추론 결과)로 구성합니다.

### 1.4 하드웨어
- **PLC**: 미쓰비시 MELSEC (기종 미정 → 12장). 래더 프로그램은 GX Works3에서 작성하며, Claude Code는 **설계 명세와 ST/라벨 파일을 생성**합니다.
- **UR3**: 티치 팬던트(물리)로 티칭. 웹에서는 상태 모니터링과 제한된 원격 명령만 제공.
- **소형 Delta 로봇**: 컨베이어 트래킹 픽앤플레이스. 제어기 인터페이스 미정 → 어댑터로 추상화.
- **카메라 2종**: ① 공작물 검출용(피킹) ② 예지보전용 비전. 웹의 `/line`에 별도 영상으로 표시.

---

## 2. 불변 원칙 (반드시 지킬 것)

1. **기본 모드는 시뮬레이션** (`HW_MODE=sim`). 실제 하드웨어 명령은 `HW_MODE=real`에서만, 그리고 아래 안전 규칙을 지킬 때만 보냅니다.
2. **안전은 하드웨어가 책임집니다.** 비상정지·안전펜스·인터락은 하드와이어(PLC 안전 회로)이며, 웹·AI는 이를 우회하거나 해제할 수 없습니다.
3. **웹에서 로봇을 직접 조깅(수동 이동)하는 기능을 만들지 않습니다.** 티칭·조깅은 UR 팬던트에서만 합니다. 웹은 시작/정지/일시정지/리셋 같은 **상위 명령**만 보내며, 모든 명령은 확인 단계와 감사 로그를 거칩니다. **3D 화면은 시각화 전용**이며, 3D 모델을 클릭·드래그해 실제 로봇을 움직이는 기능은 만들지 않습니다.
4. **AI는 권고만 합니다.** 이상 점수·알람 생성까지만 하고, 정지·감속 결정은 PLC 로직이 최종 판단합니다.
5. **시크릿을 커밋하지 않습니다.** 접속 정보는 `.env`(커밋 금지)와 `.env.example`로만 관리합니다.
6. **PLC 디바이스 맵이 단일 진실 원천**입니다. 주소를 코드 곳곳에 하드코딩하지 말고 `config/plc_map.yaml`만 참조합니다.
7. **PLC·로봇 코드를 실제 장비에서 검증된 것처럼 말하지 않습니다.** 시뮬레이션에서만 확인한 항목은 문서와 최종 보고에 "시뮬레이션 검증"으로 표기합니다.

---

## 3. 시스템 아키텍처

```
[Web UI: React]  ← REST/WebSocket →  [API 서비스들(FastAPI)]
   /dashboard /erp /mes /line /all        ├ erp-api     (품목·BOM·수주·재고·출고)
                                          ├ mes-api     (작업지시·실적·LOT·품질·설비·정비)
                                          ├ line-api    (라인 상태·명령·영상 프록시)
                                          └ pdm-api     (센서·특징·모델·추론·알람)
                                                │
                    ┌───────────────────────────┴────────────────────────┐
              [edge-gateway]                                      [vision-service]
          PLC(MC프로토콜)·UR(RTDE)·Delta·센서 수집          카메라 A 검출 / 카메라 B 예지보전 비전
                    │                                                      │
              [MQTT 브로커] ─────────────── 이벤트·텔레메트리 ─────────────┘
                    │
   [PostgreSQL + TimescaleDB]   [MinIO(이미지·모델 파일)]   [ai-service: 학습·추론]
```

### 3.1 기술 스택 (기본값, 변경 시 사용자 확인)
| 영역 | 선택 |
|---|---|
| 백엔드 | Python 3.11+, FastAPI, SQLAlchemy 2.x, Alembic, Pydantic v2 |
| 프런트엔드 | React + TypeScript(strict) + Vite, React Router, TanStack Query, Chart.js 또는 Recharts |
| 실시간 | WebSocket (서버 → 브라우저), MQTT (게이트웨이 ↔ 서비스) |
| DB | PostgreSQL 16 + TimescaleDB (관계형 + 시계열) |
| 객체 저장 | MinIO (이미지, 모델 아티팩트) |
| 메시지 | Mosquitto |
| 비전 | OpenCV (기본), 필요 시 ONNX Runtime/YOLO-OBB |
| 3D | Three.js + @react-three/fiber + drei, GLB(glTF) 모델, URDF 로더(UR3) |
| AI | scikit-learn, PyTorch, ONNX 내보내기 |
| 통신 | PLC: MC 프로토콜(3E 프레임, `pymcprotocol` 또는 자체 클라이언트), UR: RTDE + Dashboard Server |
| 배포 | Docker Compose (개발·실습 환경 한 번에 기동) |

### 3.2 디렉터리 구조 (생성 목표)
```
.
├─ CLAUDE.md
├─ docker-compose.yml, .env.example, Makefile
├─ config/
│   ├─ plc_map.yaml            # PLC 디바이스 맵 (단일 진실 원천)
│   ├─ line.yaml               # BOX_CAPACITY, CRATE_CAPACITY, 속도 등
│   └─ calibration/            # 카메라↔컨베이어↔델타 보정값
├─ services/
│   ├─ common/                 # factory_common: 설정, DB 모델, 서비스 간 계약(공용 라이브러리)
│   ├─ erp-api/  mes-api/  line-api/  pdm-api/
│   ├─ edge-gateway/           # adapters/{plc,ur,delta,sensors}.py + sim 구현
│   ├─ vision-service/         # pick_detector, pdm_vision, calibration
│   ├─ ai-service/             # features, train, infer, registry
│   ├─ simulator/              # 공장 시뮬레이터 (PLC·로봇·카메라·센서·고장 주입)
│   └─ app/                    # 통합 백엔드 factory_app (런타임·레코더·MES 연동·대시보드, 14장 참고)
├─ web/                        # React 앱 (pages/dashboard,erp,mes,line,all), src/twin/(3D 디지털트윈), public/models/(GLB·URDF)
├─ db/                         # migrations, seed, 스키마 문서
├─ plc/                        # 래더 설계 명세, ST 코드, 라벨/코멘트 CSV, I/O 목록
├─ robots/                     # UR 프로그램 설계(URScript 예시), 델타 동작 명세
├─ docs/                       # 인터페이스 정의, 보정 절차, 결선도, 실습 시나리오
└─ tests/                      # 단위·통합·e2e(시뮬레이터 기반)
```

---

## 4. 미니공장 라인 상세

### 4.1 라인 시퀀스 (PLC 상태기계, 명세 기준)
- **라인 상태**: `IDLE → READY → RUNNING ⇄ PAUSED`, 임의 상태에서 `ERROR`(리셋 후 READY)
- **박스 상태**: `EMPTY → FILLING(0~4) → FULL → UR_PICK_REQUESTED → UR_LOADING → DONE`
- **적재함 상태**: `EMPTY → LOADING(n/CRATE_CAPACITY) → FULL → SHIPPING → SHIPPED`
- 진행 순서: 공급 → 검출 → 큐 적재 → 트래킹 픽 → 박스 배치(4개 정렬) → 박스 만재 시 UR 요청 → UR 적재 완료 응답 → 적재함 수량 갱신 → 만재 시 출고

### 4.2 비전 (카메라 A: 공작물 검출)
- 입력: 컨베이어 상부 카메라 영상, 무작위 위치·각도의 직사각형 공작물
- 처리: 이진화/윤곽 → `minAreaRect`로 `(x, y, θ, 크기, 신뢰도)` 산출, 겹침·미검출·크기 이상은 불량/제외 처리
- 출력: `(x, y, θ, 타임스탬프, 엔코더 카운트)` → 픽 큐(PLC 또는 게이트웨이)
- **컨베이어 트래킹**: 검출 시점의 엔코더 값과 현재 값의 차이로 픽 위치를 보정
- 보정: 카메라 → 컨베이어 좌표 → 델타 좌표 변환을 `config/calibration/`에 저장하고, 절차를 `docs/calibration.md`에 문서화
- 영상: MJPEG/WebRTC로 `/line`에 표시, 검출 결과 오버레이(박스, 각도, ID)

### 4.3 델타 로봇
- 어댑터 인터페이스 `DeltaRobotAdapter`: `pick(x,y,θ,t)`, `place(slot_index)`, `home()`, `get_state()`
- 박스 내 배치 슬롯 4개를 나란히 정렬(슬롯 좌표는 `line.yaml`)
- 제어기 연결 방식이 확정되기 전에는 `SimDeltaRobot`으로 구현하고 실제 어댑터는 스텁으로 둡니다.

### 4.4 UR3
- 역할: 만재 박스를 적재함에 적재
- 프로그램은 **팬던트에서 티칭**하고, 저장소에는 `robots/ur/`에 동작 명세와 URScript 예시만 둡니다.
- 모니터링: RTDE로 관절 위치·속도·전류·온도, 안전 상태, 프로그램 상태 수집
- 상위 명령: Dashboard Server로 프로그램 로드/시작/일시정지/정지 (확인 단계 필수)
- PLC와의 핸드셰이크: `UR_PICK_REQ → UR_BUSY → UR_DONE` (통신 방식은 12장에서 결정)

### 4.4.1 UR 팬던트·PLC 프로그래밍 환경
- UR 티치 팬던트: 물리 장비로 사용. 웹에는 **"가상 팬던트" 읽기 전용 상태 패널**만 제공(현재 프로그램, 관절값, 안전 상태).
- PLC 프로그래밍: GX Works3 PC를 실습 환경에 포함. 저장소의 `plc/`에는 다음을 생성합니다.
  - `io_list.csv`, 라벨/코멘트 CSV(GX Works3 가져오기용)
  - 시퀀스별 **래더 설계 명세**(접점·코일 단위 로직 설명, 인터락 조건)
  - 가능한 부분은 **ST(구조화 텍스트) 코드**
  - 래더 도면 자체의 최종 작성·다운로드는 사람이 GX Works3에서 수행

### 4.5 PLC 디바이스 맵 (초안 — 실제 배선·기종에 맞춰 `config/plc_map.yaml`에서 확정)
| 구분 | 주소 | 내용 |
|---|---|---|
| X | X0 | 비상정지 상태(NC) |
| X | X1/X2/X3 | 기동 / 정지 / 리셋 PB |
| X | X4 | 자동/수동 선택 |
| X | X5 | 공급 감지 센서 |
| X | X6 | 포장박스 도착 센서 |
| X | X10 | 적재함 만재 감지 |
| X | X11/X12 | UR 실행 중 / UR 보호정지 |
| X | X13 | 에어압 스위치 |
| X | X14 | 안전펜스·도어 인터락 |
| Y | Y0/Y1 | 공급 컨베이어 / 박스 컨베이어 RUN |
| Y | Y2/Y3 | 델타 진공 ON / 파괴(blow-off) |
| Y | Y4 | UR 시작 신호 |
| Y | Y5 | 출고 구동 |
| Y | Y6/Y7/Y10 | 스택라이트 녹/황/적 |
| Y | Y11, Y12 | 부저, 카메라 조명 |
| M | M0/M1/M2 | 자동운전 중 / 일시정지 / 이상 |
| M | M10/M11 | UR 적재 요청 / 적재 완료 |
| M | M20 | 출고 요청 |
| D | D100/D101 | 라인 상태 코드 / 에러 코드 |
| D | D110~D115 | 투입·양품·불량 카운트, 박스 내 수량(0~4), 적재함 박스 수, 적재함 목표 |
| D | D200~D299 | 비전 픽 큐(FIFO, 항목당 x,y,θ,타입,엔코더) |
| D | D300~D349 | 센서값(진동 RMS, 전류, 온도, 압력 등, 스케일 정의는 yaml) |

- 고속 신호(엔코더, 진동 파형)는 PLC 레지스터로 FFT하지 않습니다. 진동 파형은 DAQ/엣지가 별도 수집하고 PLC에는 요약값만 전달합니다.

---

### 4.6 3D 디지털트윈 (`/line`의 유일한 시각화 방식)

`/line`은 2D 화면 없이 **3D로만** 구성합니다(대시보드·ERP·MES의 표·차트는 일반 2D UI). 3D는 실제(또는 시뮬레이션) 상태를 보여주는 **읽기 전용 시각화**입니다.

**장면 구성**
- Three.js + react-three-fiber. 객체: 컨베이어, 델타 로봇, UR3, 포장박스, 적재함, 출고부, 카메라 A/B 위치, 센서 마커
- 모델 소스: 사용자 제공 CAD가 있으면 GLB로 변환해 사용. 없으면 UR3는 공개 URDF/메시, 델타·컨베이어·박스는 프리미티브(육면체·원통)로 임시 제작. `public/models/`의 파일만 교체하면 되도록 모델 경로를 `config/line.yaml`에서 지정
- 단위는 미터, 월드 원점·장비 배치는 `config/line.yaml`에 정의하며, 비전 보정(`config/calibration/`)과 **같은 좌표계**를 사용

**데이터 바인딩 (WebSocket 상태 → 장면)**
| 대상 | 입력 | 표현 |
|---|---|---|
| UR3 | RTDE 관절각 6개, 프로그램·안전 상태 | URDF 관절 구동, 안전 상태 색·아이콘 |
| 델타 | 엔드이펙터 (x,y,z) 또는 3축 값 → 역기구학으로 암 각도 계산 | 암·플랫폼 움직임, 진공 ON 표시 |
| 컨베이어 | 엔코더·속도 | 벨트 이동 표현 |
| 공작물 | 비전 검출 `(x,y,θ,ID)` + 엔코더 | 직사각형 메시, 픽 대상 하이라이트 |
| 포장박스·적재함 | 박스 내 수량(0~4), 적재함 박스 수 | 슬롯 4개 채움, 적재함 적층, 만재 표시 |
| 센서 | 진동·전류·온도·압력 | 장비 위 마커와 값 라벨, 이상 시 색 변화(아이콘 병행) |
| 예지보전 | `pdm_alert` | 해당 장비 하이라이트와 알람 말풍선 |

**상호작용 (읽기 전용)**
- 궤도 카메라, 프리셋 시점(전체 / 델타 셀 / UR 셀 / 적재·출고)
- 장비 클릭 → 상세 패널(상태·센서·알람·최근 이력)
- 카메라 A(검출 오버레이)·B(예지보전) 영상은 3D 장면의 카메라 위치와 연결된 영상 패널(PiP)로 표시
- (선택) 최근 N분 되감기 재생

**성능·품질 요구**
- 일반 사무용 PC·노트북 내장 GPU에서 30fps 이상. 장면 삼각형 예산(기본 20만 이하), 공작물은 인스턴싱, 그림자 단순화, 탭 비활성 시 렌더 루프 중지
- 서버 상태(10~30Hz)는 클라이언트에서 보간해 부드럽게 표시하고, 타임스탬프 지연을 화면에 표시
- `/all` 4분할 셀에서도 동작해야 하며, `?quality=low`로 해상도·프레임·효과를 낮추는 모드를 제공
- WebGL 미지원 환경에서는 안내 문구와 상태 텍스트 패널(수치 표)로 대체 표시(2D 화면을 별도 개발하지는 않음)

**검증**: 시뮬레이션 e2e 시나리오(공급→박스 4개→UR 적재→출고)가 3D 장면 상태에 올바르게 반영되는지 씬 상태 기반 테스트와 Playwright 스크린샷으로 확인하고, 렌더 성능 측정 스크립트를 제공합니다.

---

## 5. 예지보전 (센서 + 비전)

### 5.1 센서 (후보, 사양은 12장에서 확정)
| 대상 | 센서 | 용도 |
|---|---|---|
| 컨베이어 모터 | 진동(가속도계), 전류(CT), 온도 | 베어링·벨트 이상 |
| 델타 로봇 | 모터 전류/온도, 진동, 진공압 | 감속기·흡착 이상, 진공 누설 |
| UR3 | RTDE 관절 전류·온도·토크 | 관절·감속기 상태 |
| 공압/진공 | 압력 센서 | 에어 누설, 흡착 불량 |
| 환경 | 온·습도 (선택) | 보정 변수 |

### 5.2 예지보전 비전 (카메라 B, 후보)
- 컨베이어 벨트 **사행·마모** 감시
- 델타 **흡착 패드** 상태(오염·마모·변형) 주기 촬영
- (선택) 열화상으로 모터·구동부 과열 감시
- 정기 촬영 + 이상 이벤트 시 촬영. 이미지는 MinIO에, 메타데이터는 DB에 저장.

### 5.3 수집·저장 원칙
- 원시 데이터는 **삭제하지 않는 장기 저장**(보존 정책은 TimescaleDB 압축 정책으로 관리)
- 센서 샘플링: 상태값 1~10Hz, 진동 파형은 윈도우 단위(예: 1초 윈도우, kHz급) 저장
- 모든 레코드에 `line_id`, `equipment_id`, `ts`, 운전조건(속도·부하·작업지시)을 함께 저장해 학습 시 조건 보정이 가능하게 합니다.

---

## 6. 데이터베이스 설계 (AI 사용 전제)

PostgreSQL + TimescaleDB. 마이그레이션은 Alembic으로 관리하며 테이블은 아래 의미를 따릅니다(상세 컬럼은 `db/schema.md`에 문서화).

### 6.1 ERP
`item`, `bom`, `customer`, `sales_order`, `sales_order_line`, `inventory`, `inventory_txn`, `production_plan`, `shipment`, `shipment_line`

### 6.2 MES
`work_order`(상태: 대기/진행/완료/중단), `production_result`(수량·시간·LOT), `lot`, `lot_genealogy`(공작물→박스→적재함→출고 추적), `quality_record`(불량 코드·검사값), `equipment`, `equipment_state_log`, `alarm`, `maintenance_order`

### 6.3 현장·시계열 (하이퍼테이블)
`plc_tag_log`, `robot_state`(UR/델타), `sensor_reading`, `vibration_window`(파형 메타 + 객체 저장 키), `vision_detection`(피킹 검출 결과), `vision_pdm_event`, `image_asset`(MinIO 키, 촬영 시각, 대상)

### 6.4 AI 계층
| 테이블 | 목적 |
|---|---|
| `fault_injection_event` | 고장 주입 이력(시작/종료, 유형, 강도) — **라벨의 출처** |
| `feature_window` | 윈도우별 특징(RMS, 첨도, 대역 에너지, 전류 통계, 운전조건) |
| `dataset_version` | 학습 데이터 스냅샷 정의(기간, 설비, 라벨 규칙) |
| `model_registry` | 모델 이름·버전·지표·아티팩트 경로·상태(후보/운영) |
| `inference_result` | 시점별 이상 점수, 고장 유형 확률, RUL 추정, 모델 버전 |
| `pdm_alert` | 알람(수준, 근거 특징, 연결된 `maintenance_order`) |

### 6.5 설계 규칙
- 시계열 테이블은 `ts` + `equipment_id` 기준 하이퍼테이블, 필요한 집계는 연속 집계(continuous aggregate)로 제공
- 모든 외래키·인덱스를 명시하고, 시드 데이터(`db/seed`)로 데모 가능한 상태를 만듭니다.
- 데이터 경로는 `원시 → feature_window → dataset_version → model_registry → inference_result → pdm_alert` 단방향으로 추적 가능해야 합니다.

---

## 7. AI 서비스

1. **특징 추출 배치**: 진동(FFT 대역 에너지, RMS, 첨도), 전류/온도 통계, 운전조건 포함 → `feature_window`
2. **모델 (기본 → 확장)**: Isolation Forest, 오토인코더(이상탐지) → 1D-CNN/스펙트로그램 CNN(고장 분류) → RUL 회귀(선택)
3. **학습 파이프라인**: `dataset_version` 생성 → 학습 → 지표 평가(오탐/미탐, 검출 지연, 운전조건 변화 강인성) → `model_registry` 등록
4. **추론 서비스**: 최신 윈도우를 주기적으로 평가 → `inference_result` 저장 → 임계 초과 시 `pdm_alert` 생성 → MQTT 발행
5. **알람 → 조치 연동**: `pdm_alert` → MES `maintenance_order` 생성 → 대시보드 표시. PLC에는 **단계 신호(정상/주의/위험)만** 전달.
6. 정상 데이터만으로 시작 가능해야 하며, 시뮬레이터의 고장 주입으로 라벨 데이터를 생성해 분류 모델을 검증합니다.

---

## 8. 시뮬레이터 (필수 구성)

하드웨어 없이 전체 흐름·AI 학습 데이터를 만들 수 있어야 합니다.
- 공작물 무작위 생성(위치·각도), 컨베이어 이동, 가상 카메라 프레임(합성 이미지)
- 델타·UR3 동작 모사(소요 시간, 성공/실패 확률), PLC 태그 맵 모사(`plc_map.yaml` 기준)
- 센서 신호 생성(정상 + 고장 주입: 불균형, 베어링 결함, 벨트 이상, 진공 누설, 흡착 패드 오염)
- 고장 주입 API: `POST /sim/faults` → 이력은 `fault_injection_event`에 기록
- `HW_MODE=sim`일 때 edge-gateway는 simulator 어댑터를 사용하고, `real`일 때 실제 어댑터를 사용합니다(인터페이스 동일).

---

## 9. 웹 UI 요구사항

- 언어: UI 텍스트는 **한국어**, 코드 식별자·API는 영어.
- 공통: 반응형, 다크 모드 대응, 실시간 갱신(WebSocket), 연결 끊김 표시.
- **대시보드**: KPI(OEE, 생산량 대 계획, 불량률, 가동률), 시간별 생산량, 박스/적재함/출고 현황, 설비 건강도, 예지보전 알람
- **ERP**: 품목·BOM 관리, 수주 입력/조회, 재고 증감, 생산계획 → MES 작업오더 전송, 출고 확정
- **MES**: 작업오더 진행 현황, 실적, LOT 추적(공작물→박스→적재함→출고), 불량 사유, 설비 상태·알람, 정비 오더
- **라인(/line)**: **3D 디지털트윈**(4.6장: 컨베이어·델타·UR3·박스·적재함이 실시간 상태로 움직임), PLC 상태·카운터, 카메라 A(검출 오버레이)·카메라 B(예지보전) 영상, 센서 실시간 값, 안전/인터락 상태, 허용된 상위 명령 버튼(확인 대화상자)
- **/all**: CSS Grid 2×2, 셀별 제목 바, 클릭 시 확대/복귀, 각 셀은 독립 iframe
- 접근성: 상태는 색만으로 구분하지 않고 아이콘과 텍스트를 함께 표시.

### 9.1 API 개요 (OpenAPI 자동 문서 유지)
- `/api/erp/*`: items, boms, orders, inventory, plans, shipments
- `/api/mes/*`: work-orders, results, lots, quality, equipment, alarms, maintenance, oee
- `/api/line/*`: state, commands(보호됨), cameras, sensors, ws
- `/api/pdm/*`: features, models, inference, alerts, datasets
- `/api/dashboard/summary`: 대시보드 집계

### 9.2 MQTT 토픽 규칙
`factory/{line_id}/{domain}/{entity}/{metric}` (예: `factory/line1/plc/state`, `factory/line1/sensor/conv_motor/vib_rms`, `factory/line1/vision/pick/detection`, `factory/line1/pdm/alert`)

---

## 10. 개발 단계 (이 순서로 진행, 단계마다 동작 확인 후 다음으로)

| 단계 | 내용 | 완료 기준 |
|---|---|---|
| 0 | 모노레포 골격, Docker Compose(DB·MQTT·MinIO), CI, `.env.example` | `make up`으로 기동, 헬스체크 통과 |
| 1 | DB 스키마·마이그레이션·시드, ERP/MES API | 주문 → 작업오더 → 실적 → 출고 API 테스트 통과 |
| 2 | 웹 4개 화면 + `/all` (시뮬레이터 데이터로) | 4개 페이지 단독 동작, `/all` 2×2 표시 |
| 3 | 시뮬레이터 + 라인 시퀀스 e2e (화면 없이 로그·DB로 검증) | 공급 → 4개 박스 → UR 적재 → 만재 출고가 자동 반복 |
| 3b | `/line` 3D 디지털트윈 (장면 구성, 상태 바인딩, 프리셋 시점, 장비 상세 패널) | 시뮬 상태가 3D에 실시간 반영, 30fps 이상, `/all` 셀에서 동작 |
| 4 | edge-gateway: PLC(MC 프로토콜) 어댑터, `plc_map.yaml`, PLC 설계 명세·ST·라벨 CSV | 시뮬 PLC와 읽기/쓰기 통합 테스트, 명세 문서 완비 |
| 5 | vision-service: 피킹 검출, 보정, 영상 스트림, 트래킹 | 합성 영상에서 검출 정확도 지표 측정, `/line` 영상 표시 |
| 6 | 센서·예지보전 비전 수집, 시계열 저장, 고장 주입 | 데이터가 `feature_window`까지 자동 적재 |
| 7 | AI 학습·추론·알람 → 정비 오더 연동, 대시보드 반영 | 고장 주입 시 알람 → 정비 오더 → 대시보드 표시 |
| 8 | 실제 장비 연동(UR RTDE, PLC, 카메라), 보정·시운전 문서 | `HW_MODE=real`에서 안전 점검표 통과 후 시운전 |

각 단계 종료 시 `docs/`와 이 문서의 해당 부분을 갱신합니다.

---

## 11. 코딩·품질 규칙

- Python: 타입 힌트 필수, `ruff` + `mypy`, `pytest`. TypeScript: `strict`, ESLint/Prettier.
- 서비스 경계는 API/MQTT 메시지 스키마(Pydantic/JSON Schema)로 정의하고, 스키마를 `docs/interfaces.md`에 둡니다.
- 하드웨어 접근은 **어댑터 인터페이스 뒤**에 둡니다(sim/real 교체 가능). 비즈니스 로직에서 PLC 주소·UR IP를 직접 다루지 않습니다.
- 모든 명령 API는 요청자·시각·파라미터를 감사 로그(`audit_log`)에 남깁니다.
- 테스트: 도메인 로직 단위 테스트 + 시뮬레이터 기반 **e2e(주문→생산→출고→ERP 반영)** 필수. 비전은 합성 이미지 회귀 테스트. 3D 트윈은 씬 상태 테스트와 렌더 성능 측정을 포함.
- 커밋은 작은 단위로, 변경 이유를 메시지에 적습니다. 마이그레이션은 되돌릴 수 있게 작성합니다.
- 한 번에 큰 변경을 하지 말고 단계별로 실행·테스트한 뒤 진행합니다.

### 11.1 자주 쓸 명령 (Makefile로 제공할 것)
```
make up / make down       # 전체 스택 기동/종료
make sim                  # 시뮬레이터 포함 기동
make migrate / make seed  # DB 마이그레이션·시드
make test / make e2e      # 단위·e2e 테스트
make lint                 # ruff, mypy, eslint
```

---

## 12. 결정 필요 항목 (임의 결정 금지, 사용자에게 질문)

1. **MELSEC 기종**(iQ-R / iQ-F / Q / L)과 CPU, 이더넷 모듈, MC 프로토콜 설정
2. **Delta 로봇 제어 방식**: 제어기 종류, PLC 직결(모션 모듈) 또는 별도 컨트롤러, 통신 규격
3. **UR3 ↔ PLC 핸드셰이크**: Modbus TCP / EtherNet-IP / 디지털 I/O 중 선택, 어느 쪽이 서버인지
4. **카메라 2종**: 모델, 인터페이스(USB/GigE), 해상도·프레임, 조명 구성
5. **센서 사양**: 진동 센서 종류·샘플링, DAQ 장비, 전류·온도·압력 센서 목록
6. **엔코더/컨베이어**: 엔코더 분해능, 컨베이어 속도·길이
7. **공작물**: 크기·재질·색, 종류 수(단일/복수)
8. **`CRATE_CAPACITY` 및 출고 방식**(배출 컨베이어/수동 반출/AMR 연계)
9. **인증·권한**: 실습용 단순 로그인 여부, 역할(학생/교수/관리자)
10. **배포 환경**: 로컬 서버 / 강의실 서버 / 클라우드(Cloudflare 등) 외부 접속 여부
11. **3D 모델 소스**: 장비 CAD(STEP/GLB) 제공 여부, UR3·델타·컨베이어·박스·적재함 모델 확보 방법(없으면 프리미티브로 임시 제작)
12. **3D 실행 환경**: 목표 PC 사양(내장 GPU 여부), 전광판·큰 화면 사용 여부, 카메라 영상의 3D 내 표시 방식(PiP 패널 / 오버레이)

---

## 13. 보고 방식

작업 종료 시 다음만 간결히 보고합니다: 구현한 것, 테스트 결과(시뮬레이션 검증/실장비 검증 구분), 남은 결정 사항, 다음 단계. 실제 장비에서 확인하지 않은 항목은 반드시 "미검증"으로 표시합니다.

---

## 14. 진행 현황 (단계 종료 시 갱신)

| 단계 | 상태 | 검증 |
|---|---|---|
| 0 | 완료 | 로컬(SQLite) 헬스체크·마이그레이션 왕복 통과. **Docker Compose 기동 미검증**(작성 PC에 Docker 없음) |
| 1 | 완료 | 주문→작업오더→실적→출고 API 테스트 통과(SQLite). **PostgreSQL/TimescaleDB 미검증** |
| 2 | 완료 | 4개 화면 + `/all`. 빌드·린트·Vitest·Playwright 통과, 실제 백엔드 연결 확인(내장 브라우저, 텍스트 기준) |
| 3 | 완료 | 시뮬레이션 검증: 공급→박스 4개→UR 적재→적재함 출고 자동 반복, 실적·LOT·ERP 출고까지 e2e 통과 |
| 3b | 완료 | 3D 트윈(프리미티브 모델). 시뮬 상태 반영 확인, 성능 측정 60fps(헤드리스 Edge, Iris Xe). 실 GPU 화면 육안 확인은 일부만 |
| 4 | 완료 | `plc_map.yaml`, MC 3E 어댑터 ↔ 시뮬 MC 서버 통합 테스트, 래더 명세·ST·CSV. **실제 MELSEC 미검증** |
| 5 | 완료 | 합성 영상 검출 정확도 측정(위치 < 1 mm, 각도 < 1°), 트래킹, MJPEG. **실카메라 미검증** |
| 6 | 완료 | 센서·진동 파형·예지보전 비전 → 시계열 저장 → `feature_window` 자동 적재(시뮬레이션 검증) |
| 7 | 완료 | 학습·레지스트리·추론, 고장 주입→알람→정비 오더→대시보드·PLC 단계 신호(시뮬레이션 검증) |
| 8 | 코드·문서만 | 실장비 어댑터(MC, UR Dashboard/RTDE, OpenCV), 델타는 스텁, 시운전·안전 점검표 문서. **실장비 전부 미검증** |

구현 중 정한 사항(세부는 `docs/interfaces.md`, `docs/web_api_contract.md`, `db/schema.md`):
- 완제품 단위는 **박스**(공작물 4개입, 품목 `FG-BOX4`), MES 실적 1건 = 적재함 1개.
- ERP↔MES 는 HTTP 로 연동하고 멱등 키(`plan_no`, `lot_no`)와 재전송(`erp_synced`)으로 일관성을 맞춤.
- 요청자는 인증 확정 전까지 `X-Actor` 헤더(웹은 URL 인코딩)로 받음(12장 9번 결정 시 교체).
- `DATABASE_URL` 미설정 시 SQLite, `MQTT_URL` 미설정 시 프로세스 내부 버스, `MINIO_ENDPOINT` 미설정 시 로컬 폴더.
- **통합 백엔드(`services/app`, `factory_app`)**: 개발·실습 편의를 위해 ERP·MES·라인·예지보전 API 와 게이트웨이·레코더·AI 엔진을
  한 프로세스로 실행합니다. 패키지는 3장 서비스 경계대로 나뉘어 있고 서비스 간 호출은 HTTP(자기 자신)로 보내며,
  ERP·MES 는 compose `split` 프로파일로 별도 컨테이너 실행도 가능합니다(3장 구성과 다른 점).
- 라인 → MES/ERP 자동 보고: 적재함 출고마다 실적·LOT·품질·ERP 출고 확정. 작업오더가 없으면 보류 후 재시도.
- 12장 미확정 항목은 `config/line.yaml` 의 `[가정값]`으로 진행(CRATE_CAPACITY 5, 컨베이어 0.08 m/s, 엔코더 10000/m,
  공작물 60×30×15 mm, UR↔PLC 디지털 I/O, 델타 별도 제어기 가정, 출고는 배출 컨베이어 가정).
- PLC 맵에 4.5 초안에 없던 디바이스를 추가(`ext: true` 표시: 웹 명령 펄스 M100~, 델타 핸드셰이크 M30~, UR_DONE X15 등).
- 이상 점수 = max(IsolationForest 정규화 점수, 특징 z-점수/한계), 1.0 이상이 3윈도우(15초) 연속이면 주의, 12윈도우면 위험.
- `db/alembic.ini` 는 ASCII 로만 작성(한국어 Windows 에서 cp949 로 읽혀 깨짐). PowerShell 로 `.env` 를 쓸 때 BOM 주의.
- 공급 컨베이어는 운전 중 정지하지 않음: 박스 교체 = 박스 컨베이어 1회 인덱스 이송(만재 → UR, 빈 박스 → 적재 위치 동시). 교체 중 델타는 파지 대기.
- 3D `/line` 은 MPS 실습 작업대 형태(상판 z=0, 아래 유리 캐비닛에 PC · PLC 제어반). UR3 는 ros-industrial `ur_description`
  메시 + URDF(`web/public/models/ur3`, BSD). 관절 체인은 DH 순기구학과 일치(웹 테스트).
- 작업대 폭 1.55 m(x −0.20~1.35): UR3 는 박스 라인 뒤(1.10, 0.48), 적재함은 UR 뒤편(0.78, 0.55)에서 −X 방향 배출.
  UR 은 직선 경로(수직 진입 + 테두리 위 수평 이송) · 그리퍼 0.14 m(연장대) · 적재함 높이 0.21 m 로 충돌 회피(`tests/test_ur_collision.py`).
  박스 컨베이어 앞에 빈 박스 매거진: 인덱스 이송 1회에 박스 3개(매거진 → 대기 → 적재 → UR 픽)가 함께 이동.
  3D 기구물은 `web/src/twin/parts.tsx`(프로파일 · 골판지 · 적재함 · 기어드 모터 · 카메라 · FRL), 정적 부품은 형상 병합으로 드로콜 절감.
- **설비(셀) 1~4대**: 설비 1대 = 작업대 통째(컨베이어 · 델타 · UR3 · 박스 라인 · 적재함 · 카메라 A/B · PLC).
  설비 코드 = 역할 + 번호(`CONV-02`, `CAM-A-03`, `factory_common/cells.py` · `web/src/twin/cells.ts`), line_id `line1~4`.
  런타임은 설비마다 게이트웨이 · 레코더 · MES 연동 · 무작위 유지보수 포인트를 따로 둠. 대수는 `PUT /api/line/cells`(DB `line_cell`).
  3D 는 1~3대 한 줄, 4대 2×2 자동 배치. 삼각형 예산은 설비 1대당 20만(4대 45 fps, 헤드리스 Edge · Iris Xe).
- **색상 제품 5종**(화이트 · 레드 · 옐로 · 그린 · 블루): 완제품 `FG-BOX4-{색}` = 공작물 `WP-RECT-{색}` ×4 + `PK-BOX`.
  설비 1대는 한 번에 한 색(작업오더 시작 시 공급 색 전환, 끝나도 마지막 셋업 유지). 카메라 A 는 컬러, 검출은 채널 최댓값.
- **설비 배정**(`factory_common/planning.py`): 설비 수 = max(색 수, 총 소요시간 ÷ 가용시간), 긴 색은 남는 설비로 분할,
  LPT 배정 + 품목 전환 시간. 작업오더는 `cell_no · seq · planned_start/end` 를 가지며 설비별 MES 연동이 순서대로 시작.
- **ERP**: 모듈(개요 · 영업 · 생산계획 · 자재(MRP) · 구매 · 재고 · 출고 · 기준정보 · 연동 그래프).
  생산계획서(`production_schedule`)는 예제 · 미출고 수주 · 파일(JSON `minifactory.schedule.v1`)로 불러와 편집 저장하고,
  설비 배정 → 확정(생산 계획 완료) → 생산 시작(배정 작업마다 MES 작업지시, 분할 시 `PP-xxxxxx-n`) 순서.
  생산 시작 시 필요 설비 수가 더 많으면 화면에서 설비 대수를 늘릴 수 있음. MRP = BOM 전개 − (재고 + 발주잔) + 안전재고.
- **MES**: 디스패치 보드(설비별 대기열, 끌어 놓기로 설비 · 순서 변경, 배정 파일 저장/불러오기 `minifactory.dispatch.v1`),
  계획 따라 운전(`reporting.follow_work_orders`): 작업지시 시작 시 설비 자동 기동, 마지막 작업지시를 끝내면 정지(대기).
  작업지시 없이 사람이 기동한 운전은 허용(실적 보류).
- **ERP↔MES 연동 그래프** `GET /api/integration/graph?view=modules|documents`(SVG 노드 그래프, 외부 라이브러리 없음).
- **대시보드**: 공장 · 설비별 OEE, ERP · MES 요구사항, 계획서 진행률, 설비 가동 간트(`GET /api/mes/dispatch/timeline`:
  상태 띠 + 작업지시 계획/실제 + 생산 완료), 시간대별 설비별 생산량, 불량 파레토, 설비 건강도 · 알람.
- 정적 데모(GitHub Pages)는 설비 1대 · 기존 기능만 제공. 설비 여러 대 · 계획서 · MRP · 디스패치 · 그래프 · AI 는 로컬 실행.
- 예지보전 카메라 용도는 `camera_b.purposes`(벨트 사행 · 흡착 패드 · 벨트 마모 · 모터 열화상).
- 무작위 유지보수 포인트(`maintenance_sim`): 진행형 열화 자동 발생 → `fault_injection_event`(source=scheduled) → 정비 오더 완료 시 해소.
- LLM 정비 권고: 기본 `LLM_PROVIDER=rules`(외부 호출 없음), `anthropic` 이면 Claude(`claude-opus-5-5`). 기록 `llm_advice`.
- 로컬 실행 `run.bat`: Python · Node 가 없으면 `.runtime\` 에 포터블 설치, 한 포트(기본 9845)에서 API + 화면(`WEB_DIST`),
  데이터는 `data\`, 준비되면 브라우저로 `/site`.
- **예지보전 DB 화면**(`/pdm`, `pdm_api/explorer.py`): 날짜 × 설비 요약, 테이블 탐색, 학습용 CSV, 'AI 로 분석하기'(`pdm_analysis`,
  입력에 고장 라벨 없음). 운영 모델이 없는 설비는 정상 윈도우 120개가 모이면 자동 학습 · 운영 등록(`pdm.auto_train`).
- **가상 고장**(`/fault-sim`): `POST /sim/faults/random` — 설비 · 대상만 고르면 유형 · 강도 · 진행 · 발생 시각을 `SystemRandom` 으로,
  블라인드면 해소 · 공개 전까지 내용 숨김(`fault_injection_event.blind`, source=random). 라인 화면의 시뮬레이터 패널은 이 메뉴로 옮김.
- **AI 키 · 에이전트**: 키 파일을 화면에서 올리면 PC 하나에 하나, DPAPI 암호화(`data/ai_key.bin`). 제공자 결정 `factory_ai/llm_client.py`
  (키 파일 → .env → 규칙). ERP · MES 개별 창 AI 도우미(조회 도구), AI 생산계획(PLAN: 초안 · 재배정 도구만, 확정 · 시작은 사람).
  키가 없으면 규칙 기반으로 같은 기능이 동작. 테스트는 `SECRETS_DIR` 을 임시 폴더로 바꿔 실제 키를 쓰지 않음.
- **3D 조작반 · HMI · 그리퍼**: 조작반 클릭 → 확인 → 상위 명령(감사), 비상정지는 sim 가상 입력만(real 은 현장 버튼 안내 + 정지 명령).
  HMI 모니터에 카메라 A/B(선택 설비만 스냅샷 폴링). UR 은 2지 평행 그리퍼(`UrState.gripper` OPEN/CLOSING/CLOSED/OPENING).
- 런타임 루프는 조금 늦으면 바로 따라잡음(Windows sleep 해상도로 시뮬 시각이 실시간의 0.8배가 되던 문제 수정).
  MES 연동의 보류 항목은 동기화 주기(2초)마다 재시도(매 틱 HTTP 호출로 설비 4대에서 부하가 크던 문제 수정).
- 설비는 시작과 동시에 움직이지 않음(`run.bat` · `.env.example` 기본 `SIM_AUTOSTART=false`): 생산 시작 → 작업지시가 시작된 설비만 기동.
- 카메라 영상은 MJPEG 스트림 대신 스냅샷 폴링(0.5~1초): 끝나지 않는 스트림이 브라우저의 서버당 연결 6개를 붙잡아,
  라인 · 현장 화면을 여러 탭에 열면 ERP · MES 로딩과 명령 요청이 멈추던 문제 수정. 라인 화면 상위 명령에 비상정지 버튼.
  런타임이 크게 밀리면 기준 시각을 옮겨 시뮬레이션 시각 = 실제 시각 유지.
- **기업형 ERP(L4) → MES(L3) 구조**: 생산계획서 「생산 시작」 = 계획 줄마다 ERP **생산오더**(`production_order`) →
  BOM 자재 가용성(ATP, 다른 릴리스 오더 예약 차감) 확인 → 부족하면 409 `MATERIAL_SHORTAGE`(구매 발주 · 입고 후 재릴리스,
  또는 강제) → MES 다운로드(`POST /api/mes/production-orders`: 작업지시 + 라우팅 공정 `wo_operation`) →
  적재함마다 검사 LOT(`inspection_lot`) · 실적 확인(`production_confirmation`: GI 자재 출고 · GR 완제품 입고) → TECO.
  백플러시 입고는 생산오더 없는 작업지시에만. 불합격 LOT 은 입고 · 출고 안 함.
- **예시 파일**(`docs/samples/`): `erp_master`(품목 · BOM · 거래처 · 실사 재고, 그린 공작물 일부러 부족), `erp_demand`(고객 수주 4건,
  `customer_po` 기준 1회), `mes_master`(작업장 20 · 라우팅 RT-BOX4 · 근무 달력 · 검사 계획). 검증(dry_run) → 적용 → 이력.
  MES 기준정보가 비면 시드가 예시로 채움. 근무 달력은 표시 · 가용 시간 참고(시뮬레이션은 근무 외에도 운전).
- **설비 CAD 내보내기**(`make cad`, 선택 설치 `requirements-cad.txt`): 3D 트윈 장면을 그대로 추출
  (`web/scripts/export-twin-geometry.mjs` → `window.__twinCad`, `/line?mock=1&freeze=1&cad=1` 대기 자세, 부품 그룹은
  장면의 `userData.cad`, 병합 부품은 `geometry.userData.cadParts`) → `scripts/export_cad.py`: 기본 형상은 정확한 솔리드,
  UR3 DAE 메시는 다면체(15 % 단순화) → STEP(679개) · DXF 외형도(HLR, 메시는 윤곽 · 꺾임만) · 배치도(`EQ_*`) → `docs/cad/`.
