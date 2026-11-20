/**
 * 정적 데모 빌드(GitHub Pages · irodmas.com 등, 백엔드 없음): VITE_DEMO=1 로 빌드하면
 * /line 은 항상 브라우저 내 목(mock) 스냅샷으로 동작하고 상단에 안내 띠를 표시합니다.
 */
export const DEMO = import.meta.env.VITE_DEMO === '1';

const ROUTES = ['dashboard', 'erp', 'mes', 'line', 'all'];

/**
 * 앱이 올라간 하위 경로(끝 '/' 없음, 루트면 '').
 * - 절대 base 빌드(VITE_BASE=/x/): 그 값을 그대로 씁니다.
 * - 상대 base 빌드(VITE_BASE=./): 같은 빌드를 여러 주소(예: samcho93.github.io/miniPythicalAI/,
 *   irodmas.com/minipythicalai/)에 올릴 수 있도록 현재 주소에서 앱 경로 앞부분을 찾습니다.
 */
export function appBase(): string {
  const base = import.meta.env.BASE_URL;
  if (base.startsWith('/')) return base.replace(/\/$/, '');
  const parts = window.location.pathname.split('/');
  const i = parts.findIndex((p) => ROUTES.includes(p));
  return (i >= 0 ? parts.slice(0, i) : parts.slice(0, -1)).join('/');
}

/** 하위 경로를 붙인 앱 내부 URL. iframe 처럼 라우터 밖에서 쓸 때 사용. */
export function appUrl(path: string): string {
  return `${appBase()}${path}`;
}
