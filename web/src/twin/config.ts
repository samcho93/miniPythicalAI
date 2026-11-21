import type { LineConfig } from './types';

/** config/line.yaml 과 같은 값의 내장 기본 설정 (/api/line/config 실패 시 사용). */
export const DEFAULT_LINE_CONFIG: LineConfig = {
  line_id: 'line1',
  BOX_CAPACITY: 4,
  CRATE_CAPACITY: 5,
  conveyor: {
    equipment_code: 'CONV-01',
    x_start: 0.0,
    x_end: 1.2,
    y_center: 0.0,
    width: 0.2,
    belt_z: 0.12,
    speed_mps: 0.08,
    encoder_counts_per_m: 10000,
  },
  workpiece: { length: 0.06, width: 0.03, height: 0.015, feed_pitch_m: 0.14 },
  camera_a: {
    equipment_code: 'CAM-A',
    position: [0.25, 0.0, 0.6],
    fov_x: [0.1, 0.4],
    fov_y: [-0.1, 0.1],
  },
  camera_b: {
    equipment_code: 'CAM-B',
    position: [0.95, -0.28, 0.4],
    purposes: ['belt_tracking', 'pad_inspection'],
  },
  delta: {
    equipment_code: 'DELTA-01',
    base: [0.75, 0.0, 0.55],
    home: [0.75, 0.0, 0.27],
    pick_window_x: [0.62, 0.88],
    geometry: { base_radius: 0.1, effector_radius: 0.03, upper_arm: 0.16, forearm: 0.4 },
    timing: {
      move_to_pick_s: 0.3,
      grip_s: 0.1,
      move_to_place_s: 0.35,
      release_s: 0.1,
      return_s: 0.25,
    },
  },
  box: {
    size: [0.16, 0.09, 0.04],
    stand_z: 0.09,
    infeed_pos: [0.45, 0.19],
    station_pos: [0.75, 0.19],
    ur_pick_pos: [1.05, 0.19],
    move_time_s: 1.5,
    slots: [
      [-0.0555, 0.0],
      [-0.0185, 0.0],
      [0.0185, 0.0],
      [0.0555, 0.0],
    ],
    slot_theta_deg: 90,
  },
  ur: {
    equipment_code: 'UR3-01',
    base: [1.1, 0.48, 0.0],
    base_yaw_deg: 0,
    tool_length: 0.05,
    dh: { d1: 0.1519, a2: -0.24365, a3: -0.21325, d4: 0.11235, d5: 0.08535, d6: 0.0819 },
    cycle: { approach_s: 1.0, grip_s: 0.3, transfer_s: 1.4, release_s: 0.3, return_s: 1.0 },
    program_name: 'box_loading.urp',
  },
  crate: {
    size: [0.2, 0.13, 0.24],
    pos: [0.78, 0.55],
    floor_z: 0.01,
    ship_to: [0.22, 0.55],
    ship_time_s: 3.0,
  },
  workbench: { x_range: [-0.2, 1.35], y_range: [-0.48, 0.8], height: 0.85 },
  models: {
    ur3: 'models/ur3/ur3.urdf',
    delta: null,
    conveyor: null,
    box: null,
    crate: null,
  },
};

/** 서버 설정을 기본값 위에 덮어씁니다(누락 키 대비, 1단계 깊이 병합). */
export function mergeLineConfig(remote: unknown): LineConfig {
  if (!remote || typeof remote !== 'object') return DEFAULT_LINE_CONFIG;
  const out: Record<string, unknown> = { ...DEFAULT_LINE_CONFIG };
  for (const [key, value] of Object.entries(remote as Record<string, unknown>)) {
    const base = out[key];
    if (
      value &&
      typeof value === 'object' &&
      !Array.isArray(value) &&
      base &&
      typeof base === 'object'
    ) {
      out[key] = { ...(base as object), ...(value as object) };
    } else if (value !== undefined && value !== null) {
      out[key] = value;
    }
  }
  return out as unknown as LineConfig;
}
