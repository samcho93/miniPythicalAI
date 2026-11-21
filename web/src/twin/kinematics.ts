// 델타 역기구학·UR 순기구학(DH)·UR 수치 역기구학. React·three 와 무관한 순수 함수.
import type { LineConfig, Vec3 } from './types';

// ---------------------------------------------------------------- 벡터 유틸
export const add = (a: Vec3, b: Vec3): Vec3 => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
export const sub = (a: Vec3, b: Vec3): Vec3 => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
export const scale = (a: Vec3, s: number): Vec3 => [a[0] * s, a[1] * s, a[2] * s];
export const dot = (a: Vec3, b: Vec3): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
export const norm = (a: Vec3): number => Math.sqrt(dot(a, a));
export const dist = (a: Vec3, b: Vec3): number => norm(sub(a, b));
export const lerp = (a: number, b: number, t: number): number => a + (b - a) * t;
export const lerp3 = (a: Vec3, b: Vec3, t: number): Vec3 => [
  lerp(a[0], b[0], t),
  lerp(a[1], b[1], t),
  lerp(a[2], b[2], t),
];

// ---------------------------------------------------------------- 델타 로봇
export interface DeltaArm {
  shoulder: Vec3; // 고정 플레이트 쪽 관절
  elbow: Vec3; // 상완-전완 연결점
  wrist: Vec3; // 엔드이펙터 쪽 관절
  angle: number; // 상완 각도(rad, 수평 기준 아래쪽 +)
  reachable: boolean;
}

export interface DeltaPose {
  effector: Vec3;
  arms: DeltaArm[];
  reachable: boolean;
}

/** 엔드이펙터 위치 → 3개 암의 관절 위치. 암은 고정 플레이트 둘레에 120° 간격. */
export function deltaIk(effector: Vec3, cfg: LineConfig['delta']): DeltaPose {
  const { base_radius: rb, effector_radius: re, upper_arm: l1, forearm: l2 } = cfg.geometry;
  const arms: DeltaArm[] = [];
  for (let i = 0; i < 3; i++) {
    const phi = Math.PI / 2 + (i * 2 * Math.PI) / 3;
    const radial: Vec3 = [Math.cos(phi), Math.sin(phi), 0];
    const tangent: Vec3 = [-Math.sin(phi), Math.cos(phi), 0];
    const shoulder = add(cfg.base, scale(radial, rb));
    const wrist = add(effector, scale(radial, re));
    const rel = sub(wrist, shoulder);
    const er = dot(rel, radial);
    const et = dot(rel, tangent);
    const ez = rel[2];
    // 암 평면(radial-z)에서 두 원의 교점: |J| = l1, |J - (er, ez)| = sqrt(l2² - et²)
    const l2p2 = l2 * l2 - et * et;
    const d2 = er * er + ez * ez;
    const d = Math.sqrt(d2);
    let reachable = l2p2 > 0 && d > 1e-9;
    let jr = l1;
    let jz = 0;
    if (reachable) {
      const a = (l1 * l1 - l2p2 + d2) / (2 * d);
      const h2 = l1 * l1 - a * a;
      if (h2 < 0) {
        reachable = false;
        // 닿지 않으면 목표 방향으로 상완을 뻗은 자세로 표시
        jr = (er / d) * l1;
        jz = (ez / d) * l1;
      } else {
        const h = Math.sqrt(h2);
        const mr = (er / d) * a;
        const mz = (ez / d) * a;
        // 두 해 중 팔꿈치가 바깥쪽(radial 이 큰 쪽)인 해
        const s1: [number, number] = [mr + (h * ez) / d, mz - (h * er) / d];
        const s2: [number, number] = [mr - (h * ez) / d, mz + (h * er) / d];
        [jr, jz] = s1[0] >= s2[0] ? s1 : s2;
      }
    }
    const elbow = add(shoulder, add(scale(radial, jr), [0, 0, jz]));
    arms.push({ shoulder, elbow, wrist, angle: Math.atan2(-jz, jr), reachable });
  }
  return { effector, arms, reachable: arms.every((a) => a.reachable) };
}

