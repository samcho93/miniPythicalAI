// `?mock=1` 전용: 백엔드 없이 계약(LineSnapshot)과 같은 형태의 스냅샷을 브라우저에서 생성합니다.
// 공급 → 트래킹 픽 → 박스 4개 → UR 적재 → 적재함 만재 → 출고가 반복됩니다.
// 3D 화면 검증용 애니메이션이며 실제 라인 로직(PLC)을 대신하지 않습니다.
import { cellConfig, COLORS, productCode } from './cells';
import { lerp, lerp3, urIk, urLinePath } from './kinematics';
import type {
  DeltaStateName,
  FactorySnapshot,
  LineConfig,
  LineSnapshot,
  SensorValue,
  Vec3,
  Workpiece,
} from './types';

/** UR 이동 구간: 관절각 경로(직선 경로를 잘게 나눈 점들, 시간 분포 포함)를 일정 속도로 따라감 */
interface Segment {
  duration: number;
  path: number[][];
  onEnd?: () => void;
}

/** 작고 빠른 결정적 난수 생성기(mulberry32). */
export function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const UR_HOME = [0, -1.57, -1.2, -1.94, 1.57, 0];

export class MockLine {
  private t = 0;
  private seq = 0;
  private encoderM = 0;
  private nextSpawnAt = 0;
  private nextId = 1;
  private pieces: Workpiece[] = [];
  private counters = { infeed: 0, good: 0, defect: 0, crates_shipped: 0 };

  /** HOLD = 파지한 채 박스 교체를 기다림(스냅샷에는 TO_PLACE 로 표시) */
  private deltaState: DeltaStateName | 'HOLD' = 'IDLE';
  private deltaPos: Vec3;
  private deltaTimer = 0;
  private deltaFrom: Vec3;
  private deltaTarget: Vec3;
  private holding: Workpiece | null = null;
  private targetId: number | null = null;

  private stationState: LineSnapshot['box']['station_state'] = 'FILLING';
  private stationX: number;
  private stationCount = 0;
  private stationTimer = 0;
  private urPickPresent = false;

  private urJoints = [...UR_HOME];
  private urSegments: Segment[] = [];
  private urSegT = 0;
  private urHolding = false;

  private crateState: LineSnapshot['crate']['state'] = 'EMPTY';
  private crateCount = 0;
  private crateX: number;
  private crateTimer = 0;

  private readonly home: number[];
  private readonly ur: { home: Vec3; abovePick: Vec3; pick: Vec3; abovePlace: Vec3 };
  private readonly urPaths = new Map<string, number[][]>();

  /** 공급 위치·각도용 난수. seed 를 주면 결정적(같은 seed·같은 스텝이면 같은 상태)입니다. */
  private readonly rand: () => number;

  constructor(
    private readonly cfg: LineConfig,
    seed?: number,
    /** 생산 색(cells.COLORS 키). 없으면 흰색 */
    private readonly color: string | null = null,
  ) {
    this.rand = seed === undefined ? Math.random : mulberry32(seed);
    this.deltaPos = [...cfg.delta.home];
    this.deltaFrom = [...cfg.delta.home];
    this.deltaTarget = [...cfg.delta.home];
    this.stationX = cfg.box.station_pos[0];
    this.crateX = cfg.crate.pos[0];
    const boxH = cfg.box.size[2];
    const [px, py] = cfg.box.ur_pick_pos;
    const [cx, cy] = cfg.crate.pos;
    // 이송 높이: 들고 가는 박스 바닥이 적재함 테두리 + 3 cm 위 (시뮬레이터 ur_clear_z 와 같음)
    const clearZ = cfg.crate.floor_z + cfg.crate.size[2] + boxH + 0.03;
    this.ur = {
      home: [(px + cx) / 2, (py + cy) / 2 - 0.05, clearZ + 0.03],
      abovePick: [px, py, clearZ],
      pick: [px, py, cfg.box.stand_z + boxH],
      abovePlace: [cx, cy, clearZ],
    };
    this.home = urIk(this.ur.home, cfg.ur) ?? [...UR_HOME];
    this.urJoints = [...this.home];
  }

