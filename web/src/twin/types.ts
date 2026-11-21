// LineSnapshot — 기준 정의: services/common/factory_common/twin.py
export type LineStateName = 'IDLE' | 'READY' | 'RUNNING' | 'PAUSED' | 'ERROR';
export type PdmLevel = 'NORMAL' | 'WARNING' | 'CRITICAL';

export interface Counters {
  infeed: number;
  good: number;
  defect: number;
  box_count: number;
  crate_count: number;
  crate_target: number;
  crates_shipped: number;
}

export interface LineStatus {
  state: LineStateName;
  error_code: number;
  error_text: string;
  auto_mode: boolean;
  counters: Counters;
  interlocks: { estop_ok: boolean; door_ok: boolean; air_ok: boolean; ur_protective_stop: boolean };
  lamps: { green: boolean; yellow: boolean; red: boolean; buzzer: boolean };
}

export interface Workpiece {
  id: number;
  x: number;
  y: number;
  theta_deg: number;
  state: 'TRACKED' | 'TARGETED';
  /** 제품 색(cells.COLORS 키), 없으면 흰색 */
  color?: string | null;
}

export type DeltaStateName =
  'IDLE' | 'TO_PICK' | 'GRIP' | 'TO_PLACE' | 'RELEASE' | 'RETURN' | 'FAULT';

export interface DeltaState {
  state: DeltaStateName;
  x: number;
  y: number;
  z: number;
  vacuum_on: boolean;
  holding_id: number | null;
  holding_theta_deg: number;
}

export interface BoxState {
  station_state: 'ABSENT' | 'ARRIVING' | 'FILLING' | 'FULL' | 'LEAVING';
  station_x: number;
  station_count: number;
  ur_pick_present: boolean;
}

export interface UrState {
  joints: number[];
  program_state: 'STOPPED' | 'PLAYING' | 'PAUSED';
  program_name: string;
  safety: 'NORMAL' | 'PROTECTIVE_STOP' | 'EMERGENCY_STOP' | 'UNKNOWN';
  busy: boolean;
  holding_box: boolean;
  /** 2지 그리퍼 상태(없거나 UNKNOWN 이면 holding_box 로 대신) */
  gripper?: 'OPEN' | 'CLOSING' | 'CLOSED' | 'OPENING' | 'UNKNOWN';
  joint_currents: number[];
  joint_temps: number[];
}

export interface CrateState {
  state: 'EMPTY' | 'LOADING' | 'FULL' | 'SHIPPING';
  count: number;
  capacity: number;
  x: number;
  present: boolean;
}

export interface SensorValue {
  equipment_code: string;
  metric: string;
  value: number;
  unit: string;
  status: PdmLevel;
}

export interface PdmAlertBrief {
  id: number;
  equipment_code: string;
  level: PdmLevel;
  message: string;
}

export interface ProductInfo {
  item_code: string;
  color: string;
  color_name: string;
  hex: string;
}

export interface LineSnapshot {
  ts: string;
  seq: number;
  line_id: string;
  /** 설비 번호(1~4) */
  cell_no?: number;
  product?: ProductInfo | null;
  work_order_no?: string | null;
  hw_mode: 'sim' | 'real';
  line: LineStatus;
  conveyor: { running: boolean; speed_mps: number; encoder: number };
  workpieces: Workpiece[];
  delta: DeltaState;
  box: BoxState;
  ur: UrState;
  crate: CrateState;
  sensors: SensorValue[];
  pdm: { level: PdmLevel; equipment_levels: Record<string, PdmLevel>; alerts: PdmAlertBrief[] };
}

/** 공장 전체(사용 중인 설비 전부) — WS /api/line/ws?all=1 */
export interface FactorySnapshot {
  ts: string;
  cell_count: number;
  max_cells: number;
  cells: LineSnapshot[];
}

export interface CellBrief {
  cell_no: number;
  line_id: string;
  active: boolean;
  state: LineStateName;
  product: ProductInfo | null;
  work_order_no: string | null;
}

export type Vec2 = [number, number];
export type Vec3 = [number, number, number];

// config/line.yaml (GET /api/line/config)
export interface LineConfig {
  line_id: string;
  BOX_CAPACITY: number;
  CRATE_CAPACITY: number;
  conveyor: {
    equipment_code: string;
    x_start: number;
    x_end: number;
    y_center: number;
    width: number;
    belt_z: number;
    speed_mps: number;
    encoder_counts_per_m: number;
  };
  workpiece: { length: number; width: number; height: number; feed_pitch_m: number };
  camera_a: { equipment_code: string; position: Vec3; fov_x: Vec2; fov_y: Vec2 };
  camera_b: {
    equipment_code: string;
    position: Vec3;
    /** 예지보전 카메라 용도(belt_tracking · pad_inspection · belt_wear · motor_thermal) */
    purposes?: string[];
  };
  delta: {
    equipment_code: string;
    base: Vec3;
    home: Vec3;
    pick_window_x: Vec2;
    geometry: { base_radius: number; effector_radius: number; upper_arm: number; forearm: number };
    timing: {
      move_to_pick_s: number;
      grip_s: number;
      move_to_place_s: number;
      release_s: number;
      return_s: number;
    };
  };
  box: {
    size: Vec3;
    stand_z: number;
    infeed_pos: Vec2;
    station_pos: Vec2;
    ur_pick_pos: Vec2;
    move_time_s: number;
    slots: Vec2[];
    slot_theta_deg: number;
  };
  ur: {
    equipment_code: string;
    base: Vec3;
    base_yaw_deg: number;
    tool_length: number;
    dh: { d1: number; a2: number; a3: number; d4: number; d5: number; d6: number };
    cycle: {
      approach_s: number;
      grip_s: number;
      transfer_s: number;
      release_s: number;
      return_s: number;
    };
    program_name: string;
  };
  crate: { size: Vec3; pos: Vec2; floor_z: number; ship_to: Vec2; ship_time_s: number };
  /** MPS 실습 작업대(상판 = z 0). 아래 캐비닛에 PC · PLC */
  workbench: { x_range: Vec2; y_range: Vec2; height: number };
  models: Record<string, string | null>;
}