// ---------------------------------------------------------------- UR (표준 DH)
type M4 = number[]; // 4x4 행 우선

const IDENTITY: M4 = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];

function mul(a: M4, b: M4): M4 {
  const out = new Array<number>(16).fill(0);
  for (let r = 0; r < 4; r++)
    for (let c = 0; c < 4; c++) {
      let s = 0;
      for (let k = 0; k < 4; k++) s += a[r * 4 + k]! * b[k * 4 + c]!;
      out[r * 4 + c] = s;
    }
  return out;
}

function dhMatrix(theta: number, d: number, a: number, alpha: number): M4 {
  const ct = Math.cos(theta);
  const st = Math.sin(theta);
  const ca = Math.cos(alpha);
  const sa = Math.sin(alpha);
  return [ct, -st * ca, st * sa, a * ct, st, ct * ca, -ct * sa, a * st, 0, sa, ca, d, 0, 0, 0, 1];
}

const origin = (m: M4): Vec3 => [m[3]!, m[7]!, m[11]!];
const zAxis = (m: M4): Vec3 => [m[2]!, m[6]!, m[10]!];

export interface UrPose {
  /** 베이스 원점 + 6개 관절 프레임 원점 (월드 좌표) */
  points: Vec3[];
  /** 툴 끝(흡착면) 위치 */
  tcp: Vec3;
  /** 툴 축 방향(플랜지 z) */
  toolAxis: Vec3;
  /** 플랜지 프레임 (월드, 4x4 행 우선) */
  flange: M4;
}

/** UR 순기구학. T_i = Rz(θ)·Tz(d)·Tx(a)·Rx(α), α = [π/2, 0, 0, π/2, −π/2, 0]. */
export function urFk(joints: number[], cfg: LineConfig['ur']): UrPose {
  const { d1, a2, a3, d4, d5, d6 } = cfg.dh;
  const q = (i: number) => joints[i] ?? 0;
  const yaw = (cfg.base_yaw_deg * Math.PI) / 180;
  let t: M4 = mul(
    [1, 0, 0, cfg.base[0], 0, 1, 0, cfg.base[1], 0, 0, 1, cfg.base[2], 0, 0, 0, 1],
    dhMatrix(yaw, 0, 0, 0),
  );
  const rows: [number, number, number][] = [
    [d1, 0, Math.PI / 2],
    [0, a2, 0],
    [0, a3, 0],
    [d4, 0, Math.PI / 2],
    [d5, 0, -Math.PI / 2],
    [d6, 0, 0],
  ];
  const points: Vec3[] = [origin(t)];
  rows.forEach(([d, a, alpha], i) => {
    t = mul(t, dhMatrix(q(i), d, a, alpha));
    points.push(origin(t));
  });
  const toolAxis = zAxis(t);
  return { points, tcp: add(origin(t), scale(toolAxis, cfg.tool_length)), toolAxis, flange: t };
}

function solveLinear(a: number[][], b: number[]): number[] | null {
  const n = b.length;
  const m = a.map((row, i) => [...row, b[i]!]);
  for (let c = 0; c < n; c++) {
    let p = c;
    for (let r = c + 1; r < n; r++) if (Math.abs(m[r]![c]!) > Math.abs(m[p]![c]!)) p = r;
    if (Math.abs(m[p]![c]!) < 1e-12) return null;
    [m[c], m[p]] = [m[p]!, m[c]!];
    for (let r = 0; r < n; r++) {
      if (r === c) continue;
      const f = m[r]![c]! / m[c]![c]!;
      for (let k = c; k <= n; k++) m[r]![k]! -= f * m[c]![k]!;
    }
  }
  return m.map((row, i) => row[n]! / row[i]!);
}

function ikError(joints: number[], target: Vec3, cfg: LineConfig['ur']): number[] {
  const pose = urFk(joints, cfg);
  const p = sub(target, pose.tcp);
  // 툴이 아래(−Z)를 향하도록: 방향 오차는 길이 단위에 맞춰 0.1 배
  const a = scale(sub([0, 0, -1], pose.toolAxis), 0.1);
  return [p[0], p[1], p[2], a[0], a[1], a[2]];
}

