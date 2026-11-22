// HTML 브로셔 → PDF(A4) · 쪽 미리보기 PNG.  node scripts/promo-pdf.mjs <brochure.html> <out.pdf> [미리보기 폴더]
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { chromium } from '@playwright/test';

const [src, out, previews] = process.argv.slice(2).map((p) => p && resolve(p));
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL ?? 'msedge' });
try {
  const page = await browser.newPage();
  await page.goto(pathToFileURL(src).href, { waitUntil: 'networkidle' });
  await page.emulateMedia({ media: 'print' });
  await page.pdf({ path: out, format: 'A4', printBackground: true, preferCSSPageSize: true });
  console.log('pdf', out);
  if (previews) {
    mkdirSync(previews, { recursive: true });
    await page.emulateMedia({ media: 'screen' });
    await page.setViewportSize({ width: 794, height: 1123 });
    const pages = await page.locator('section.page').all();
    for (let i = 0; i < pages.length; i++) {
      await pages[i].screenshot({ path: `${previews}/page_${i + 1}.png`, scale: 'css' });
    }
    console.log('previews', pages.length);
  }
} finally {
  await browser.close();
}