  /** 직선 경로(캐시). IK 가 실패하면 관절 공간 직선으로 대체 */
  private line(key: string, p0: Vec3, p1: Vec3, seed: number[]): number[][] {
    let path = this.urPaths.get(key);
    if (!path) {
      const target = urIk(p1, this.cfg.ur, seed) ?? seed;
      path = urLinePath(p0, p1, this.cfg.ur, seed) ?? [seed, target];
      this.urPaths.set(key, path);
    }
    return path;
  }

  /** 한 단 적재 사이클의 구간들(픽 → 들어 올림 → 테두리 위 수평 이송 → 수직 하강 → 놓기 → 복귀) */
  private urCycle(level: number): Segment[] {
    const { cfg, ur } = this;
    const c = cfg.ur.cycle;
    const place: Vec3 = [
      ur.abovePlace[0],
      ur.abovePlace[1],
      cfg.crate.floor_z + (level + 1) * cfg.box.size[2],
    ];
    const last = (p: number[][]) => p[p.length - 1]!;
    const toPick = this.line('h-ap', ur.home, ur.abovePick, this.home);
    const down = this.line('ap-p', ur.abovePick, ur.pick, last(toPick));
    const up = this.line('p-ap', ur.pick, ur.abovePick, last(down));
    const transfer = this.line('ap-ac', ur.abovePick, ur.abovePlace, last(up));
    const lower = this.line(`ac-c${level}`, ur.abovePlace, place, last(transfer));
    const raise = this.line(`c${level}-ac`, place, ur.abovePlace, last(lower));
    const back = this.line('ac-h', ur.abovePlace, ur.home, last(raise));
    const hold = (q: number[]) => [q, q];
    return [
      { duration: c.approach_s * 0.6, path: toPick },
      { duration: c.approach_s * 0.4, path: down },
      {
        duration: c.grip_s,
        path: hold(last(down)),
        onEnd: () => {
          this.urHolding = true;
          this.urPickPresent = false;
        },
      },
      { duration: c.transfer_s * 0.25, path: up },
      { duration: c.transfer_s * 0.45, path: transfer },
      { duration: c.transfer_s * 0.3, path: lower },
      {
        duration: c.release_s,
        path: hold(last(lower)),
        onEnd: () => {
          this.urHolding = false;
          this.crateCount++;
          this.crateState = this.crateCount >= cfg.CRATE_CAPACITY ? 'FULL' : 'LOADING';
        },
      },
      { duration: c.return_s * 0.4, path: raise },
      { duration: c.return_s * 0.6, path: back },
    ];
  }

  /** 공급 컨베이어는 박스 교체 중에도 멈추지 않습니다(PLC: CONV_RUN = RUNNING). */
  private beltRunning(): boolean {
    return true;
  }

  /** 박스가 적재 위치에 있고 자리가 남았는지(델타 배치 가능) */
  private boxReady(): boolean {
    return this.stationState === 'FILLING' && this.stationCount < this.cfg.BOX_CAPACITY;
  }

  /** 시뮬레이션 경과 시간(초) */
  get time(): number {
    return this.t;
  }

  /** 지금까지 출고된 적재함 수 */
  get cratesShipped(): number {
    return this.counters.crates_shipped;
  }

  step(dt: number): void {
    const { cfg } = this;
    this.t += dt;
    const v = cfg.conveyor.speed_mps;

    // --- 컨베이어·공급(카메라 시야에서부터 추적 표시)
    if (this.beltRunning()) {
      this.encoderM += v * dt;
      for (const p of this.pieces) p.x += v * dt;
      if (this.encoderM >= this.nextSpawnAt) {
        this.nextSpawnAt = this.encoderM + cfg.workpiece.feed_pitch_m * (0.8 + this.rand() * 0.4);
        this.pieces.push({
          id: this.nextId++,
          x: cfg.camera_a.fov_x[0] + 0.02,
          y: (this.rand() * 2 - 1) * 0.05,
          theta_deg: Math.round((this.rand() * 180 - 90) * 10) / 10,
          state: 'TRACKED',
        });
        this.counters.infeed++;
      }
    }
    const before = this.pieces.length;
    this.pieces = this.pieces.filter((p) => p.x < cfg.conveyor.x_end);
    this.counters.defect += before - this.pieces.length;

    this.stepDelta(dt);
    this.stepBox(dt);
    this.stepUr(dt);
    this.stepCrate(dt);
  }

