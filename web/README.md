# web — 스마트 미니팩토리 화면

React + TypeScript + Vite. 화면: `/dashboard` `/erp` `/mes` `/line`(3D 디지털트윈) `/all`(2×2).

```bash
npm install
npm run dev          # http://localhost:5173  (/api, /sim → http://127.0.0.1:8000 프록시)
                     # 백엔드 포트가 다르면 web/.env.local 에 VITE_API_TARGET=http://127.0.0.1:<포트>
                     # (localhost 는 IPv6(::1)로 풀려 uvicorn 기본 바인딩과 안 맞을 수 있음)
npm run build        # 타입 검사 + 번들
npm run lint         # eslint + prettier
npm run test         # Vitest (트윈 씬 상태·기구학·보간·목 라인)
npm run e2e          # Playwright 화면 스모크·스크린샷 (test-results/screenshots/)
npm run perf         # 3D 렌더 성능 측정 (개발 서버가 떠 있어야 함)
```

- 백엔드 주소 변경: `VITE_API_TARGET`(전체), `VITE_ERP_TARGET`·`VITE_MES_TARGET`(ERP·MES 만 따로).
- Playwright 내장 브라우저가 없으면 `PW_CHANNEL=msedge`(또는 `chrome`)로 설치된 브라우저를 씁니다.
- URL 옵션: `?embed=1`(내비 숨김), `/line?quality=low`(저품질·15fps), `/line?mock=1`(백엔드 없이 브라우저 안에서
  만든 목 스냅샷으로 3D 확인), `/line?nowebgl=1`(WebGL 미지원 대체 화면 확인).

## 구조

| 경로 | 내용 |
|---|---|
| `src/pages/` | 화면별 페이지 |
| `src/twin/` | 3D 트윈. `types`(스냅샷·설정), `kinematics`(델타 IK·UR FK), `sceneState`(스냅샷→장면), `interpolate`(보간) 는 React 와 무관한 순수 모듈, `Scene.tsx` 가 렌더 |
| `src/lib/` | API 호출(`X-Actor` 헤더), 상태 표기(색+아이콘+문자), 공용 훅 |
| `public/models/` | GLB·URDF 교체용 폴더(현재 프리미티브 사용) |

3D 화면은 **읽기 전용**입니다. 장비 클릭은 상세 패널만 열고, 로봇을 움직이는 조작은 없습니다.
라인 명령(기동·정지 등)은 확인 대화상자를 거쳐 `POST /api/line/commands` 로만 보냅니다.
