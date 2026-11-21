// 서버 없이(목 모드 · 정적 데모) 카메라 PiP 에 보여 줄 합성 영상.
// 서버 쪽 합성 카메라(services/simulator/factory_sim/camera.py)와 같은 장면을 라인 스냅샷으로 그립니다:
// 벨트 직물 질감(엔코더와 함께 이동) · 링 조명 주변 감광 · 공작물 그림자/모서리 반사 · 초점 흐림 · 센서 잡음.
// 검출 오버레이는 비전 서비스(annotate)와 같은 형식입니다.
import { colorHex } from './cells';
import type { LineConfig, LineSnapshot } from './types';

export const CAM_W = 300;
export const CAM_H = 200;

function sensor(snap: LineSnapshot, code: string, metric: string): number | null {
  return snap.sensors.find((s) => s.equipment_code === code && s.metric === metric)?.value ?? null;
}

function makeCanvas(w: number, h: number): HTMLCanvasElement {
  const c = document.createElement('canvas');
  c.width = w;
  c.height = h;
  return c;
}

/** 시드 고정 난수(무늬가 프레임마다 바뀌지 않게) */
function rng(seed: number): () => number {
  let s = seed;
  return () => {
    s = (s * 16807) % 2147483647;
    return s / 2147483647;
  };
}

let fabricCache: HTMLCanvasElement | null = null;
/** 벨트 직물 질감 타일(가로로 이어 붙일 수 있음) */
function fabric(): HTMLCanvasElement {
  if (fabricCache) return fabricCache;
  const c = makeCanvas(120, 120);
  const g = c.getContext('2d')!;
  const img = g.createImageData(120, 120);
  const r = rng(11);
  for (let y = 0; y < 120; y++) {
    for (let x = 0; x < 120; x++) {
      const twill = Math.sin((2 * Math.PI * (x + y)) / 6) * 3.5;
      const v = 40 + twill + (r() - 0.5) * 7;
      const i = (y * 120 + x) * 4;
      img.data[i] = img.data[i + 1] = img.data[i + 2] = v;
      img.data[i + 3] = 255;
    }
  }
  g.putImageData(img, 0, 0);
  fabricCache = c;
  return c;
}

const noiseFrames: HTMLCanvasElement[] = [];
/** 센서 잡음 프레임 4장(돌려 쓰기) */
function noise(): HTMLCanvasElement {
  if (noiseFrames.length === 0) {
    for (let k = 0; k < 4; k++) {
      const c = makeCanvas(CAM_W, CAM_H);
      const g = c.getContext('2d')!;
      const img = g.createImageData(CAM_W, CAM_H);
      for (let i = 0; i < img.data.length; i += 4) {
        const v = 128 + (Math.random() - 0.5) * 34;
        img.data[i] = img.data[i + 1] = img.data[i + 2] = v;
        img.data[i + 3] = 255;
      }
      g.putImageData(img, 0, 0);
      noiseFrames.push(c);
    }
  }
  return noiseFrames[Math.floor(Math.random() * noiseFrames.length)]!;
}

/** 렌즈 · 조명 효과: 주변 감광 + 잡음 */
function lens(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number) {
  const v = ctx.createRadialGradient(
    x + w / 2,
    y + h / 2,
    Math.min(w, h) * 0.25,
    x + w / 2,
    y + h / 2,
    Math.hypot(w, h) * 0.6,
  );
  v.addColorStop(0, 'rgba(0,0,0,0)');
  v.addColorStop(1, 'rgba(0,0,0,0.42)');
  ctx.fillStyle = v;
  ctx.fillRect(x, y, w, h);
  ctx.save();
  ctx.globalCompositeOperation = 'overlay';
  ctx.globalAlpha = 0.5;
  ctx.drawImage(noise(), 0, 0, w, h, x, y, w, h);
  ctx.restore();
}

