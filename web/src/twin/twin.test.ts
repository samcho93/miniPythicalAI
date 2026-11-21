import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { DEFAULT_LINE_CONFIG as cfg, mergeLineConfig } from './config';
import {
  interpolateSnapshots,
  RENDER_DELAY_MS,
  pushSnapshot,
  sampleBuffer,
  type TimedSnapshot,
} from './interpolate';
import { deltaIk, dist, urFk, urIk } from './kinematics';
import { MockLine } from './mockSource';
import { equipmentLevel, estimateTriangles, toSceneState } from './sceneState';
import type { LineSnapshot, Vec3 } from './types';

const sample = JSON.parse(
  readFileSync(new URL('../../../docs/samples/line_snapshot.json', import.meta.url), 'utf-8'),
) as LineSnapshot;

describe('씬 상태 변환', () => {
  it('계약 예시 스냅샷을 장면 상태로 바꾼다', () => {
    const s = toSceneState(sample, cfg);
    expect(s.pieces).toHaveLength(3);
    expect(s.pieces.filter((p) => p.targeted).map((p) => p.id)).toEqual([56]);
    expect(s.pieces[0]!.pos[2]).toBeCloseTo(cfg.conveyor.belt_z + cfg.workpiece.height / 2);
    expect(s.stationBox.slots).toHaveLength(2);
    expect(s.stationBox.full).toBe(false);
    expect(s.urPickBox.visible).toBe(true);
    expect(s.crate.stack).toHaveLength(2);
    expect(s.heldPiece).not.toBeNull();
    expect(s.beltTravel).toBeCloseTo(8.1234);
  });

  it('박스 슬롯과 적재함 적층 수가 수량을 따른다', () => {
    for (let n = 0; n <= 4; n++) {
      const snap = { ...sample, box: { ...sample.box, station_count: n } };
      const s = toSceneState(snap, cfg);
      expect(s.stationBox.slots).toHaveLength(n);
      expect(s.stationBox.full).toBe(n === 4);
    }
    for (let n = 0; n <= 5; n++) {
      const snap = { ...sample, crate: { ...sample.crate, count: n } };
      const stack = toSceneState(snap, cfg).crate.stack;
      expect(stack).toHaveLength(n);
      if (n > 1) expect(stack[n - 1]![2]).toBeGreaterThan(stack[n - 2]![2]);
    }
    // 슬롯은 박스 안쪽에 나란히 놓인다
    const full = toSceneState({ ...sample, box: { ...sample.box, station_count: 4 } }, cfg);
    const xs = full.stationBox.slots.map((p) => p[0]);
    expect(Math.max(...xs) - Math.min(...xs)).toBeLessThan(cfg.box.size[0]);
    expect(new Set(full.stationBox.slots.map((p) => p[1])).size).toBe(1);
  });

  it('수량이 범위를 벗어나도 용량 안으로 제한한다', () => {
    const s = toSceneState(
      {
        ...sample,
        box: { ...sample.box, station_count: 9 },
        crate: { ...sample.crate, count: 99 },
      },
      cfg,
    );
    expect(s.stationBox.slots).toHaveLength(4);
    expect(s.crate.stack).toHaveLength(5);
  });

  it('설비 표시 수준은 예지보전과 센서 상태 중 높은 쪽', () => {
    expect(equipmentLevel(sample, 'CONV-01')).toBe('WARNING');
    expect(equipmentLevel(sample, 'DELTA-01')).toBe('NORMAL');
    const worse = {
      ...sample,
      sensors: sample.sensors.map((x) =>
        x.metric === 'vacuum' ? { ...x, status: 'CRITICAL' as const } : x,
      ),
    };
    expect(equipmentLevel(worse, 'DELTA-01')).toBe('CRITICAL');
  });

  it('삼각형 예산(20만) 안에 든다', () => {
    expect(estimateTriangles(64)).toBeLessThan(200_000);
  });

  it('서버 설정 일부만 와도 기본값과 병합한다', () => {
    const merged = mergeLineConfig({ CRATE_CAPACITY: 3, conveyor: { speed_mps: 0.1 } });
    expect(merged.CRATE_CAPACITY).toBe(3);
    expect(merged.conveyor.speed_mps).toBe(0.1);
    expect(merged.conveyor.width).toBe(cfg.conveyor.width);
    expect(mergeLineConfig(null)).toBe(cfg);
  });
});

