# 설비(셀) 1대 CAD — STEP · DXF (3D 디지털트윈 형상 그대로)

`/line` 3D 디지털트윈에 **실제로 그려진 형상을 그대로 추출**해 만든 도면입니다(설비 #1, 대기 자세).
3D 화면과 같은 부품 · 치수 · 배치(UR3 실제 메시, 2지 그리퍼, 델타 링크, 매거진, 캐비닛 안 PC · PLC 제어반 등)입니다.

다시 만들기: `pip install -r requirements-cad.txt` 후 `make cad`
(= `python scripts/export_cad.py --refresh --png`, 약 5분).

1. `web/scripts/export-twin-geometry.mjs`: Vite + 헤드리스 Edge 로 `/line?mock=1&freeze=1&cad=1` 을 열고
   `window.__twinCad(1)` 로 장면의 모든 부품을 꺼냄 → `build/cad/twin_geometry.json`(커밋 안 함)
   - 기본 형상(three.js Box · Cylinder · Sphere 등)은 종류 · 치수 · 배치 행렬, 병합된 정적 부품은 병합 전 형상으로
   - UR3 는 URDF 의 DAE 메시(삼각형)
2. `scripts/export_cad.py`: 기본 형상 → 같은 치수의 정확한 솔리드, UR3 메시 → 다면체(삼각형 면) 솔리드 → STEP · DXF

| 파일 | 내용 |
|---|---|
| `mf_cell_01.step` | 3D 조립품(AP214, mm). 장비 그룹별 하위 조립품 · 부품 이름 · 3D 화면 색. 부품 679개 |
| `mf_cell_01_drawing.dxf` | 외형도: 정면 · 평면 · 우측면(제3각법) + 등각, 은선 처리(VISIBLE / HIDDEN 파선 / 캐비닛 유리 GLASS), 치수 · 표제란 · 주기. A1 1:10 도곽, 모형 공간 1:1 mm |
| `mf_cell_01_layout.dxf` | 배치도(평면): 장비 그룹 레이어 `EQ_*`(켜고 끄기), 원점 · 장비 좌표 · 위치 치수 |
| `mf_cell_01_parts.csv` | 부품 목록(그룹 · 이름 · 형상 · 치수 매개변수 · 위치 mm · 색) |
| `*_preview.svg`, `*.png` | 미리보기 |

- 좌표: 원점 = 컨베이어 입구 중심 · 상판 윗면, +X 이송 방향, +Y 박스 · UR 쪽, +Z 위(바닥 Z = −850). 단위 mm.
- **UR3**: ros-industrial `ur_description` 메시(BSD, `web/public/models/ur3/NOTICE.md`). STEP 크기 때문에 2차 오차
  단순화로 삼각형을 원본의 15 %(약 1.3만 개)로 줄였습니다(`--ur-keep 1` 이면 원본, STEP 약 250 MB).
  도면에는 삼각형 경계선을 빼고 윤곽 · 꺾인 모서리만 그립니다. 가공용 정밀 외형이 필요하면 UR 공식 STEP 을 받아
  베이스 좌표(1100, 480, 0)에 같은 관절각으로 배치하세요.
- 3D 화면의 형상이 단순 기하(육면체 · 원통 · 구)인 부품은 STEP 에서도 같은 단순 기하입니다.
  **볼트 · 배선 · 공차 · 재질은 없습니다.** 벨트 무늬 · 화면 · 렌즈 같은 표면은 0.5 mm 판으로 넣고 도면에서는 뺍니다.
- 치수는 `config/line.yaml` 기준(12장 미확정 항목은 `[가정값]`). 바꾸면 3D 화면과 도면이 함께 바뀝니다.