function stamp(ctx: CanvasRenderingContext2D, text: string, ts: string) {
  ctx.font = '10px monospace';
  ctx.fillStyle = 'rgba(0,0,0,0.55)';
  ctx.fillRect(0, CAM_H - 14, CAM_W, 14);
  ctx.fillStyle = '#d8e2ee';
  ctx.textBaseline = 'bottom';
  ctx.fillText(text, 4, CAM_H - 2);
  const t = ts.slice(11, 19);
  ctx.fillText(t, CAM_W - ctx.measureText(t).width - 4, CAM_H - 2);
}

/** 카메라 A: 컨베이어 상부 하향 영상 + 검출 결과(회전 사각형, ID, 각도). */
/** #rrggbb 밝기 조절 */
function shade(hex: string, k: number): string {
  const n = parseInt(hex.slice(1), 16);
  const c = (v: number) => Math.max(0, Math.min(255, Math.round(v * k)));
  return `rgb(${c((n >> 16) & 255)},${c((n >> 8) & 255)},${c(n & 255)})`;
}

export function drawCameraA(ctx: CanvasRenderingContext2D, snap: LineSnapshot, cfg: LineConfig) {
  const [x0, x1] = cfg.camera_a.fov_x;
  const [y0] = cfg.camera_a.fov_y;
  const s = CAM_W / (x1 - x0);
  const light = snap.line.state === 'RUNNING' || snap.line.state === 'PAUSED' ? 1 : 0.4;

  // 벨트 직물(엔코더만큼 이동)
  const tile = fabric();
  const travel = (snap.conveyor.encoder / cfg.conveyor.encoder_counts_per_m) * s;
  const off = travel % tile.width;
  for (let u = off - tile.width; u < CAM_W; u += tile.width) {
    for (let v = 0; v < CAM_H; v += tile.height) ctx.drawImage(tile, u, v);
  }

  const len = cfg.workpiece.length * s;
  const wid = cfg.workpiece.width * s;
  const inView = snap.workpieces.filter((w) => w.x > x0 - 0.05 && w.x < x1 + 0.05);
  for (const w of inView) {
    const u = (w.x - x0) * s;
    const v = (w.y - y0) * s;
    ctx.save();
    ctx.translate(u, v);
    ctx.rotate((w.theta_deg * Math.PI) / 180);
    // 그림자 → 면(조명 방향 기울기) → 모서리 반사
    ctx.shadowColor = 'rgba(0,0,0,0.55)';
    ctx.shadowBlur = 5;
    ctx.shadowOffsetX = 2;
    ctx.shadowOffsetY = 2.5;
    const face = ctx.createLinearGradient(-len / 2, -wid / 2, len / 2, wid / 2);
    const base = w.color && w.color !== 'WHT' ? colorHex(w.color) : null;
    face.addColorStop(0, base ? shade(base, 0.92) : '#dcdcd6');
    face.addColorStop(1, base ? shade(base, 0.78) : '#c4c4be');
    ctx.fillStyle = face;
    ctx.fillRect(-len / 2, -wid / 2, len, wid);
    ctx.shadowColor = 'transparent';
    ctx.strokeStyle = 'rgba(255,255,255,0.55)';
    ctx.lineWidth = 0.8;
    ctx.strokeRect(-len / 2 + 0.8, -wid / 2 + 0.8, len - 1.6, wid - 1.6);
    ctx.restore();
  }
  lens(ctx, 0, 0, CAM_W, CAM_H);
  if (light < 1) {
    ctx.fillStyle = `rgba(0,0,0,${1 - light})`;
    ctx.fillRect(0, 0, CAM_W, CAM_H);
  }

  // 검출 오버레이: 시야 안에 완전히 들어온 공작물만 검출(가장자리는 미검출)
  for (const w of inView) {
    if (w.x < x0 + 0.02 || w.x > x1 - 0.02) continue;
    const u = (w.x - x0) * s;
    const v = (w.y - y0) * s;
    const color = w.state === 'TARGETED' ? '#ffb020' : '#33dd66';
    ctx.save();
    ctx.translate(u, v);
    ctx.rotate((w.theta_deg * Math.PI) / 180);
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.5;
    ctx.strokeRect(-len / 2 - 2, -wid / 2 - 2, len + 4, wid + 4);
    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.lineTo(len / 2 + 6, 0);
    ctx.stroke();
    ctx.restore();
    ctx.fillStyle = color;
    ctx.font = '10px monospace';
    ctx.textBaseline = 'top';
    ctx.fillText(`#${w.id} ${w.theta_deg.toFixed(0)}°`, u - len / 2, v + wid / 2 + 4);
  }
  stamp(ctx, `CAM-A 검출 ${inView.length}`, snap.ts);
}

