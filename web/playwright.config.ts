import { defineConfig } from '@playwright/test';

// 기본: Vite 개발 서버를 직접 띄워 /line?mock=1 등 백엔드 없이 볼 수 있는 화면을 검사합니다.
//   E2E_BASE_URL  이미 떠 있는 서버를 쓸 때 (예: http://localhost:5173)
//   PW_CHANNEL    설치된 브라우저 사용 (예: msedge, chrome). 미지정 시 Playwright 내장 Chromium
const baseURL = process.env.E2E_BASE_URL ?? 'http://localhost:5179';

export default defineConfig({
  testDir: 'e2e',
  timeout: 120_000,
  retries: 0,
  reporter: [['list']],
  outputDir: 'test-results',
  use: {
    baseURL,
    channel: process.env.PW_CHANNEL,
    viewport: { width: 1440, height: 900 },
    launchOptions: { args: ['--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] },
  },
  webServer: process.env.E2E_BASE_URL
    ? undefined
    : {
        command: 'npx vite --port 5179 --strictPort',
        url: baseURL,
        reuseExistingServer: true,
        timeout: 60_000,
      },
});
