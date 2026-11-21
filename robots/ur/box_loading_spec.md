# UR3 박스 적재 프로그램 동작 명세 (`box_loading.urp`)

> 프로그램은 **티치 팬던트에서 티칭**합니다. 이 문서와 `box_loading_example.script` 는 설계 참고용이며
> 실제 UR3 에서 **미검증**입니다. 웹은 상태 모니터링과 Dashboard Server 상위 명령(load/play/pause/stop)만
> 사용하고, 조깅·좌표 이동 명령은 보내지 않습니다.

## 1. 역할
UR 픽 위치(박스 컨베이어 끝)의 만재 포장박스(공작물 4개)를 집어 적재함에 층층이 쌓습니다.

## 2. 신호 (UR ↔ PLC, 디지털 I/O 가정 — 12장 3번 결정 전)
| UR | 방향 | PLC | 의미 |
|---|---|---|---|
| DI0 | PLC → UR | Y4 `UR_START` | 적재 요청 |
| DO0 | UR → PLC | X11 `UR_RUNNING` | 사이클 실행 중 |
| DO1 | UR → PLC | X15 `UR_DONE` | 적재 완료(Y4 가 OFF 될 때까지 유지) |
| 안전 출력 | UR → PLC | X12 `UR_PROTECTIVE` | 보호정지 |

## 3. 웨이포인트 (티칭 대상)
| 이름 | 설명 | 시뮬레이터 기준 위치(월드, m) |
|---|---|---|
| `wp_home` | 대기 | 박스·적재함 중간 상공 |
| `wp_above_pick` | 픽 위 접근 | ur_pick_pos 위 z = 이송 높이(≈ 0.29) |
| `wp_pick` | 박스 윗면 흡착 | ur_pick_pos, z = stand_z + 박스 높이 |
| `wp_above_place` | 적재함 위 | crate.pos 위 z = 이송 높이(≈ 0.29) |
| `wp_place[n]` | n번째 층 | crate.pos, z = floor_z + (n+1)·박스 높이 |

이송 높이 = floor_z + 적재함 높이 + 박스 높이 + 0.03 (들고 가는 박스 바닥이 적재함 테두리보다 3 cm 위).
층 높이는 PLC 의 `CRATE_COUNT` 를 읽거나(Modbus 선택 시) 프로그램 변수로 관리합니다.

## 4. 시퀀스
1. DI0 대기 → DO0 ON
2. `wp_above_pick` → `wp_pick` (감속) → 그리퍼 ON, 흡착 확인(진공 스위치) → `wp_above_pick`
3. `wp_above_place` → `wp_place[n]` → 그리퍼 OFF → `wp_above_place`
4. `wp_home` → DO1 ON, DO0 OFF → DI0 OFF 대기 → DO1 OFF

### 충돌 회피 (시뮬레이션 검증)
- 진입 · 이탈(`wp_above_pick` ↔ `wp_pick`, `wp_above_place` ↔ `wp_place[n]`)과 이송(`wp_above_pick` → `wp_above_place`)은
  **직선 이동(movel)** 으로 티칭합니다. 관절 이동(movej)은 툴 끝이 곡선을 그려 박스가 적재함 벽 · 쌓인 박스를 스칩니다.
- 그리퍼는 **연장대 포함 길이 0.14 m**(`ur.tool_length`, TCP 설정과 일치). UR3 손목은 툴 축에서 약 0.11 m 옆으로
  나와 있어, 짧은 그리퍼로 적재함 바닥까지 내려가면 손목이 적재함 벽에 닿습니다.
- 적재함 높이는 박스 5단(0.20 m)에 맞춰 0.21 m. 더 깊은 적재함을 쓰면 그리퍼를 더 길게 해야 하며 UR3 도달 범위를 다시 확인합니다.
- `tests/test_ur_collision.py` 가 단마다 사이클 전체를 재생해 박스 · 링크와 적재함 벽 · 쌓인 박스 · 델타 프레임 · 작업대의
  겹침이 없는지 확인합니다(실제 장비 **미검증**: 실제 TCP · 페이로드 · 안전 평면은 팬던트에서 설정).

## 5. 이상 처리
- 흡착 실패: 1회 재시도 후 실패 시 팝업 + DO0 유지(PLC 30초 감시로 에러 5)
- 보호정지·비상정지: UR 안전 기능이 처리하고, 복귀는 팬던트에서 사람이 수행

## 6. 시뮬레이터와의 관계
`services/simulator/factory_sim/world.py` 의 `SimUr` 가 같은 순서·시간(`line.yaml` 의 `ur.cycle`)을 모사하고,
관절각은 `factory_sim/kinematics.py`(UR3 DH)로 직선 경로를 1.2 cm 간격으로 나눠 IK 로 구하고 3D 트윈에 표시합니다.