/**
 * UR 수치 역기구학(감쇠 최소자승). 툴 끝이 target 에 닿고 툴이 수직 아래를 향하는 관절각.
 * 목(mock) 애니메이션과 테스트용이며, 실제 로봇 경로 생성에는 쓰지 않습니다.
 */
export function urIk(target: Vec3, cfg: LineConfig['ur'], seed?: number[]): number[] | null {
  const yaw = (cfg.base_yaw_deg * Math.PI) / 180;
  const heading = Math.atan2(target[1] - cfg.base[1], target[0] - cfg.base[0]) - yaw;
  const seeds: number[][] = seed ? [seed] : [];
  for (const q1 of [heading + Math.PI, heading])
    for (const [q2, q3] of [
      [-1.2, -1.6],
      [-1.9, 1.6],
      [-1.57, -1.0],
    ] as const)
      seeds.push([q1, q2, q3, -1.5 * Math.PI - q2 - q3, Math.PI / 2, 0]);

  for (const start of seeds) {
    const q = [...start];
    for (let iter = 0; iter < 300; iter++) {
      const e = ikError(q, target, cfg);
      const en = Math.sqrt(e.reduce((s, v) => s + v * v, 0));
      if (en < 1e-5) {
        const elbowZ = urFk(q, cfg).points[2]![2];
        if (elbowZ > cfg.base[2] + 0.05) return q;
        break; // 팔꿈치가 바닥 아래로 가는 해는 버림
      }
      const h = 1e-6;
      const jac: number[][] = Array.from({ length: 6 }, () => new Array<number>(6).fill(0));
      for (let j = 0; j < 6; j++) {
        const qh = [...q];
        qh[j]! += h;
        const eh = ikError(qh, target, cfg);
        for (let r = 0; r < 6; r++) jac[r]![j] = (e[r]! - eh[r]!) / h;
      }
      const lambda2 = 1e-6;
      const jtj: number[][] = Array.from({ length: 6 }, (_, r) =>
        Array.from({ length: 6 }, (_, c) => {
          let s = r === c ? lambda2 : 0;
          for (let k = 0; k < 6; k++) s += jac[k]![r]! * jac[k]![c]!;
          return s;
        }),
      );
      const jte = Array.from({ length: 6 }, (_, r) => {
        let s = 0;
        for (let k = 0; k < 6; k++) s += jac[k]![r]! * e[k]!;
        return s;
      });
      const dq = solveLinear(jtj, jte);
      if (!dq) break;
      const step = Math.min(1, 0.5 / Math.max(...dq.map(Math.abs), 1e-9));
      for (let j = 0; j < 6; j++) q[j]! += dq[j]! * step;
    }
  }
  return null;
}

/**
 * 툴 끝이 p0 → p1 직선을 따라가는 관절각 목록(p0 포함, step 간격, 시간 진행은 smoothstep 분포).
 * 관절 공간 보간은 툴 끝이 곡선을 그려 적재함 벽 · 쌓인 박스와 부딪히므로 직선으로 나눠 IK 로 풉니다.
 * 시뮬레이터 SimUr.line_path 와 같은 방식입니다. 풀 수 없는 점이 있으면 null.
 */
export function urLinePath(
  p0: Vec3,
  p1: Vec3,
  cfg: LineConfig['ur'],
  seed: number[],
  step = 0.012,
): number[][] | null {
  const n = Math.max(2, Math.ceil(Math.hypot(p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]) / step));
  const out = [seed];
  let q = seed;
  for (let k = 1; k <= n; k++) {
    const a = k / n;
    const next = urIk(lerp3(p0, p1, a * a * (3 - 2 * a)), cfg, q);
    if (!next) return null;
    // 직전 자세에 가까운 해로(2π 감김 방지)
    q = next.map((v, i) => {
      const d = v - q[i]!;
      return q[i]! + d - 2 * Math.PI * Math.round(d / (2 * Math.PI));
    });
    out.push(q);
  }
  return out;
}

export { IDENTITY };