  private stepDelta(dt: number): void {
    const { cfg } = this;
    const tm = cfg.delta.timing;
    const v = cfg.conveyor.speed_mps;
    const pickZ = cfg.conveyor.belt_z + cfg.workpiece.height;
    const [w0, w1] = cfg.delta.pick_window_x;
    const begin = (state: DeltaStateName | 'HOLD', target: Vec3) => {
      this.deltaState = state;
      this.deltaTimer = 0;
      this.deltaFrom = [...this.deltaPos];
      this.deltaTarget = target;
    };
    const target = this.pieces.find((p) => p.id === this.targetId);

    switch (this.deltaState) {
      case 'IDLE': {
        const lead = v * tm.move_to_pick_s;
        const cand = [...this.pieces]
          .sort((a, b) => b.x - a.x)
          .find((p) => p.x + lead >= w0 && p.x + lead + v * tm.grip_s <= w1);
        if (cand) {
          this.targetId = cand.id;
          begin('TO_PICK', [cand.x + lead, cand.y, pickZ]);
        }
        break;
      }
      case 'TO_PICK': {
        this.deltaTimer += dt;
        const a = Math.min(1, this.deltaTimer / tm.move_to_pick_s);
        this.deltaPos = lerp3(this.deltaFrom, this.deltaTarget, a);
        if (a >= 1) {
          if (!target) begin('RETURN', [...cfg.delta.home]);
          else begin('GRIP', this.deltaTarget);
        }
        break;
      }
      case 'GRIP': {
        this.deltaTimer += dt;
        if (target) this.deltaPos = [target.x, target.y, pickZ];
        if (this.deltaTimer >= tm.grip_s) {
          if (target) {
            this.holding = target;
            this.pieces = this.pieces.filter((p) => p.id !== target.id);
          }
          this.targetId = null;
          // 박스 교체 중이면 이동 높이로 들어 올려 대기(HOLD), 박스가 오면 배치
          begin('HOLD', [this.deltaPos[0], this.deltaPos[1], pickZ + 0.08]);
        }
        break;
      }
      case 'HOLD': {
        this.deltaTimer += dt;
        const a = Math.min(1, this.deltaTimer / 0.08);
        this.deltaPos = lerp3(this.deltaFrom, this.deltaTarget, a);
        if (a >= 1 && this.boxReady()) {
          const slot = cfg.box.slots[this.stationCount] ?? [0, 0];
          begin('TO_PLACE', [
            cfg.box.station_pos[0] + slot[0],
            cfg.box.station_pos[1] + slot[1],
            cfg.box.stand_z + 0.003 + cfg.workpiece.height,
          ]);
        }
        break;
      }
      case 'TO_PLACE': {
        this.deltaTimer += dt;
        const a = Math.min(1, this.deltaTimer / tm.move_to_place_s);
        const p = lerp3(this.deltaFrom, this.deltaTarget, a);
        p[2] += Math.sin(a * Math.PI) * 0.08; // 박스 벽을 넘는 호 궤적
        this.deltaPos = p;
        if (this.holding)
          this.holding.theta_deg = lerp(this.holding.theta_deg, cfg.box.slot_theta_deg, a);
        if (a >= 1) begin('RELEASE', this.deltaTarget);
        break;
      }
      case 'RELEASE': {
        this.deltaTimer += dt;
        if (this.deltaTimer >= tm.release_s) {
          if (this.holding) {
            this.holding = null;
            this.stationCount++;
            this.counters.good++;
          }
          begin('RETURN', [...cfg.delta.home]);
        }
        break;
      }
      case 'RETURN': {
        this.deltaTimer += dt;
        const a = Math.min(1, this.deltaTimer / tm.return_s);
        this.deltaPos = lerp3(this.deltaFrom, this.deltaTarget, a);
        if (a >= 1) this.deltaState = 'IDLE';
        break;
      }
      default:
        break;
    }
  }

  private stepBox(dt: number): void {
    const { cfg } = this;
    const move = cfg.box.move_time_s;
    if (this.stationState === 'FILLING' && this.stationCount >= cfg.BOX_CAPACITY) {
      this.stationState = 'FULL';
    } else if (this.stationState === 'FULL' && !this.urPickPresent) {
      // 인덱스 이송 1회: 만재 박스 → UR 픽 위치, 빈 박스 → 적재 위치가 함께 이동
      this.stationState = 'LEAVING';
      this.stationTimer = 0;
    } else if (this.stationState === 'LEAVING') {
      this.stationTimer += dt;
      const a = Math.min(1, this.stationTimer / move);
      this.stationX = lerp(cfg.box.station_pos[0], cfg.box.ur_pick_pos[0], a);
      if (a >= 1) {
        this.urPickPresent = true;
        this.stationState = 'FILLING';
        this.stationCount = 0;
        this.stationX = cfg.box.station_pos[0];
      }
    }
  }

