import react from '@vitejs/plugin-react';
import { defineConfig, loadEnv } from 'vite';

// 기본: 단일 백엔드(factory_app, 8000)가 /api, /sim 을 모두 제공.
// VITE_ERP_TARGET / VITE_MES_TARGET 로 ERP·MES 만 다른 서버로 보낼 수 있습니다.
export default defineConfig(({ mode }) => {
  const env = { ...loadEnv(mode, process.cwd(), 'VITE_'), ...process.env };
  const api = env.VITE_API_TARGET ?? 'http://127.0.0.1:8000';
  return {
    // 하위 경로 배포(GitHub Pages: /miniPythicalAI/)는 VITE_BASE 로 지정합니다.
    base: env.VITE_BASE ?? '/',
    plugins: [react()],
    server: {
      port: Number(env.VITE_PORT ?? 5173),
      proxy: {
        '/api/erp': { target: env.VITE_ERP_TARGET ?? api, changeOrigin: true },
        '/api/mes': { target: env.VITE_MES_TARGET ?? api, changeOrigin: true },
        '/api': { target: api, changeOrigin: true, ws: true },
        '/sim': { target: api, changeOrigin: true },
      },
    },
    build: { chunkSizeWarningLimit: 1500 },
    test: { environment: 'node', include: ['src/**/*.test.ts'] },
  };
});
