# 래더 설계 명세 (GX Works3 작성용)

> **검증 상태: 시뮬레이션 검증만.** 이 명세와 `plc/st/main_sequence.st` 는 시뮬 PLC
> (`services/simulator/factory_sim/plc.py`)와 같은 로직이며, 실제 MELSEC CPU 에서는 **미검증**입니다.
> 래더 도면의 최종 작성·다운로드는 사람이 GX Works3 에서 수행합니다.

## 0. 준비

1. `python plc/tools/gen_from_map.py` 로 CSV 를 다시 만든 뒤 GX Works3 에 가져옵니다.
   - `gxworks3_global_labels.csv` → 전역 라벨, `gxworks3_device_comments.csv` → 디바이스 코멘트
   - 열 형식은 GX Works3 버전에 따라 다를 수 있으니, 먼저 빈 라벨을 CSV 로 내보내 열 구성을 확인하세요.
2. 주소는 `config/plc_map.yaml` 이 단일 진실 원천입니다. 주소를 바꿀 때는 yaml 을 먼저 고칩니다.
3. 기종 미확정(12장 1번): X/Y 는 16진 표기 기준입니다. **iQ-F 는 8진**이므로 기종 확정 시 맵을 조정합니다.
4. MC 프로토콜: 이더넷 포트에 "SLMP/MC 3E 바이너리, TCP, 포트 5007" 열기 설정, RUN 중 쓰기 허용.

## 1. 안전 원칙 (프로그램보다 우선)

| 항목 | 구현 위치 | PLC 프로그램의 역할 |
|---|---|---|
| 비상정지 | 하드와이어 안전 릴레이 → 구동부 전원 차단 | `ESTOP_OK`(X0, NC) 를 읽어 ERROR, 출력 OFF |
| 안전펜스·도어 | 안전 릴레이/안전 PLC | `DOOR_OK`(X14) 읽기 → ERROR |
| UR 보호정지 | UR 컨트롤러 안전 I/O | `UR_PROTECTIVE`(X12) 읽기 → ERROR |
| 웹 명령 | `CMD_*`(M100~M104) 펄스 | 일반 PB 와 같은 조건으로만 수락. 인터락을 우회하는 명령은 없음 |
| AI 예지보전 | `PDM_LEVEL`(D120) | 램프·부저 **표시만**. 정지 판단에 사용 금지 |

## 2. 라인 상태기계 (D100 `LINE_STATE`)

| 현재 | 조건 | 다음 |
|---|---|---|
| 임의 | 이상 발생(아래 우선순위) | 9 ERROR, `ERROR_CODE` 기록 |
| 0 IDLE | `AUTO_MODE`(X4) ON | 1 READY |
| 1 READY | 기동(X1 상승 에지 또는 `CMD_START`) | 2 RUNNING |
| 1 READY | `AUTO_MODE` OFF | 0 IDLE |
| 2 RUNNING | 정지(X2 에지 / `CMD_STOP`) | 1 READY |
| 2 RUNNING | `CMD_PAUSE` | 3 PAUSED |
| 3 PAUSED | 기동 / `CMD_RESUME` | 2 RUNNING |
| 3 PAUSED | 정지 | 1 READY |
| 9 ERROR | 리셋(X3 에지 / `CMD_RESET`) **그리고 원인 해소** | 1 READY |

이상 우선순위·코드(D101): 1 비상정지 → 2 도어 → 3 에어압 → 4 UR 보호정지 → 5 UR 응답 시간 초과.
UR 시간 초과(5)는 리셋 시 해제되며 UR 핸드셰이크를 처음부터 다시 시작합니다.

래더 구성 예(접점·코일):
```
|--[ X1 ]--[PLS M200]                       기동 에지
|--[ M100 ]--------------(RST M100)--(SET M201)  웹 기동 요청 → 내부 기동 플래그
|--[=  D100 K1]--[ M200 or M201 ]--[ X4 ]--(MOV K2 D100)
|--[ X0 / ]-----------------(MOV K9 D100)(MOV K1 D101)   비상정지(NC 이므로 b접점)
```

## 3. 박스 시퀀스 (D116 `BOX_STEP`)

| 스텝 | 동작 | 전이 조건 |
|---|---|---|
| 0 대기 | - | `BOX_AT_STATION`(X6) → `BOX_COUNT`=0, 스텝 1 |
| 1 적재 | 델타 배치 허용(박스 있음) | `DELTA_PLACE_DONE`(M32) 펄스마다 `BOX_COUNT`·`CNT_GOOD` +1, 4개면 스텝 2 |
| 2 교체 | UR 픽 위치(`BOX_AT_UR` X17)가 비면 `BOX_CONV_RUN`(Y1) 1회 인덱스 이송 | 박스가 떠났다가(`X6` OFF) 빈 박스 도착(`X6` ON) → 스텝 1 |

