// LineSnapshot → 3D 장면 상태(위치·개수·표시 여부). React·three 와 무관한 순수 함수.
import { deltaIk, urFk, type DeltaPose, type UrPose } from './kinematics';
import { colorHex } from './cells';
import type { LineConfig, LineSnapshot, PdmLevel, Vec3 } from './types';

export interface PieceState {
  id: number;
  pos: Vec3;
  yaw: number; // rad, +Z 축 회전
  targeted: boolean;
  hex: string; // 공작물 색
}

export interface SceneState {
  pieces: PieceState[];
  heldPiece: { pos: Vec3; yaw: number } | null;
  delta: DeltaPose & { vacuumOn: boolean };
  /** leaving = 인덱스 이송 중(박스 컨베이어 구동) */
  stationBox: { visible: boolean; pos: Vec3; slots: Vec3[]; full: boolean; leaving: boolean };
  infeedBox: { visible: boolean; pos: Vec3 };
  /** 빈 박스 매거진 맨 아래 박스: 인덱스 이송 때 컨베이어로 나와 대기 위치로 이동 */
  feedBox: { pos: Vec3 };
  /** 라인 상태·램프·카운터(조작반 · HMI · PLC 표시등용) */
  line: LineSnapshot['line'];
  urPickBox: { visible: boolean; pos: Vec3 };
  ur: UrPose & {
    joints: number[];
    safety: LineSnapshot['ur']['safety'];
    heldBox: Vec3 | null;
    /** 그리퍼 닫힘 목표(닫는 중 포함) */
    gripClosed: boolean;
  };
  crate: { visible: boolean; pos: Vec3; stack: Vec3[]; full: boolean; shipping: boolean };
  /** 벨트 표면 이동 거리(m) — 텍스처 오프셋용 */
  beltTravel: number;
  /** 생산 중 제품 색(표시용 hex) */
  productHex: string;
  running: boolean;
}

const deg2rad = (d: number) => (d * Math.PI) / 180;
const SLOT_FLOOR = 0.003;

