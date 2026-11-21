import { lazy, Suspense, useState } from 'react';
import { Navigate, NavLink, Route, Routes } from 'react-router-dom';
import { getActor, setActor } from './lib/api';
import { resetDemo } from './demo/backend';
import { DEMO } from './lib/demo';
import { useEmbed, useTheme } from './lib/hooks';
import { AllPage } from './pages/AllPage';
import { DashboardPage } from './pages/DashboardPage';
import { ErpPage } from './pages/ErpPage';
import { MesPage } from './pages/MesPage';

// 3D(three.js)는 /line 에서만 내려받습니다.
const LinePage = lazy(() => import('./pages/LinePage'));

const NAV = [
  { to: '/dashboard', label: '대시보드' },
  { to: '/erp', label: 'ERP' },
  { to: '/mes', label: 'MES' },
  { to: '/line', label: '라인' },
  { to: '/all', label: '통합' },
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
            {NAV.map((n) => (
              <NavLink
                key={n.to}
                to={n.to}
                className={({ isActive }) => (isActive ? 'active' : '')}
              >
                {n.label}
              </NavLink>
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
          돌면서 MES 실적 · LOT · ERP 출고가 실제처럼 쌓이고, 데이터는 이 브라우저에만 저장됩니다.{' '}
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
            <Route path="/all" element={<AllPage />} />
            <Route path="*" element={<p className="state">없는 화면입니다.</p>} />
          </Routes>
        </Suspense>
      </main>
    </div>
  );
}