describe('델타 역기구학', () => {
  const targets: Record<string, Vec3> = {
    home: cfg.delta.home,
    pickNear: [cfg.delta.pick_window_x[0], -0.055, cfg.conveyor.belt_z + cfg.workpiece.height],
    pickFar: [cfg.delta.pick_window_x[1], 0.055, cfg.conveyor.belt_z + cfg.workpiece.height],
    slot0: [
      cfg.box.station_pos[0] + cfg.box.slots[0]![0],
      cfg.box.station_pos[1],
      cfg.box.stand_z + 0.02,
    ],
    slot3: [
      cfg.box.station_pos[0] + cfg.box.slots[3]![0],
      cfg.box.station_pos[1],
      cfg.box.stand_z + 0.02,
    ],
  };

  it.each(Object.entries(targets))('%s 위치에 도달한다', (_name, target) => {
    const pose = deltaIk(target, cfg.delta);
    expect(pose.reachable).toBe(true);
    for (const arm of pose.arms) {
      expect(dist(arm.shoulder, arm.elbow)).toBeCloseTo(cfg.delta.geometry.upper_arm, 6);
      expect(dist(arm.elbow, arm.wrist)).toBeCloseTo(cfg.delta.geometry.forearm, 6);
      expect(arm.elbow[2]).toBeLessThanOrEqual(cfg.delta.base[2] + cfg.delta.geometry.upper_arm);
    }
  });

  it('닿지 않는 위치는 reachable=false 로 표시한다', () => {
    expect(deltaIk([0.75, 0, -1], cfg.delta).reachable).toBe(false);
  });
});

describe('UR 순기구학·역기구학', () => {
  it('영 자세에서 링크 길이가 DH 값과 같다', () => {
    const p = urFk([0, 0, 0, 0, 0, 0], cfg.ur).points;
    expect(p).toHaveLength(7);
    expect(dist(p[0]!, p[1]!)).toBeCloseTo(cfg.ur.dh.d1);
    expect(dist(p[1]!, p[2]!)).toBeCloseTo(Math.abs(cfg.ur.dh.a2));
    expect(dist(p[2]!, p[3]!)).toBeCloseTo(Math.abs(cfg.ur.dh.a3));
  });

  it('박스 픽 위치와 적재함 각 단에 툴을 수직으로 내려 닿는다', () => {
    const boxTop = cfg.box.stand_z + cfg.box.size[2];
    const targets: Vec3[] = [[cfg.box.ur_pick_pos[0], cfg.box.ur_pick_pos[1], boxTop]];
    for (let level = 0; level < cfg.CRATE_CAPACITY; level++)
      targets.push([
        cfg.crate.pos[0],
        cfg.crate.pos[1],
        cfg.crate.floor_z + (level + 1) * cfg.box.size[2],
      ]);
    for (const target of targets) {
      const q = urIk(target, cfg.ur);
      expect(q, `IK 실패: ${target.join(', ')}`).not.toBeNull();
      const pose = urFk(q!, cfg.ur);
      expect(dist(pose.tcp, target)).toBeLessThan(1e-3);
      expect(pose.toolAxis[2]).toBeLessThan(-0.999);
      for (const point of pose.points.slice(1)) expect(point[2]).toBeGreaterThan(0);
    }
  });
});

