// 3D 트윈 렌더 성능 측정: /line?mock=1 (보통·저품질)에서 fps·삼각형 수·드로콜을 잽니다.
//   node scripts/perf.mjs [--url http://localhost:5173] [--seconds 10] [--headed] [--assert 30]
//   PW_CHANNEL=msedge 처럼 설치된 브라우저를 지정할 수 있습니다.
// 헤드리스는 소프트웨어 렌더러(SwiftShader)일 수 있어 실제 GPU 성능보다 낮게 나옵니다.
// 목표 PC 에서는 --headed 로 측정하세요.
import { chromium } from '@playwright/test';

const arg = (name, fallback) => {
  const i = process.argv.indexOf(`--${name}`);
  return i >= 0 ? (process.argv[i + 1] ?? true) : fallback;
};
const base = arg('url', 'http://localhost:5173');
const seconds = Number(arg('seconds', 10));
const headed = process.argv.includes('--headed');
const minFps = Number(arg('assert', 0));

const browser = await chromium.launch({
  headless: !headed,
  channel: process.env.PW_CHANNEL,
  args: ['--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'],
});
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
let failed = false;

for (const [name, query] of [
  ['보통', 'mock=1'],
  ['저품질', 'mock=1&quality=low'],
]) {
  await page.goto(`${base}/line?${query}`);
  await page.waitForFunction(() => window.__twinStats?.frames > 10, null, { timeout: 60_000 });
  const samples = [];
  for (let i = 0; i < seconds; i++) {
    await page.waitForTimeout(1000);
    samples.push(await page.evaluate(() => window.__twinStats));
  }
  const fps = samples.map((s) => s.fps);
  const avg = fps.reduce((a, b) => a + b, 0) / fps.length;
  const renderer = await page.evaluate(() => {
    const gl = document.createElement('canvas').getContext('webgl');
    const ext = gl?.getExtension('WEBGL_debug_renderer_info');
    return ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : 'unknown';
  });
  const tri = Math.max(...samples.map((s) => s.triangles));
  const calls = Math.max(...samples.map((s) => s.calls));
  console.log(
    `[${name}] 평균 ${avg.toFixed(1)} fps (최저 ${Math.min(...fps)}), 삼각형 ${tri}, 드로콜 ${calls}, 렌더러: ${renderer}`,
  );
  // 저품질 모드는 15fps 로 제한하므로 fps 기준은 보통 모드에만 적용합니다.
  if (name === '보통' && minFps > 0 && avg < minFps) failed = true;
  if (tri > 200_000) failed = true;
}
await browser.close();
if (failed) {
  console.error('성능 기준 미달');
  process.exit(1);
}
