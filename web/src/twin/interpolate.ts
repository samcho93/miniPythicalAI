// 서버 스냅샷(약 10Hz)을 렌더 프레임에 맞춰 보간합니다. 순수 함수.
import { lerp } from './kinematics';
import type { LineSnapshot } from './types';

export interface TimedSnapshot {
  /** 수신 시각(ms, performance.now 기준) */
  t: number;
  snap: LineSnapshot;
}

/** 렌더를 이만큼 늦춰 두 스냅샷 사이를 보간합니다(ms). */
export const RENDER_DELAY_MS = 130;
const MAX_BUFFER = 12;

export function pushSnapshot(buffer: TimedSnapshot[], item: TimedSnapshot): void {
  buffer.push(item);
  if (buffer.length > MAX_BUFFER) buffer.splice(0, buffer.length - MAX_BUFFER);
}

/** 수치 필드는 선형 보간, 상태·개수 같은 이산 필드는 앞 스냅샷 값을 씁니다. */
export function interpolateSnapshots(
  a: LineSnapshot,
  b: LineSnapshot,
  alpha: number,
): LineSnapshot {
  const t = Math.max(0, Math.min(1, alpha));
  if (t === 0) return a;
  const nextById = new Map(b.workpieces.map((w) => [w.id, w]));
  return {
    ...a,
    conveyor: { ...a.conveyor, encoder: lerp(a.conveyor.encoder, b.conveyor.encoder, t) },
    workpieces: a.workpieces.map((w) => {
      const n = nextById.get(w.id);
      return n ? { ...w, x: lerp(w.x, n.x, t), y: lerp(w.y, n.y, t) } : w;
    }),
    delta: {
      ...a.delta,
      x: lerp(a.delta.x, b.delta.x, t),
      y: lerp(a.delta.y, b.delta.y, t),
      z: lerp(a.delta.z, b.delta.z, t),
    },
    // 박스 교체가 끝나는 순간(LEAVING → FILLING)에는 station_x 가 UR 픽 위치에서 적재 위치로 되돌아가므로
    // 보간하면 만재 박스가 거꾸로 미끄러져 보입니다. 상태가 같을 때만 보간합니다.
    box:
      a.box.station_state === b.box.station_state
        ? { ...a.box, station_x: lerp(a.box.station_x, b.box.station_x, t) }
        : a.box,
    ur: { ...a.ur, joints: a.ur.joints.map((q, i) => lerp(q, b.ur.joints[i] ?? q, t)) },
    // 새 적재함이 들어오는 순간(SHIPPING → EMPTY)에는 위치를 보간하지 않습니다.
    crate:
      a.crate.state === b.crate.state ? { ...a.crate, x: lerp(a.crate.x, b.crate.x, t) } : a.crate,
  };
}

/** 버퍼에서 renderTime 시점의 스냅샷을 구합니다. 버퍼가 비면 null. */
export function sampleBuffer(buffer: TimedSnapshot[], renderTime: number): LineSnapshot | null {
  const last = buffer[buffer.length - 1];
  if (!last) return null;
  if (renderTime >= last.t) return last.snap;
  for (let i = buffer.length - 2; i >= 0; i--) {
    const a = buffer[i]!;
    const b = buffer[i + 1]!;
    if (renderTime >= a.t) {
      const span = b.t - a.t;
      return interpolateSnapshots(a.snap, b.snap, span > 0 ? (renderTime - a.t) / span : 1);
    }
  }
  return buffer[0]!.snap;
}