  private stepUr(dt: number): void {
    const { cfg } = this;
    const idle = this.urSegments.length === 0;
    const crateReady = this.crateState === 'EMPTY' || this.crateState === 'LOADING';
    if (idle && this.urPickPresent && crateReady && this.crateCount < cfg.CRATE_CAPACITY) {
      this.urSegments = this.urCycle(this.crateCount);
      this.urSegT = 0;
    }
    const cur = this.urSegments[0];
    if (!cur) return;
    this.urSegT += dt;
    const a = Math.min(1, this.urSegT / cur.duration);
    const f = a * (cur.path.length - 1);
    const i = Math.min(Math.floor(f), cur.path.length - 2);
    const q0 = cur.path[i]!;
    const q1 = cur.path[i + 1]!;
    this.urJoints = q0.map((q, j) => lerp(q, q1[j] ?? q, f - i));
    if (a >= 1) {
      cur.onEnd?.();
      this.urSegments.shift();
      this.urSegT = 0;
    }
  }

  private stepCrate(dt: number): void {
    const { cfg } = this;
    if (this.crateState === 'FULL' && this.urSegments.length === 0) {
      this.crateState = 'SHIPPING';
      this.crateTimer = 0;
    } else if (this.crateState === 'SHIPPING') {
      this.crateTimer += dt;
      const a = Math.min(1, this.crateTimer / cfg.crate.ship_time_s);
      this.crateX = lerp(cfg.crate.pos[0], cfg.crate.ship_to[0], a);
      if (a >= 1) {
        this.crateState = 'EMPTY';
        this.crateCount = 0;
        this.crateX = cfg.crate.pos[0];
        this.counters.crates_shipped++;
      }
    }
  }

  private sensors(): SensorValue[] {
    const n = (amp: number) => (Math.random() - 0.5) * amp;
    const run = this.beltRunning() ? 1 : 0;
    const s = (
      equipment_code: string,
      metric: string,
      value: number,
      unit: string,
    ): SensorValue => ({
      equipment_code,
      metric,
      value: Math.round(value * 1000) / 1000,
      unit,
      status: 'NORMAL',
    });
    return [
      s('CONV-01', 'vib_rms', 0.02 + 0.13 * run + n(0.01), 'g'),
      s('CONV-01', 'current', 0.2 + 1.2 * run + n(0.05), 'A'),
      s('CONV-01', 'temp', 40 + n(0.3), '°C'),
      s('CONV-01', 'belt_offset', 0.4 + n(0.2), 'mm'),
      s('CONV-01', 'belt_wear', 3.2 + n(0.3), '%'),
      s('CONV-01', 'motor_hotspot', 42 + 6 * run + n(0.4), '°C'),
      s('DELTA-01', 'current', this.deltaState === 'IDLE' ? 0.8 : 1.7 + n(0.1), 'A'),
      s('DELTA-01', 'temp', 38 + n(0.3), '°C'),
      s('DELTA-01', 'vacuum', this.holding ? -69 + n(1) : 0, 'kPa'),
      s('DELTA-01', 'pick_fail_rate', 0, '%'),
      s('DELTA-01', 'pad_contamination', 1.2 + n(0.2), '%'),
      s('AIR-01', 'pressure', 0.6 + n(0.01), 'MPa'),
      s('UR3-01', 'current_max', this.urSegments.length ? 1.4 + n(0.2) : 0.3, 'A'),
      s('UR3-01', 'temp_max', 32 + n(0.3), '°C'),
    ];
  }

