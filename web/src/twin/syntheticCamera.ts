// 서버 없이(목 모드 · 정적 데모) 카메라 PiP 에 보여 줄 합성 영상.
// 서버 쪽 합성 카메라(services/simulator/factory_sim/camera.py)와 같은 장면을
// 라인 스냅샷으로 캔버스에 그립니다. 검출 오버레이는 비전 서비스(annotate)와 같은 형식.
import type { LineConfig, LineSnapshot } from './types';

export const CAM_W = 300;
export const CAM_H = 200;

function sensor(snap: LineSnapshot, code: string, metric: string): number | null {
  return snap.sensors.find((s) => s.equipment_code === code && s.metric === metric)?.value ?? null;
}

/** 화면 잡음(필름 그레인 느낌). 프레임마다 달라 영상처럼 보이게 합니다. */
function grain(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number) {
  ctx.fillStyle = 'rgba(255,255,255,0.05)';
  for (let i = 0; i < 160; i++) {
    ctx.fillRect(x + Math.random() * w, y + Math.random() * h, 1, 1);
  }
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
export function drawCameraA(ctx: CanvasRenderingContext2D, snap: LineSnapshot, cfg: LineConfig) {
  const [x0, x1] = cfg.camera_a.fov_x;
  const [y0] = cfg.camera_a.fov_y;
  const s = CAM_W / (x1 - x0);
  const light = snap.line.state === 'RUNNING' || snap.line.state === 'PAUSED';

  // 벨트(어두운 바탕, 좌우 조명 불균일)
  const bg = ctx.createLinearGradient(0, 0, CAM_W, 0);
  bg.addColorStop(0, '#1f2226');
  bg.addColorStop(1, '#2b2f34');
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, CAM_W, CAM_H);
  // 벨트 이음매가 엔코더에 맞춰 흐름
  const pitch = 0.05 * s;
  const shift = ((snap.conveyor.encoder / cfg.conveyor.encoder_counts_per_m) * s) % pitch;
  ctx.strokeStyle = 'rgba(255,255,255,0.04)';
  for (let u = shift - pitch; u < CAM_W; u += pitch) {
    ctx.beginPath();
    ctx.moveTo(u, 0);
    ctx.lineTo(u, CAM_H);
    ctx.stroke();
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
    ctx.fillStyle = light ? '#d7d7d2' : '#5a5a58';
    ctx.fillRect(-len / 2, -wid / 2, len, wid);
    ctx.restore();
  }
  grain(ctx, 0, 0, CAM_W, CAM_H);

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

/** 카메라 B: 왼쪽 = 벨트 가장자리(사행), 오른쪽 = 델타 흡착 패드(오염). */
export function drawCameraB(ctx: CanvasRenderingContext2D, snap: LineSnapshot) {
  const half = CAM_W / 2;
  const offset = sensor(snap, 'CONV-01', 'belt_offset') ?? 0;
  const contamination = sensor(snap, 'DELTA-01', 'pad_contamination') ?? 0;

  // 벨트 사행: 밝은 프레임 사이의 어두운 벨트가 좌우로 치우침 (1 mm = 4 px)
  ctx.fillStyle = '#aaaaaa';
  ctx.fillRect(0, 0, half, CAM_H);
  const beltW = half * 0.6;
  const left = (half - beltW) / 2 + offset * 4;
  ctx.fillStyle = '#2d2d2d';
  ctx.fillRect(left, 0, beltW, CAM_H);
  ctx.strokeStyle = '#33dd66';
  ctx.setLineDash([4, 3]);
  ctx.beginPath();
  ctx.moveTo(half / 2, 0);
  ctx.lineTo(half / 2, CAM_H);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.strokeStyle = Math.abs(offset) > 2 ? '#ff5555' : '#ffb020';
  ctx.beginPath();
  ctx.moveTo(left + beltW / 2, 0);
  ctx.lineTo(left + beltW / 2, CAM_H);
  ctx.stroke();

  // 흡착 패드: 밝은 원 위 어두운 얼룩 면적 = 오염도 (얼룩 위치는 고정 시드)
  ctx.fillStyle = '#1e1e1e';
  ctx.fillRect(half, 0, half, CAM_H);
  const cx = half + half / 2;
  const cy = CAM_H / 2 - 6;
  const r = Math.min(half, CAM_H) * 0.36;
  ctx.fillStyle = '#c8c8c8';
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = '#3c3c3c';
  let seed = 7;
  const rand = () => {
    seed = (seed * 16807) % 2147483647;
    return seed / 2147483647;
  };
  const target = (Math.max(0, contamination) / 100) * Math.PI * r * r;
  for (let covered = 0; covered < target;) {
    const sr = 3 + rand() * 5;
    const ang = rand() * Math.PI * 2;
    const dist = rand() * (r - sr - 2);
    ctx.beginPath();
    ctx.arc(cx + dist * Math.cos(ang), cy + dist * Math.sin(ang), sr, 0, Math.PI * 2);
    ctx.fill();
    covered += Math.PI * sr * sr * 0.85;
  }
  grain(ctx, 0, 0, CAM_W, CAM_H);

  ctx.strokeStyle = '#000';
  ctx.beginPath();
  ctx.moveTo(half, 0);
  ctx.lineTo(half, CAM_H);
  ctx.stroke();
  ctx.font = '10px monospace';
  ctx.textBaseline = 'top';
  ctx.fillStyle = '#ffffff';
  ctx.fillText(`사행 ${offset.toFixed(1)} mm`, 4, 4);
  ctx.fillText(`패드 오염 ${contamination.toFixed(1)} %`, half + 4, 4);
  stamp(ctx, 'CAM-B 예지보전', snap.ts);
}