// ------------------------------------------------------------ 카메라 B (예지보전, 용도별 타일)
export const PDM_PURPOSE_LABEL: Record<string, string> = {
  belt_tracking: '벨트 사행',
  pad_inspection: '흡착 패드',
  belt_wear: '벨트 마모',
  motor_thermal: '모터 열화상',
};

type Tile = (ctx: CanvasRenderingContext2D, x: number, w: number, snap: LineSnapshot) => string;

const tileBelt: Tile = (ctx, x, w, snap) => {
  const offset = sensor(snap, 'CONV-01', 'belt_offset') ?? 0;
  const frame = ctx.createLinearGradient(x, 0, x + w, 0);
  frame.addColorStop(0, '#b4b4b4');
  frame.addColorStop(0.5, '#9c9c9c');
  frame.addColorStop(1, '#b4b4b4');
  ctx.fillStyle = frame;
  ctx.fillRect(x, 0, w, CAM_H);
  const beltW = w * 0.6;
  const left = x + (w - beltW) / 2 + offset * (w / 80);
  ctx.save();
  ctx.beginPath();
  ctx.rect(left, 0, beltW, CAM_H);
  ctx.clip();
  const tile = fabric();
  for (let u = left; u < left + beltW; u += tile.width)
    for (let v = 0; v < CAM_H; v += tile.height) ctx.drawImage(tile, u, v);
  ctx.restore();
  ctx.strokeStyle = '#33dd66';
  ctx.setLineDash([4, 3]);
  ctx.beginPath();
  ctx.moveTo(x + w / 2, 0);
  ctx.lineTo(x + w / 2, CAM_H);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.strokeStyle = Math.abs(offset) > 2 ? '#ff5555' : '#ffb020';
  ctx.beginPath();
  ctx.moveTo(left + beltW / 2, 0);
  ctx.lineTo(left + beltW / 2, CAM_H);
  ctx.stroke();
  return `사행 ${offset.toFixed(1)} mm`;
};

const tilePad: Tile = (ctx, x, w, snap) => {
  const contamination = sensor(snap, 'DELTA-01', 'pad_contamination') ?? 0;
  ctx.fillStyle = '#1c1c1c';
  ctx.fillRect(x, 0, w, CAM_H);
  const cx = x + w / 2;
  const cy = CAM_H / 2;
  const r = Math.min(w, CAM_H) * 0.36;
  const g = ctx.createRadialGradient(cx - r * 0.2, cy - r * 0.2, r * 0.1, cx, cy, r);
  g.addColorStop(0, '#e0e0de');
  g.addColorStop(0.85, '#b9b9b6');
  g.addColorStop(1, '#8e8e8b');
  ctx.fillStyle = g;
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = 'rgba(58,56,52,0.92)';
  const rand = rng(7);
  const target = (Math.max(0, contamination) / 100) * Math.PI * r * r;
  for (let covered = 0; covered < target;) {
    const sr = 2 + rand() * 4;
    const ang = rand() * Math.PI * 2;
    const dist = rand() * (r - sr - 2);
    ctx.beginPath();
    ctx.arc(cx + dist * Math.cos(ang), cy + dist * Math.sin(ang), sr, 0, Math.PI * 2);
    ctx.fill();
    covered += Math.PI * sr * sr * 0.85;
  }
  return `오염 ${contamination.toFixed(1)} %`;
};

