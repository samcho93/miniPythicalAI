// 홍보 자료용 화면 촬영: 실제 앱(백엔드 실행 중)의 화면 스틸 + 3D 장면 움직임(프레임 캡처).
//   node scripts/promo-capture.mjs [기준 URL] [출력 폴더]
// 기본: http://localhost:5173 , ../build/promo
// 환경변수: VIEW(1920x1080) · DSF(1.5) · ONLY(line,dash,erp,mes,ai) · NOCLIPS · HEADED(실제 GPU 로 그리기)
//          SCQ(클립 JPEG 품질 92) · STEP_MS(궤도 끌기 간격 50 ms)
import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { chromium } from '@playwright/test';

const base = process.argv[2] ?? 'http://localhost:5173';
const out = resolve(process.argv[3] ?? '../build/promo');
const only = process.env.ONLY ? new Set(process.env.ONLY.split(',')) : null;
mkdirSync(`${out}/shots`, { recursive: true });
mkdirSync(`${out}/clips`, { recursive: true });

const browser = await chromium.launch({
  channel: process.env.PW_CHANNEL ?? 'msedge',
  headless: !process.env.HEADED, // HEADED=1: 실제 GPU 로 그려 클립이 끊기지 않게
  args: ['--enable-unsafe-swiftshader', '--ignore-gpu-blocklist', '--enable-gpu'],
});
const [vw, vh] = (process.env.VIEW ?? '1920x1080').split('x').map(Number);
const ctx = await browser.newContext({
  viewport: { width: vw, height: vh },
  deviceScaleFactor: Number(process.env.DSF ?? 1.5),
  locale: 'ko-KR',
});
const page = await ctx.newPage();
page.on('pageerror', (e) => console.error('page error:', e.message));
const want = (name) => !only || only.has(name);