export function toSceneState(snap: LineSnapshot, cfg: LineConfig): SceneState {
  const wp = cfg.workpiece;
  const boxH = cfg.box.size[2];
  const pieceZ = cfg.conveyor.belt_z + wp.height / 2;

  const pieces: PieceState[] = snap.workpieces.map((w) => ({
    id: w.id,
    pos: [w.x, w.y, pieceZ],
    yaw: deg2rad(w.theta_deg),
    targeted: w.state === 'TARGETED',
    hex: colorHex(w.color ?? snap.product?.color),
  }));

  const effector: Vec3 = [snap.delta.x, snap.delta.y, snap.delta.z];
  const delta = { ...deltaIk(effector, cfg.delta), vacuumOn: snap.delta.vacuum_on };
  const heldPiece =
    snap.delta.holding_id !== null && snap.delta.holding_id !== undefined
      ? {
          pos: [effector[0], effector[1], effector[2] - wp.height / 2] as Vec3,
          yaw: deg2rad(snap.delta.holding_theta_deg),
        }
      : null;

  const stationVisible = snap.box.station_state !== 'ABSENT';
  const stationX = snap.box.station_x || cfg.box.station_pos[0];
  const stationY = cfg.box.station_pos[1];
  const count = Math.max(0, Math.min(cfg.box.slots.length, snap.box.station_count));
  const slots: Vec3[] = stationVisible
    ? cfg.box.slots
        .slice(0, count)
        .map(([dx, dy]) => [
          stationX + dx,
          stationY + dy,
          cfg.box.stand_z + SLOT_FLOOR + wp.height / 2,
        ])
    : [];

  // 빈 박스: 박스 교체(인덱스 이송) 중에는 만재 박스와 박스 간격을 유지한 채 함께 이동
  const pitch = cfg.box.station_pos[0] - cfg.box.infeed_pos[0];
  const leaving = snap.box.station_state === 'LEAVING';
  const infeedX = leaving ? stationX - pitch : cfg.box.infeed_pos[0];
  // 매거진(대기 위치 한 칸 앞)에서 새 빈 박스가 같은 간격으로 함께 나옵니다.
  const feedX = leaving ? stationX - 2 * pitch : cfg.box.infeed_pos[0] - pitch;

  const ur = urFk(snap.ur.joints, cfg.ur);
  const heldBox: Vec3 | null = snap.ur.holding_box
    ? [ur.tcp[0], ur.tcp[1], ur.tcp[2] - boxH / 2]
    : null;

  const crateX = snap.crate.x || cfg.crate.pos[0];
  const crateY = cfg.crate.pos[1];
  const crateCount = Math.max(
    0,
    Math.min(snap.crate.capacity || cfg.CRATE_CAPACITY, snap.crate.count),
  );
  const stack: Vec3[] = Array.from({ length: crateCount }, (_, i) => [
    crateX,
    crateY,
    cfg.crate.floor_z + (i + 0.5) * boxH,
  ]);

  return {
    pieces,
    heldPiece,
    delta,
    stationBox: {
      visible: stationVisible,
      pos: [stationX, stationY, cfg.box.stand_z + boxH / 2],
      slots,
      full: count >= cfg.BOX_CAPACITY,
      leaving,
    },
    feedBox: { pos: [feedX, cfg.box.infeed_pos[1], cfg.box.stand_z + boxH / 2] },
    infeedBox: {
      visible: true,
      pos: [infeedX, cfg.box.infeed_pos[1], cfg.box.stand_z + boxH / 2],
    },
    urPickBox: {
      visible: snap.box.ur_pick_present,
      pos: [cfg.box.ur_pick_pos[0], cfg.box.ur_pick_pos[1], cfg.box.stand_z + boxH / 2],
    },
    ur: {
      ...ur,
      joints: snap.ur.joints,
      safety: snap.ur.safety,
      heldBox,
      gripClosed:
        snap.ur.gripper && snap.ur.gripper !== 'UNKNOWN'
          ? snap.ur.gripper === 'CLOSING' || snap.ur.gripper === 'CLOSED'
          : snap.ur.holding_box,
    },
    crate: {
      visible: snap.crate.present,
      pos: [crateX, crateY, 0],
      stack,
      full: snap.crate.state === 'FULL' || snap.crate.state === 'SHIPPING',
      shipping: snap.crate.state === 'SHIPPING',
    },
    line: snap.line,
    beltTravel: snap.conveyor.encoder / cfg.conveyor.encoder_counts_per_m,
    productHex: snap.product?.hex ?? colorHex(null),
    running: snap.conveyor.running,
  };
}

/** 장면 삼각형 수 상한 추정(프리미티브 기준). 성능 예산 20만 이하 확인용. */
export function estimateTriangles(maxPieces: number): number {
  const box = 12;
  const cylinder = 16 * 4; // 16분할 원통
  const sphere = 12 * 8 * 2;
  const staticParts = 40 * box + 20 * cylinder;
  const delta = 3 * (2 * cylinder + 2 * sphere) + 2 * cylinder;
  const ur = 7 * cylinder + 7 * sphere + box;
  const boxes = (2 + 5) * 5 * box + 4 * box; // 박스 2 + 적층 5 (벽 5면) + 슬롯
  return staticParts + delta + ur + boxes + maxPieces * box;
}

const LEVEL_RANK: Record<PdmLevel, number> = { NORMAL: 0, WARNING: 1, CRITICAL: 2 };

/** 설비별 표시 수준: 예지보전 수준과 센서 상태 중 높은 쪽. */
export function equipmentLevel(snap: LineSnapshot, code: string): PdmLevel {
  let level: PdmLevel = snap.pdm.equipment_levels[code] ?? 'NORMAL';
  for (const s of snap.sensors)
    if (s.equipment_code === code && LEVEL_RANK[s.status] > LEVEL_RANK[level]) level = s.status;
  return level;
}
