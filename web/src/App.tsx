import { lazy, Suspense, useState } from 'react';
import { Navigate, NavLink, Route, Routes } from 'react-router-dom';
import { getActor, setActor } from './lib/api';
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
          ⓘ 정적 데모입니다. 백엔드(ERP·MES·라인 API)가 연결되어 있지 않아 라인 3D 는 브라우저 안의
          시뮬레이션 데이터로 움직이고, 대시보드·ERP·MES 는 &ldquo;연결 끊김&rdquo;으로 표시됩니다.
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