describe('보간', () => {
  const a = sample;
  const b: LineSnapshot = {
    ...sample,
    seq: sample.seq + 1,
    conveyor: { ...sample.conveyor, encoder: sample.conveyor.encoder + 100 },
    workpieces: sample.workpieces.map((w) => ({ ...w, x: w.x + 0.01 })),
    delta: { ...sample.delta, x: sample.delta.x + 0.02, state: 'RELEASE' },
    ur: { ...sample.ur, joints: sample.ur.joints.map((q) => q + 0.1) },
  };

  it('수치는 선형 보간하고 이산 상태는 앞 값을 유지한다', () => {
    const m = interpolateSnapshots(a, b, 0.5);
    expect(m.workpieces[0]!.x).toBeCloseTo(a.workpieces[0]!.x + 0.005);
    expect(m.delta.x).toBeCloseTo(a.delta.x + 0.01);
    expect(m.delta.state).toBe('TO_PLACE');
    expect(m.ur.joints[0]).toBeCloseTo(a.ur.joints[0]! + 0.05);
    expect(m.conveyor.encoder).toBeCloseTo(a.conveyor.encoder + 50);
    expect(interpolateSnapshots(a, b, 0)).toBe(a);
  });

  it('박스 교체가 끝나는 순간 만재 박스가 거꾸로 미끄러지지 않는다', () => {
    const leaving: LineSnapshot = {
      ...sample,
      box: { ...sample.box, station_state: 'LEAVING', station_x: cfg.box.ur_pick_pos[0] },
    };
    const filled: LineSnapshot = {
      ...sample,
      box: {
        ...sample.box,
        station_state: 'FILLING',
        station_x: cfg.box.station_pos[0],
        ur_pick_present: true,
      },
    };
    for (const t of [0.25, 0.5, 0.9])
      expect(interpolateSnapshots(leaving, filled, t).box.station_x).toBe(cfg.box.ur_pick_pos[0]);
  });

  it('10Hz 스냅샷을 60fps 로 보간해도 이송 중 박스는 앞으로만 움직인다', () => {
    const line = new MockLine(cfg, 3);
    const buffer: TimedSnapshot[] = [];
    let lastX: number | null = null;
    let backward = 0;
    let leavingFrames = 0;
    for (let ms = 0; ms < 120_000; ms += 1000 / 60) {
      if (Math.floor(ms / 100) !== Math.floor((ms - 1000 / 60) / 100)) {
        line.step(0.1);
        pushSnapshot(buffer, { t: ms, snap: line.snapshot() });
      }
      const snap = sampleBuffer(buffer, ms - RENDER_DELAY_MS);
      if (!snap) continue;
      const scene = toSceneState(snap, cfg);
      if (scene.stationBox.leaving) {
        leavingFrames++;
        if (lastX !== null && scene.stationBox.pos[0] < lastX - 1e-9) backward++;
        lastX = scene.stationBox.pos[0];
      } else {
        lastX = null;
      }
    }
    expect(leavingFrames).toBeGreaterThan(100);
    expect(backward).toBe(0);
  });

  it('버퍼에서 렌더 시각의 스냅샷을 고른다', () => {
    const buffer: TimedSnapshot[] = [];
    expect(sampleBuffer(buffer, 0)).toBeNull();
    pushSnapshot(buffer, { t: 1000, snap: a });
    pushSnapshot(buffer, { t: 1100, snap: b });
    expect(sampleBuffer(buffer, 900)).toBe(a);
    expect(sampleBuffer(buffer, 1200)).toBe(b);
    expect(sampleBuffer(buffer, 1050)!.delta.x).toBeCloseTo(a.delta.x + 0.01);
    for (let i = 0; i < 40; i++) pushSnapshot(buffer, { t: 1200 + i, snap: b });
    expect(buffer.length).toBeLessThanOrEqual(12);
  });
});

describe('목(mock) 라인', () => {
  it('공급 → 박스 4개 → UR 적재 → 출고가 반복된다', () => {
    const line = new MockLine(cfg);
    let maxBox = 0;
    let maxCrate = 0;
    let sawHoldingBox = false;
    let sawShipping = false;
    for (let i = 0; i < 20 * 400; i++) {
      line.step(0.05);
      if (i % 2) continue;
      const s = line.snapshot();
      maxBox = Math.max(maxBox, s.box.station_count);
      maxCrate = Math.max(maxCrate, s.crate.count);
      sawHoldingBox ||= s.ur.holding_box;
      sawShipping ||= s.crate.state === 'SHIPPING';
      expect(s.box.station_count).toBeLessThanOrEqual(cfg.BOX_CAPACITY);
      expect(s.crate.count).toBeLessThanOrEqual(cfg.CRATE_CAPACITY);
      const scene = toSceneState(s, cfg);
      expect(scene.delta.reachable).toBe(true);
      const held = scene.ur.heldBox;
      if (held) {
        expect(held[2]).toBeGreaterThan(0);
        // 적재함 충돌 회피: 박스가 적재함 테두리보다 낮으면 적재함 안쪽(벽 사이)에 수직으로 들어가 있어야 함
        const [cx, cy] = cfg.crate.pos;
        const [bx, by, bh] = cfg.box.size;
        const rim = cfg.crate.floor_z - 0.005 + cfg.crate.size[2];
        const nearX = Math.abs(held[0] - cx) < cfg.crate.size[0] / 2 + bx / 2;
        const nearY = Math.abs(held[1] - cy) < cfg.crate.size[1] / 2 + by / 2;
        if (nearX && nearY && held[2] - bh / 2 < rim) {
          expect(Math.abs(held[0] - cx)).toBeLessThan(2e-3);
          expect(Math.abs(held[1] - cy)).toBeLessThan(2e-3);
        }
      }
    }
    const end = line.snapshot();
    expect(maxBox).toBe(cfg.BOX_CAPACITY);
    expect(maxCrate).toBe(cfg.CRATE_CAPACITY);
    expect(sawHoldingBox).toBe(true);
    expect(sawShipping).toBe(true);
    expect(end.line.counters.crates_shipped).toBeGreaterThanOrEqual(1);
    expect(end.line.counters.good).toBeGreaterThan(end.line.counters.defect * 5);
  });
});