- **공급 컨베이어 `CONV_RUN`(Y0)·`DELTA_PERMIT`(M33) = RUNNING** — 박스 교체 중에도 멈추지 않습니다.
  `|--[= D100 K2]--------------(Y0)(M33)`
- 박스 컨베이어는 박스 간격(적재 위치 − 대기 위치 = UR 픽 위치 − 적재 위치)만큼 한 번에 이송하는
  인덱스 컨베이어입니다. 한 번 이송으로 만재 박스는 UR 픽 위치로, 대기 위치의 빈 박스는 적재 위치로
  **동시에** 이동하고, 대기 위치에는 박스 매거진이 새 빈 박스를 공급합니다(매거진 방식은 12장 8번과 함께 확정).
- 교체 중(약 `box.move_time_s`)에 집은 공작물은 델타가 파지한 채 대기했다가 새 박스에 놓습니다.
  그동안 픽 창을 지나친 공작물은 벨트 끝 `REJECT_SENSOR`(X7)에서 미픽으로 집계됩니다.

## 4. UR 핸드셰이크 (D117 `UR_STEP`) — 통신 방식 미정(12장 3번), 디지털 I/O 기준

| 스텝 | PLC 출력 | 대기 신호 | 감시 |
|---|---|---|---|
| 0 | - | RUNNING ∧ `BOX_AT_UR` ∧ `CRATE_PRESENT` ∧ 출고 중 아님 ∧ 적재함 여유 ∧ `UR_DONE` OFF | |
| 1 | `UR_START`(Y4)·`UR_LOAD_REQ`(M10) ON | `UR_RUNNING`(X11) ON | 5초 초과 → 에러 5 |
| 2 | 유지 | `UR_DONE`(X15) ON → Y4 OFF, `UR_LOAD_DONE`(M11) 1스캔, `CRATE_COUNT`+1 | 30초 초과 → 에러 5 |
| 3 | - | `UR_DONE` OFF → 스텝 0 | |

UR 프로그램 쪽 동작은 `robots/ur/box_loading_spec.md` 참고.

## 5. 출고 (D118 `SHIP_STEP`) — 출고 방식 미정(12장 8번), 배출 컨베이어 가정

| 스텝 | 조건 | 동작 |
|---|---|---|
| 0 | RUNNING ∧ (`CRATE_COUNT` ≥ `CRATE_TARGET` ∨ `CRATE_FULL` X10) ∧ UR 대기 | `SHIP_REQ`(M20) ON, 스텝 1 |
| 1 | - | `SHIP_DRIVE`(Y5) ON. 적재함이 나갔다가(`CRATE_PRESENT` OFF) 빈 적재함 정위치(ON) → `CRATE_COUNT`=0, `CRATES_SHIPPED`+1 |

## 6. 비전 픽 큐 (D200~D296)

엣지 게이트웨이가 기록합니다(PLC 는 읽기만). `D200` = 항목 수, `D201` 부터 항목당 6워드:
x[0.1mm], y[0.1mm], θ[0.1°], 타입(1=정상/0=불량), 검출 시점 엔코더 하위·상위 워드. 최대 16개.
델타 제어기 방식(12장 2번)이 PLC 직결로 정해지면 이 큐로 픽 지령을 만듭니다(현재는 게이트웨이가 델타 어댑터로 직접 지령).

## 7. 출력·표시

| 출력 | 조건 |
|---|---|
| `CAM_LIGHT` Y12 | RUNNING |
| `VACUUM_ON` Y2 | `DELTA_VAC_REQ`(M30) ∧ 에어압 정상 (이상 정지 중에도 파지 유지 → 낙하 방지) |
| `VACUUM_BLOW` Y3 | `DELTA_BLOW_REQ`(M31) ∧ 에어압 정상 |
| 녹 Y6 | RUNNING |
| 황 Y7 | READY ∨ PAUSED ∨ `PDM_LEVEL` ≥ 1 |
| 적 Y10 | ERROR |
| 부저 Y11 | ERROR ∨ `PDM_LEVEL` ≥ 2 |

## 8. 센서 요약 레지스터 (D300~D306)

스케일은 `plc_map.yaml` 의 `scale`(예: `S_CONV_VIB` 0.001 g/카운트). 진동 파형·FFT 는 PLC 에서 하지 않고
DAQ/엣지가 수집하며 PLC 에는 RMS 등 요약값만 둡니다(CLAUDE.md 4.5).

## 9. 시운전 점검 (실장비, 미실시)

`docs/commissioning.md` 의 안전 점검표를 먼저 통과한 뒤, 이 명세의 각 표를 한 줄씩 수동으로 확인하고
결과를 기록합니다. 확인 전까지 모든 항목은 "미검증" 입니다.