const tileWear: Tile = (ctx, x, w, snap) => {
  const wear = sensor(snap, 'CONV-01', 'belt_wear') ?? 0;
  const tile = fabric();
  for (let u = x; u < x + w; u += tile.width)
    for (let v = 0; v < CAM_H; v += tile.height) ctx.drawImage(tile, u, v);
  ctx.fillStyle = 'rgba(150,150,146,0.85)';
  const rand = rng(Math.round(wear * 10) + 7);
  const target = (wear / 100) * w * CAM_H;
  for (let covered = 0; covered < target;) {
    const ln = 10 + rand() * 25;
    const th = 1 + rand() * 2.5;
    ctx.beginPath();
    ctx.ellipse(x + rand() * w, rand() * CAM_H, ln, th, (rand() - 0.5) * 0.25, 0, Math.PI * 2);
    ctx.fill();
    covered += Math.PI * ln * th * 0.8;
  }
  return `마모 ${wear.toFixed(1)} %`;
};

const INFERNO = ['#000004', '#320a5e', '#781c6d', '#bc3754', '#ed6925', '#fbb61a', '#fcffa4'];
function thermalColor(c: number): string {
  const k = Math.max(0, Math.min(1, (c - 20) / 100)) * (INFERNO.length - 1);
  return INFERNO[Math.round(k)]!;
}
const tileThermal: Tile = (ctx, x, w, snap) => {
  const body = sensor(snap, 'CONV-01', 'temp') ?? 30;
  const hot = sensor(snap, 'CONV-01', 'motor_hotspot') ?? body;
  ctx.fillStyle = thermalColor(24);
  ctx.fillRect(x, 0, w, CAM_H);
  ctx.save();
  ctx.filter = 'blur(4px)';
  ctx.fillStyle = thermalColor(body);
  ctx.fillRect(x + w * 0.16, CAM_H * 0.3, w * 0.56, CAM_H * 0.42);
  ctx.beginPath();
  ctx.arc(x + w * 0.8, CAM_H * 0.51, CAM_H * 0.1, 0, Math.PI * 2);
  ctx.fill();
  const g = ctx.createRadialGradient(x + w * 0.68, CAM_H * 0.5, 1, x + w * 0.68, CAM_H * 0.5, 22);
  g.addColorStop(0, thermalColor(hot));
  g.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = g;
  ctx.fillRect(x, 0, w, CAM_H);
  ctx.restore();
  return `최고 ${hot.toFixed(1)} °C`;
};

const TILES: Record<string, Tile> = {
  belt_tracking: tileBelt,
  pad_inspection: tilePad,
  belt_wear: tileWear,
  motor_thermal: tileThermal,
};

/** 카메라 B: 설정한 용도(camera_b.purposes)마다 타일 하나 */
export function drawCameraB(ctx: CanvasRenderingContext2D, snap: LineSnapshot, cfg: LineConfig) {
  const purposes = (cfg.camera_b.purposes ?? ['belt_tracking', 'pad_inspection']).filter(
    (p) => p in TILES,
  );
  ctx.fillStyle = '#05080c';
  ctx.fillRect(0, 0, CAM_W, CAM_H);
  const n = Math.max(1, purposes.length);
  const w = CAM_W / n;
  purposes.forEach((p, i) => {
    const x = i * w;
    ctx.save();
    ctx.beginPath();
    ctx.rect(x, 0, w, CAM_H);
    ctx.clip();
    const text = TILES[p]!(ctx, x, w, snap);
    if (p !== 'motor_thermal') lens(ctx, x, 0, w, CAM_H);
    ctx.fillStyle = 'rgba(0,0,0,0.55)';
    ctx.fillRect(x, 0, w, 28);
    ctx.font = '10px sans-serif';
    ctx.textBaseline = 'top';
    ctx.fillStyle = '#ffffff';
    ctx.fillText(PDM_PURPOSE_LABEL[p] ?? p, x + 4, 3);
    ctx.fillText(text, x + 4, 15);
    ctx.restore();
    if (i > 0) {
      ctx.fillStyle = '#000';
      ctx.fillRect(x - 0.5, 0, 1, CAM_H);
    }
  });
  stamp(ctx, `CAM-B 예지보전 · 용도 ${purposes.length}`, snap.ts);
}
