/**
 * 정적 데모 빌드(GitHub Pages 등, 백엔드 없음): VITE_DEMO=1 로 빌드하면
 * /line 은 항상 브라우저 내 목(mock) 스냅샷으로 동작하고 상단에 안내 띠를 표시합니다.
 */
export const DEMO = import.meta.env.VITE_DEMO === '1';

/** 배포 하위 경로(예: /miniPythicalAI/)를 붙인 앱 내부 URL. iframe 처럼 라우터 밖에서 쓸 때 사용. */
export function appUrl(path: string): string {
  const base = import.meta.env.BASE_URL.replace(/\/$/, '');
  return `${base}${path}`;
}