async function go(path, wait = 2500) {
  await page.goto(new URL(path, base).href, { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(wait);
}
async function shot(name, opts = {}) {
  await page.screenshot({ path: `${out}/shots/${name}.png`, ...opts });
  console.log('shot', name);
}
async function clickText(text, opts = {}) {
  await page.getByRole('button', { name: text, exact: opts.exact ?? false }).first().click();
}
const FULL_TWIN = `
  [data-testid=twin]{position:fixed!important;inset:0!important;width:100vw!important;
    height:100vh!important;z-index:9000!important;border:0!important;border-radius:0!important}
  [data-testid=twin] .twin-overlay{display:none!important}
  [data-testid=twin] .pip-row{display:none!important}
  .cell-tag{transform:scale(1.25)}
`;

/** CDP 화면 캡처(프레임 + 시각) — 3D 움직임 클립 */
async function record(name, seconds, action) {
  if (process.env.NOCLIPS) return action(Math.min(seconds * 1000, 300));
  const dir = `${out}/clips/${name}`;
  mkdirSync(dir, { recursive: true });
  const cdp = await ctx.newCDPSession(page);
  const frames = [];
  cdp.on('Page.screencastFrame', async (f) => {
    frames.push({ data: f.data, t: f.metadata.timestamp });
    try {
      await cdp.send('Page.screencastFrameAck', { sessionId: f.sessionId });
    } catch {
      /* 끝난 뒤 도착 */
    }
  });
  await cdp.send('Page.startScreencast', {
    format: 'jpeg',
    quality: Number(process.env.SCQ ?? 92),
    maxWidth: 1920,
    maxHeight: 1080,
    everyNthFrame: 1,
  });
  const t0 = Date.now();
  await action(seconds * 1000);
  const left = seconds * 1000 - (Date.now() - t0);
  if (left > 0) await page.waitForTimeout(left);
  await cdp.send('Page.stopScreencast');
  await cdp.detach();
  const list = [];
  frames.forEach((f, i) => {
    const file = `f_${String(i).padStart(5, '0')}.jpg`;
    writeFileSync(`${dir}/${file}`, Buffer.from(f.data, 'base64'));
    const next = frames[i + 1]?.t ?? f.t + 1 / 30;
    list.push(`file '${file}'\nduration ${Math.max(0.001, next - f.t).toFixed(4)}`);
  });
  writeFileSync(`${dir}/frames.txt`, list.join('\n') + '\n');
  console.log('clip', name, frames.length, 'frames');
}

/** 3D 캔버스를 천천히 끌어 궤도 회전 */
async function orbit(ms, dx = 420, dy = 30) {
  const steps = Math.max(20, Math.round(ms / Number(process.env.STEP_MS ?? 50)));
  await page.mouse.move(960, 560);
  await page.mouse.down();
  for (let i = 1; i <= steps; i++) {
    await page.mouse.move(960 - (dx * i) / steps, 560 - (dy * i) / steps);
    await page.waitForTimeout(ms / steps);
  }
  await page.mouse.up();
}

async function preset(label) {
  await page.addStyleTag({ content: '[data-testid=twin] .twin-overlay{display:flex!important}' });
  await page.getByRole('button', { name: label, exact: true }).first().click();
  await page.addStyleTag({ content: '[data-testid=twin] .twin-overlay{display:none!important}' });
}

try {
  // ---------------- 3D 공장 라인 ----------------
  if (want('line')) {
    await go(process.env.LINE_PATH ?? '/line', 9000);
    await shot('line_page');
    await page.addStyleTag({ content: FULL_TWIN });
    await page.waitForTimeout(1500);
    await preset('공장 전체');
    await page.waitForTimeout(2500);
    await shot('twin_factory');
    await record('twin_factory', 9, (ms) => orbit(ms, 520, 40));
    await preset('설비 #1');
    await page.waitForTimeout(2500);
    await shot('twin_cell');
    await record('twin_cell', 8, (ms) => orbit(ms, 360, -20));
    await preset('델타 셀 #1');
    await page.waitForTimeout(2500);
    await shot('twin_delta');
    await record('twin_delta', 7, (ms) => orbit(ms, 220, 0));
    await preset('UR 셀 #1');
    await page.waitForTimeout(2500);
    await shot('twin_ur');
    await record('twin_ur', 8, (ms) => orbit(ms, -260, 10));
    await preset('적재·출고 #1');
    await page.waitForTimeout(2500);
    await shot('twin_crate');
  }
  // ---------------- 현장 / 대시보드 ----------------
  if (want('dash')) {
    await go('/dashboard', 4000);
    await shot('dashboard');
    await shot('dashboard_full', { fullPage: true });
    await go('/site', 9000);
    await shot('site_split');
  }
  // ---------------- ERP ----------------
  if (want('erp')) {
    await go('/erp?m=overview', 3000);
    await shot('erp_overview');
    await go('/erp?m=data', 2500);
    await clickText('예시: ERP 기준정보');
    await page.waitForTimeout(2000);
    await shot('erp_import');
    await go('/erp?m=plans', 3000);
    await shot('erp_plans');
    await go('/erp?m=pro', 3500);
    await shot('erp_pro');
    await go('/erp?m=materials', 3000);
    await shot('erp_mrp');
    await go('/erp?m=graph', 3500);
    await shot('erp_graph');
  }
  // ---------------- MES ----------------
  if (want('mes')) {
    await go('/mes?m=pro', 3000);
    await page.locator('.pro-card-head').first().click();
    await page.waitForTimeout(1200);
    await shot('mes_pro');
    await go('/mes?m=dispatch', 3000);
    await shot('mes_dispatch');
    await go('/mes?m=master', 3000);
    await shot('mes_master');
    await go('/ops', 7000);
    await shot('ops_split');
  }
  // ---------------- 예지보전 · AI ----------------
  if (want('ai')) {
    await go('/pdm', 4000);
    await shot('pdm_overview');
    await go('/pdm?m=db', 3500);
    await shot('pdm_db');
    await go('/pdm?m=ai', 2500);
    await clickText('✦ 분석하기');
    await page.waitForTimeout(4000);
    await shot('pdm_ai');
    await go('/fault-sim', 3000);
    await shot('fault_sim');
    await go('/ai-plan', 3000);
    const box = page.getByLabel('AI 에게 보낼 메시지');
    await box.fill('오늘 레드 20, 블루 15, 화이트 10 만들자');
    await box.press('Enter');
    await page.waitForTimeout(6000);
    await shot('ai_plan');
    await go('/mes?m=dispatch', 2500);
    await clickText('AI 도우미');
    await page.waitForTimeout(800);
    await clickText('지금 설비별 진행 상황은?');
    await page.waitForTimeout(4000);
    await shot('ai_assistant');
  }
} finally {
  await browser.close();
}
