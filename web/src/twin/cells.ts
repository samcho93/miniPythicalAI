// 설비(셀) 1~4대 — 기준 정의: services/common/factory_common/cells.py
// 설비 코드 = 역할 + 번호(CONV-02, CAM-A-03), line_id = line1~line4. 치수 · 좌표는 셀 로컬.
import type { LineConfig, Vec3 } from './types';

export const MAX_CELLS = 4;

export const ROLES = {
  LINE: { prefix: 'LINE', name: '미니공장 설비' },
  CONV: { prefix: 'CONV', name: '공급 컨베이어' },
  DELTA: { prefix: 'DELTA', name: '델타 로봇' },
  UR3: { prefix: 'UR3', name: 'UR3 협동로봇' },
  AIR: { prefix: 'AIR', name: '공압 유닛' },
  CAMA: { prefix: 'CAM-A', name: '카메라 A (공작물 검출)' },
  CAMB: { prefix: 'CAM-B', name: '카메라 B (예지보전)' },
} as const;
export type Role = keyof typeof ROLES;

const ROLE_KO: Record<Role, string> = {
  LINE: '설비',
  CONV: '컨베이어',
  DELTA: '델타 로봇',
  UR3: 'UR3',
  AIR: '공압',
  CAMA: '카메라 A',
  CAMB: '카메라 B',
};

export const eqCode = (role: Role, cell = 1): string =>
  `${ROLES[role].prefix}-${String(cell).padStart(2, '0')}`;

export function parseCode(code: string): { role: Role; cell: number } | null {
  const m = /^(.+)-(\d{2})$/.exec(code);
  if (!m) return null;
  const role = (Object.keys(ROLES) as Role[]).find((r) => ROLES[r].prefix === m[1]);
  return role ? { role, cell: Number(m[2]) } : null;
}

/** '컨베이어 #2' */
export function equipmentLabel(code: string): string {
  const p = parseCode(code);
  return p ? `${ROLE_KO[p.role]} #${p.cell}` : code;
}

export function equipmentName(code: string): string {
  const p = parseCode(code);
  return p ? `${ROLES[p.role].name} #${p.cell}` : code;
}

/** 설비 n 용 설정: line_id · 설비 코드만 바꾸고 치수 · 좌표는 그대로(셀 로컬). */
export function cellConfig(cfg: LineConfig, cell: number): LineConfig {
  return {
    ...cfg,
    line_id: `line${cell}`,
    conveyor: { ...cfg.conveyor, equipment_code: eqCode('CONV', cell) },
    delta: { ...cfg.delta, equipment_code: eqCode('DELTA', cell) },
    ur: { ...cfg.ur, equipment_code: eqCode('UR3', cell) },
    camera_a: { ...cfg.camera_a, equipment_code: eqCode('CAMA', cell) },
    camera_b: { ...cfg.camera_b, equipment_code: eqCode('CAMB', cell) },
  };
}

// ---------------------------------------------------------------- 제품(색상)
export interface ProductColor {
  key: string;
  name: string;
  hex: string;
}
export const COLORS: Record<string, ProductColor> = {
  WHT: { key: 'WHT', name: '화이트', hex: '#eef0f2' },
  RED: { key: 'RED', name: '레드', hex: '#d93a3a' },
  YEL: { key: 'YEL', name: '옐로', hex: '#f2c230' },
  GRN: { key: 'GRN', name: '그린', hex: '#2fae5b' },
  BLU: { key: 'BLU', name: '블루', hex: '#2f6fd6' },
};
export const COLOR_KEYS = Object.keys(COLORS);
export const productCode = (color: string) => `FG-BOX4-${color}`;
export const pieceCode = (color: string) => `WP-RECT-${color}`;
export function colorOfItem(code: string | null | undefined): string | null {
  const tail = code?.split('-').pop();
  return tail && tail in COLORS ? tail : null;
}
export const colorHex = (color: string | null | undefined): string =>
  (color && COLORS[color]?.hex) || COLORS.WHT!.hex;

// ---------------------------------------------------------------- 자동 배치
export interface CellPlacement {
  cell: number;
  /** 월드 좌표 오프셋(+Z 위) — 이 설비의 셀 로컬 원점이 놓이는 곳 */
  offset: Vec3;
  /** +Z 축 회전(rad). 지금 배치는 모두 0(작업대 앞면이 −Y). */
  yaw: number;
}

const GAP_X = 0.7; // 작업대 사이 통로
const AISLE_Y = 1.2; // 앞뒤 줄 사이 통로

/**
 * 설비 수에 따른 자동 배치(모두 앞면이 −Y, 작업자 쪽).
 * 1~3대: 한 줄(X 방향)로 나란히. 4대: 2×2 — 앞줄 1 · 2번, 통로 뒤 뒷줄 3 · 4번.
 */
export function cellLayout(count: number, cfg: LineConfig): CellPlacement[] {
  const [x0, x1] = cfg.workbench.x_range;
  const [y0, y1] = cfg.workbench.y_range;
  const w = x1 - x0;
  const d = y1 - y0;
  const n = Math.max(1, Math.min(MAX_CELLS, count));
  const perRow = n <= 3 ? n : 2;
  return Array.from({ length: n }, (_, i) => ({
    cell: i + 1,
    offset: [(i % perRow) * (w + GAP_X), Math.floor(i / perRow) * (d + AISLE_Y), 0] as Vec3,
    yaw: 0,
  }));
}

/** 셀 로컬 좌표 → 월드 좌표 */
export function toWorld(p: Vec3, place: CellPlacement): Vec3 {
  const c = Math.cos(place.yaw);
  const s = Math.sin(place.yaw);
  return [
    place.offset[0] + c * p[0] - s * p[1],
    place.offset[1] + s * p[0] + c * p[1],
    place.offset[2] + p[2],
  ];
}

/** 배치 전체의 XY 경계(작업대 바깥) — 시점 맞춤용 */
export function layoutBounds(places: CellPlacement[], cfg: LineConfig): [Vec3, Vec3] {
  const [x0, x1] = cfg.workbench.x_range;
  const [y0, y1] = cfg.workbench.y_range;
  const pts = places.flatMap((p) =>
    (
      [
        [x0, y0, 0],
        [x1, y0, 0],
        [x0, y1, 0],
        [x1, y1, 0],
      ] as Vec3[]
    ).map((q) => toWorld(q, p)),
  );
  const min: Vec3 = [Math.min(...pts.map((p) => p[0])), Math.min(...pts.map((p) => p[1])), 0];
  const max: Vec3 = [Math.max(...pts.map((p) => p[0])), Math.max(...pts.map((p) => p[1])), 0];
  return [min, max];
}