describe('박스 교체', () => {
  it('공급 컨베이어는 멈추지 않고, 빈 박스가 만재 박스와 함께 이동한다', () => {
    const line = new MockLine(cfg);
    const pitch = cfg.box.station_pos[0] - cfg.box.infeed_pos[0];
    let lastEnc = -1;
    let exchanges = 0;
    let prev = 'FILLING';
    for (let i = 0; i < 20 * 300; i++) {
      line.step(0.05);
      const s = line.snapshot();
      expect(s.conveyor.encoder).toBeGreaterThan(lastEnc); // 매 스텝 벨트가 움직임
      lastEnc = s.conveyor.encoder;
      const scene = toSceneState(s, cfg);
      if (s.box.station_state === 'LEAVING') {
        expect(scene.infeedBox.pos[0]).toBeCloseTo(scene.stationBox.pos[0] - pitch, 6);
        // 매거진의 새 빈 박스도 같은 간격으로 함께 나옴
        expect(scene.feedBox.pos[0]).toBeCloseTo(scene.stationBox.pos[0] - 2 * pitch, 6);
      } else {
        expect(scene.feedBox.pos[0]).toBeCloseTo(cfg.box.infeed_pos[0] - pitch, 6);
      }
      if (prev === 'LEAVING' && s.box.station_state === 'FILLING') exchanges++;
      prev = s.box.station_state;
    }
    const c = line.snapshot().line.counters;
    expect(exchanges).toBeGreaterThanOrEqual(30);
    expect(c.defect).toBeLessThanOrEqual(c.infeed * 0.05);
  });
});

describe('UR3 URDF', () => {
  it('URDF 관절 체인이 DH 순기구학(urFk)과 같은 툴 끝 위치를 준다', async () => {
    const THREE = await import('three');
    const text = readFileSync(
      new URL('../../public/models/ur3/ur3.urdf', import.meta.url),
      'utf-8',
    );
    const joints = [...text.matchAll(/<joint name="(\w+)" type="(\w+)">([\s\S]*?)<\/joint>/g)].map(
      (m) => {
        const body = m[3]!;
        const o = /<origin xyz="([^"]+)" rpy="([^"]+)"/.exec(body)!;
        const nums = (s: string) => s.trim().split(/\s+/).map(Number) as [number, number, number];
        return { name: m[1]!, type: m[2]!, xyz: nums(o[1]!), rpy: nums(o[2]!) };
      },
    );
    expect(joints.map((j) => j.name)).toEqual([
      'shoulder_pan_joint',
      'shoulder_lift_joint',
      'elbow_joint',
      'wrist_1_joint',
      'wrist_2_joint',
      'wrist_3_joint',
      'tool_joint',
    ]);
    const urCfg = { ...cfg.ur, base_yaw_deg: 0, base: [0, 0, 0] as Vec3 };
    for (const q of [
      [0, 0, 0, 0, 0, 0],
      [0.3, -1.2, 1.1, -1.4, -1.57, 0.4],
      [-2.1, -0.6, -1.9, 0.7, 1.2, -2.5],
    ]) {
      const m = new THREE.Matrix4();
      joints.forEach((j, i) => {
        const t = new THREE.Matrix4()
          .makeRotationFromEuler(new THREE.Euler(j.rpy[0], j.rpy[1], j.rpy[2], 'ZYX'))
          .setPosition(j.xyz[0], j.xyz[1], j.xyz[2]);
        m.multiply(t);
        if (j.type === 'revolute') m.multiply(new THREE.Matrix4().makeRotationZ(q[i]!));
      });
      const tip = new THREE.Vector3().setFromMatrixPosition(m);
      const ref = urFk(q, urCfg).tcp;
      expect(dist([tip.x, tip.y, tip.z], ref)).toBeLessThan(1e-6);
    }
  });
});
