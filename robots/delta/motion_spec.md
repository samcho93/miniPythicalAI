# 소형 델타 로봇 동작 명세

> 제어기·통신 방식 미정(CLAUDE.md 12장 2번). 현재는 `SimDeltaRobot`(시뮬레이터)으로만 동작하며
> 실제 어댑터(`factory_edge/adapters/real.py` 의 `StubDeltaAdapter`)는 스텁입니다. **실장비 미검증.**

## 1. 어댑터 인터페이스 (`DeltaRobotAdapter`)
| 메서드 | 의미 |
|---|---|
| `pick(x, y, θ, t)` | 시각 t 에 컨베이어 좌표 (x, y) 에 도달할 공작물을 흡착. θ 는 플레이스 시 회전 보정용 |
| `place(slot_index)` | 박스 슬롯 0~3 에 배치(슬롯 좌표·각도는 `line.yaml` 의 `box.slots`, `slot_theta_deg`) |
| `home()` | 대기 위치 복귀 |
| `get_state()` | 상태, 엔드이펙터 (x,y,z), 진공, 파지 여부, 누적 성공/실패 |

좌표 변환: 컨베이어(월드) → 델타 좌표는 `config/calibration/delta.yaml`(회전 + 이동).

## 2. 컨베이어 트래킹 픽 (게이트웨이 스케줄러)
1. 카메라 A 검출 → 트래커가 "엔코더 0 기준 위치(belt_x)" 로 저장
2. 델타가 IDLE 이고 PLC `DELTA_PERMIT`(M33) ON 이면, 하류 쪽부터 확정 트랙을 검사
3. 예측 위치 `x = belt_x + 엔코더/분해능 + 속도 × 이동시간(move_to_pick_s)` 이 픽 창(`pick_window_x`) 안이면 `pick` 지령
4. 파지 중에는 벨트 속도로 추종, 진공 요청 `DELTA_VAC_REQ`(M30) → PLC 가 `VACUUM_ON`(Y2) 출력
5. 파지 후 이동 높이로 올라가 `HOLDING`. 박스 적재 위치에 박스가 있고(`BOX_STEP` = 1) `BOX_COUNT` < 4 일 때
   `place(BOX_COUNT)`. 박스 교체 중이면 들고 대기합니다(공급 컨베이어는 멈추지 않음).
6. 배치 후 `DELTA_BLOW_REQ`(M31) 로 진공 파괴, `DELTA_PLACE_DONE`(M32) 펄스 → PLC 가 박스 수량 증가

## 3. 시간 (가정값, `line.yaml` `delta.timing`)
픽 이동 0.30 s, 흡착 0.10 s, 플레이스 이동 0.35 s, 해제 0.10 s, 복귀 0.25 s → 사이클 약 1.1 s.
공급 간격 0.14 m ÷ 0.08 m/s ≈ 1.75 s/개 이므로 여유가 있습니다.

## 4. 기구학 (3D 표시용)
`line.yaml` `delta.geometry`(베이스 반경 0.10, 이펙터 반경 0.03, 상완 0.16, 하완 0.40 m) 기준
역기구학으로 세 팔의 각도를 계산합니다(웹 `src/twin/`). 실제 기구 치수 확정 시 갱신합니다.

## 5. 실패 처리
흡착 실패(진공 미형성·위치 오차 > `pick_tolerance_m`) 시 복귀 후 다음 공작물을 노립니다.
놓친 공작물은 벨트 끝 `REJECT_SENSOR`(X7) 에서 불량으로 집계되고 MES 품질 기록(`MISSED_PICK`)으로 보고됩니다.
