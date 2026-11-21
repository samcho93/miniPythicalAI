import { lazy, Suspense, useState } from 'react';
import { Navigate, NavLink, Route, Routes } from 'react-router-dom';
import { getActor, setActor } from './lib/api';
import { resetDemo } from './demo/backend';
import { DEMO } from './lib/demo';
import { useEmbed, useTheme } from './lib/hooks';
import { DashboardPage } from './pages/DashboardPage';
import { ErpPage } from './pages/ErpPage';
import { AiPlanPage } from './pages/AiPlanPage';
import { MesPage } from './pages/MesPage';
import { PdmPage } from './pages/PdmPage';
import { SimPage } from './pages/SimPage';
import { SplitPage } from './pages/SplitPage';

// 3D(three.js)는 /line 에서만 내려받습니다.
const LinePage = lazy(() => import('./pages/LinePage'));

// 현장(대시보드 · 공장 라인)과 운영(ERP · MES)을 나눠 보여 주고, 두 화면씩 묶은 2분할을 둡니다.
const NAV = [
  {
    group: '현장',
    items: [
      { to: '/dashboard', label: '대시보드' },
      { to: '/line', label: '공장 라인' },
      { to: '/pdm', label: '예지보전' },
      { to: '/fault-sim', label: '가상 고장' },
      { to: '/site', label: '현장 2분할' },
    ],
  },
  {
    group: '운영',
    items: [
      { to: '/erp', label: 'ERP' },
      { to: '/mes', label: 'MES' },
      { to: '/ai-plan', label: 'AI 생산계획' },
      { to: '/ops', label: '운영 2분할' },
    ],
  },
];

export function App() {
  const embed = useEmbed();
  const [theme, toggleTheme] = useTheme();
  const [actor, setActorState] = useState(getActor);

  return (
    <div className={embed ? 'app embed' : 'app'}>
      {!embed && (
        <header className="topbar">
          <strong className="brand">스마트 미니팩토리</strong>
          <nav aria-label="주 메뉴">
            {NAV.map((g) => (
              <span key={g.group} className="nav-group">
                <small>{g.group}</small>
                {g.items.map((n) => (
                  <NavLink
                    key={n.to}
                    to={n.to}
                    className={({ isActive }) => (isActive ? 'active' : '')}
                  >
                    {n.label}
                  </NavLink>
                ))}
              </span>
            ))}
          </nav>
          <div className="topbar-right">
            <label className="actor">
              <span>사용자</span>
              <input
                value={actor}
                maxLength={40}
                onChange={(e) => {
                  setActorState(e.target.value);
                  setActor(e.target.value);
                }}
                aria-label="요청자 이름"
              />
            </label>
            <button type="button" onClick={toggleTheme} aria-label="밝기 모드 전환">
              {theme === 'dark' ? '☀ 밝게' : '☾ 어둡게'}
            </button>
          </div>
        </header>
      )}
      {DEMO && !embed && (
        <p className="demo-banner" role="note">
          ⓘ 정적 데모입니다. 서버 없이 브라우저 안의 데모 백엔드로 동작합니다 — 라인 시뮬레이션이
          돌면서 MES 실적 · LOT · ERP 출고가 실제처럼 쌓이고, 데이터는 이 브라우저에만 저장됩니다.
          설비 여러 대 · 생산계획서 · MRP · 디스패치 · 연동 그래프 · AI 기능은 로컬
          실행(run.bat)에서 동작합니다.{' '}
          <button
            type="button"
            className="linklike"
            onClick={() => {
              if (window.confirm('데모 데이터를 처음 상태로 되돌릴까요?')) {
                resetDemo();
                window.location.reload();
              }
            }}
          >
            데모 데이터 초기화
          </button>
        </p>
      )}
      <main>
        <Suspense fallback={<p className="state">화면을 불러오는 중…</p>}>
          <Routes>
            <Route path="/" element={<Navigate to="/dashboard" replace />} />
            <Route path="/dashboard" element={<DashboardPage />} />
            <Route path="/erp" element={<ErpPage />} />
            <Route path="/mes" element={<MesPage />} />
            <Route path="/line" element={<LinePage />} />
            <Route path="/pdm" element={<PdmPage />} />
            <Route path="/fault-sim" element={<SimPage />} />
            <Route path="/ai-plan" element={<AiPlanPage />} />
            <Route path="/site" element={<SplitPage id="site" />} />
            <Route path="/ops" element={<SplitPage id="ops" />} />
            {/* 4분할(/all)은 없앴습니다 — 현장 2분할로 안내 */}
            <Route path="/all" element={<Navigate to="/site" replace />} />
            <Route path="*" element={<p className="state">없는 화면입니다.</p>} />
          </Routes>
        </Suspense>
      </main>
    </div>
  );
}