  snapshot(): LineSnapshot {
    const { cfg } = this;
    const urBusy = this.urSegments.length > 0;
    const cellNo = Number(/^line(\d+)$/.exec(cfg.line_id)?.[1] ?? 1);
    const c = this.color ? COLORS[this.color] : undefined;
    return {
      ts: new Date().toISOString(),
      seq: this.seq++,
      line_id: cfg.line_id,
      cell_no: cellNo,
      product: c
        ? { item_code: productCode(c.key), color: c.key, color_name: c.name, hex: c.hex }
        : null,
      work_order_no: c ? `WO-MOCK-${cellNo}` : null,
      hw_mode: 'sim',
      line: {
        state: 'RUNNING',
        error_code: 0,
        error_text: '',
        auto_mode: true,
        counters: {
          ...this.counters,
          box_count: this.stationCount,
          crate_count: this.crateCount,
          crate_target: cfg.CRATE_CAPACITY,
        },
        interlocks: { estop_ok: true, door_ok: true, air_ok: true, ur_protective_stop: false },
        lamps: { green: true, yellow: false, red: false, buzzer: false },
      },
      conveyor: {
        running: this.beltRunning(),
        speed_mps: this.beltRunning() ? cfg.conveyor.speed_mps : 0,
        encoder: Math.round(this.encoderM * cfg.conveyor.encoder_counts_per_m),
      },
      workpieces: this.pieces.map((p) => ({
        ...p,
        state: p.id === this.targetId ? 'TARGETED' : 'TRACKED',
        color: this.color,
      })),
      delta: {
        state: this.deltaState === 'HOLD' ? 'TO_PLACE' : this.deltaState,
        x: this.deltaPos[0],
        y: this.deltaPos[1],
        z: this.deltaPos[2],
        vacuum_on: this.deltaState === 'GRIP' || this.holding !== null,
        holding_id: this.holding?.id ?? null,
        holding_theta_deg: this.holding?.theta_deg ?? 0,
      },
      box: {
        station_state: this.stationState,
        station_x: this.stationX,
        station_count: this.stationCount,
        ur_pick_present: this.urPickPresent,
      },
      ur: {
        joints: [...this.urJoints],
        program_state: urBusy ? 'PLAYING' : 'STOPPED',
        program_name: cfg.ur.program_name,
        safety: 'NORMAL',
        busy: urBusy,
        holding_box: this.urHolding,
        joint_currents: this.urJoints.map(() => (urBusy ? 0.8 : 0.2)),
        joint_temps: this.urJoints.map(() => 31),
      },
      crate: {
        state: this.crateState,
        count: this.crateCount,
        capacity: cfg.CRATE_CAPACITY,
        x: this.crateX,
        present: true,
      },
      sensors: this.sensors(),
      pdm: { level: 'NORMAL', equipment_levels: {}, alerts: [] },
    };
  }
}

/** 실시간 목 소스: hz 주기로 onSnapshot 을 호출합니다. 반환값은 정지 함수. */
export function startMockSource(
  cfg: LineConfig,
  onSnapshot: (snap: LineSnapshot) => void,
  hz = 10,
): () => void {
  const line = new MockLine(cfg);
  const sub = 5; // 스냅샷 1회당 물리 스텝 수
  const dt = 1 / hz / sub;
  onSnapshot(line.snapshot());
  const timer = setInterval(() => {
    for (let i = 0; i < sub; i++) line.step(dt);
    onSnapshot(line.snapshot());
  }, 1000 / hz);
  return () => clearInterval(timer);
}

/** 목 모드에서 설비별로 생산하는 색(설비 1~4) */
export const MOCK_COLORS = ['RED', 'BLU', 'YEL', 'GRN'];

/** 설비 count 대의 목 공장: hz 주기로 FactorySnapshot 을 보냅니다. 반환값은 정지 함수. */
export function startMockFactory(
  cfg: LineConfig,
  count: number,
  onFactory: (snap: FactorySnapshot) => void,
  hz = 10,
  /** true 면 처음(대기) 상태를 계속 보냄(시간이 흐르지 않음) */
  frozen = false,
): () => void {
  const lines = Array.from(
    { length: count },
    (_, i) => new MockLine(cellConfig(cfg, i + 1), 1000 + i * 17, MOCK_COLORS[i] ?? null),
  );
  const sub = 5;
  const dt = 1 / hz / sub;
  const emit = () =>
    onFactory({
      ts: new Date().toISOString(),
      cell_count: count,
      max_cells: 4,
      cells: lines.map((l) => l.snapshot()),
    });
  emit();
  const timer = setInterval(() => {
    if (!frozen) for (let i = 0; i < sub; i++) for (const l of lines) l.step(dt);
    emit();
  }, 1000 / hz);
  return () => clearInterval(timer);
}
