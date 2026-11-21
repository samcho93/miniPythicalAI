// 화면 스모크 + 스크린샷. 3D 는 목(mock) 스냅샷으로 검사하므로 백엔드가 없어도 됩니다.
// 스크린샷은 test-results/screenshots/ 에 저장됩니다(애니메이션 장면이라 픽셀 비교는 하지 않음).
import { expect, test, type Page } from '@playwright/test';

const shot = (name: string) => `test-results/screenshots/${name}.png`;

interface TwinStats {
  fps: number;
  frames: number;
  triangles: number;
  calls: number;
}

async function twinStats(page: Page): Promise<TwinStats | undefined> {
  return page.evaluate(() => (window as unknown as { __twinStats?: TwinStats }).__twinStats);
}

async function counter(page: Page, name: string): Promise<number> {
  const dd = page.locator('aside dt', { hasText: new RegExp(`^${name}$`) }).locator('+ dd');
  return Number((await dd.first().innerText()).replace(/[^\d]/g, ''));
}

test('라인 3D 트윈이 목 스냅샷으로 렌더되고 공정이 진행된다', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.goto('/line?mock=1');
  await expect(page.getByTestId('twin').locator('canvas[data-engine]')).toBeVisible();
  await expect
    .poll(async () => (await twinStats(page))?.frames ?? 0, { timeout: 30_000 })
    .toBeGreaterThan(20);
  await page.screenshot({ path: shot('line-start') });

  // 박스에 공작물이 쌓이고(양품 증가) 장면 삼각형 수가 예산 안에 있어야 합니다.
  await expect.poll(() => counter(page, '양품'), { timeout: 60_000 }).toBeGreaterThanOrEqual(5);
  // 예산: 설비(작업대) 1대당 20만 삼각형 이하. 목 모드 기본 2대.
  const cells = await page.getByRole('tablist').getByRole('tab').count();
  expect(cells).toBe(2);
  const stats = await twinStats(page);
  expect(stats!.triangles).toBeGreaterThan(500);
  expect(stats!.triangles / cells).toBeLessThan(200_000);
  await page.screenshot({ path: shot('line-running') });

  // 프리셋 시점 + 장비 상세 패널(카메라 PiP 클릭 → 선택)
  await page.getByRole('button', { name: 'UR 셀 #1' }).click();
  await page.waitForTimeout(1500);
  await page.screenshot({ path: shot('line-ur-cell') });
  await page.getByRole('button', { name: /카메라 A/ }).click();
  await expect(page.getByRole('heading', { name: /카메라 A \(공작물 검출\)/ })).toBeVisible();

  // 목 모드에서는 명령 버튼이 비활성입니다(실제 전송은 확인 대화상자를 거침).
  await expect(page.getByRole('button', { name: '기동' })).toBeDisabled();
  expect(errors).toEqual([]);
});

test('저품질 모드와 WebGL 미지원 대체 화면', async ({ page }) => {
  await page.goto('/line?mock=1&quality=low');
  await expect(page.getByText('저품질 모드')).toBeVisible();
  await expect
    .poll(async () => (await twinStats(page))?.frames ?? 0, { timeout: 30_000 })
    .toBeGreaterThan(10);
  const low = await twinStats(page);
  expect(low!.fps).toBeLessThanOrEqual(20); // 프레임 제한(15fps)

  await page.goto('/line?mock=1&nowebgl=1');
  await expect(page.getByText('WebGL 을 사용할 수 없습니다')).toBeVisible();
  await expect(page.getByTestId('fallback-table')).toContainText('적재함');
  await expect(page.locator('canvas[data-engine]')).toHaveCount(0);
});

test('/all 은 2×2 iframe 이고 제목 클릭으로 확대·복귀한다', async ({ page }) => {
  await page.goto('/all?mock=1');
  await expect(page.locator('.all-cell iframe')).toHaveCount(4);
  await expect(page.locator('.all-cell:visible')).toHaveCount(4);
  const line = page.frameLocator('iframe[title="미니공장 라인 (3D)"]');
  await expect(line.locator('canvas[data-engine]')).toBeVisible({ timeout: 30_000 });
  await expect(line.locator('.topbar')).toHaveCount(0); // embed: 내비 숨김
  await page.waitForTimeout(3000);
  await page.screenshot({ path: shot('all-grid') });

  await page.getByRole('button', { name: /미니공장 라인/ }).click();
  await expect(page.locator('.all-cell:visible')).toHaveCount(1);
  await page.screenshot({ path: shot('all-zoomed') });
  await page.getByRole('button', { name: /미니공장 라인/ }).click();
  await expect(page.locator('.all-cell:visible')).toHaveCount(4);

  // 사용자 배치: 프리셋 · 경계선(키보드) · 저장 후 새로고침해도 유지
  await page.getByRole('button', { name: '왼쪽 크게' }).click();
  await expect(page.locator('[data-cell="dashboard"]')).toHaveCSS('grid-row-start', '1');
  await expect(page.locator('[data-cell="dashboard"]')).toHaveCSS('grid-row-end', '4');
  const split = page.getByRole('separator', { name: '왼쪽 · 오른쪽 크기' });
  await split.focus();
  await page.keyboard.press('ArrowRight');
  await expect(split).toHaveAttribute('aria-valuenow', '55');
  await page.reload();
  await expect(page.getByRole('button', { name: '왼쪽 크게' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await page.screenshot({ path: shot('all-big-left') });
  await page.getByRole('button', { name: '초기화' }).click();
  await expect(page.getByRole('button', { name: '2×2' })).toHaveAttribute('aria-pressed', 'true');
});

test('백엔드가 없으면 깨지지 않고 연결 끊김을 표시한다', async ({ page, baseURL }) => {
  // /api/dashboard 가 응답하지 않는 환경(백엔드 미기동)에서만 의미가 있습니다.
  const probe = await page.request.get(`${baseURL}/api/dashboard/summary`).catch(() => null);
  test.skip(probe !== null && probe.ok(), '백엔드가 떠 있어 건너뜀');
  await page.goto('/dashboard');
  await expect(page.getByText(/연결 끊김/)).toBeVisible({ timeout: 15_000 });
  await page.goto('/line');
  await expect(page.getByText(/연결 끊김|연결 중/).first()).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText('데이터 없음').first()).toBeVisible();
});
