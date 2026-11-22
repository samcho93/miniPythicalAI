// 3D 트윈 형상 추출(CAD 내보내기 1단계): Vite 개발 서버를 띄우고 헤드리스 브라우저로
// /line?mock=1&freeze=1&cad=1(설비 1대 · 대기 자세)을 열어 window.__twinCad(1) 결과를 JSON 으로 저장합니다.
//   node scripts/export-twin-geometry.mjs [출력.json]     (기본: ../docs/cad/twin_geometry.json)
// 다음 단계: python scripts/export_cad.py  (STEP · DXF 생성)
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';
import { createServer } from 'vite';

const here = dirname(fileURLToPath(import.meta.url));
const out = resolve(process.argv[2] ?? resolve(here, '../../docs/cad/twin_geometry.json'));
const channel = process.env.PW_CHANNEL ?? 'msedge';

const server = await createServer({
  root: resolve(here, '..'),
  server: { port: 5188, strictPort: false },
  logLevel: 'warn',
});
await server.listen();
const url = server.resolvedUrls?.local?.[0] ?? 'http://localhost:5188/';
const browser = await chromium.launch({
  channel,
  args: ['--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'],
});
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 860 } });
  page.on('pageerror', (e) => console.error('page error:', e.message));
  await page.goto(new URL('line?mock=1&freeze=1&cad=1', url).href);
  await page.waitForFunction(() => typeof window.__twinCad === 'function', null, {
    timeout: 120_000,
  });
  // UR3 메시(URDF · DAE)가 다 불러와질 때까지
  await page.waitForFunction(
    () => {
      try {
        const items = window.__twinCad(1);
        return items.filter((i) => i.group === 'UR' && i.type === 'Mesh').length >= 7;
      } catch {
        return false;
      }
    },
    null,
    { timeout: 120_000, polling: 1000 },
  );
  await page.waitForTimeout(1500); // 자세 보간이 끝나도록
  const items = await page.evaluate(() => window.__twinCad(1));
  mkdirSync(dirname(out), { recursive: true });
  writeFileSync(
    out,
    JSON.stringify({
      format: 'minifactory.twin-geometry.v1',
      units: 'm',
      frame: 'cell-local (line.yaml), +Z up',
      pose: 'standby (mock t=0)',
      created: new Date().toISOString(),
      items,
    }),
  );
  const meshTris = items
    .filter((i) => i.type === 'Mesh')
    .reduce((n, i) => n + (i.index ? i.index.length : i.positions.length / 3) / 3, 0);
  console.log(`${items.length} items (mesh triangles ${Math.round(meshTris)}) → ${out}`);
} finally {
  await browser.close();
  await server.close();
}
