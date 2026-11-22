// 3D 디지털트윈 장면 (읽기 전용 시각화).
// 모델 클릭은 상세 패널을 여는 선택만 하며, 로봇을 움직이는 조작은 없습니다(불변 원칙 3).
import { Html, Line, OrbitControls } from '@react-three/drei';
import { Canvas, createPortal, useFrame, useThree } from '@react-three/fiber';
import { useEffect, useMemo, useRef, useState, type RefObject } from 'react';
import * as THREE from 'three';
import { ColladaLoader } from 'three/examples/jsm/loaders/ColladaLoader.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import URDFLoader, { type URDFRobot } from 'urdf-loader';
import type { Tone } from '../lib/format';
import { RENDER_DELAY_MS, sampleBuffer, type TimedSnapshot } from './interpolate';
import { deltaIk } from './kinematics';
import { eqCode, layoutBounds, toWorld, type CellPlacement } from './cells';
import {
  aluMat,
  CardboardShell,
  floorTex,
  Foot,
  FrlUnit,
  GearMotor,
  IndustrialCamera,
  makeBeltTexture,
  PlasticCrate,
  Profile,
  RollerConveyor,
} from './parts';
import { Block, Ctx, Dyn, useTwin, w2t, type CameraMode, type PanelAction } from './sceneKit';
import { toSceneState, type SceneState } from './sceneState';
import { exportCell, type CadItem } from './cadExport';
import { Workbench } from './Workbench';
import type { LineConfig, LineSnapshot, PdmLevel, Vec3 } from './types';

export const MAX_PIECES = 64;

export interface ViewPreset {
  id: string;
  label: string;
  /** 설비 기준 좌표(+Z 위). 장면이 선택한 설비 위치로 옮깁니다. 'factory' 는 배치 전체에 맞춤 */
  position: Vec3;
  target: Vec3;
  scope?: 'cell' | 'factory';
}

export const VIEW_PRESETS: ViewPreset[] = [
  { id: 'factory', label: '공장 전체', position: [0, 0, 0], target: [0, 0, 0], scope: 'factory' },
  { id: 'all', label: '설비', position: [1.45, -2.45, 1.45], target: [0.56, 0.16, -0.22] },
  { id: 'delta', label: '델타 셀', position: [0.42, -0.8, 0.62], target: [0.75, 0.08, 0.2] },
  { id: 'ur', label: 'UR 셀', position: [1.75, -0.4, 0.8], target: [1.0, 0.4, 0.14] },
  { id: 'ship', label: '적재·출고', position: [0.3, 1.5, 0.8], target: [0.62, 0.45, 0.06] },
  {
    id: 'panel',
    label: '제어반(PC·PLC)',
    position: [0.6, -1.2, -0.28],
    target: [0.6, 0.6, -0.42],
  },
];

export interface EquipmentLabel {
  title: string;
  lines: string[];
  level: PdmLevel;
  bubble?: string; // 예지보전 알람 말풍선
}

export interface SceneCell {
  no: number;
  cfg: LineConfig;
  place: CellPlacement;
  urSafety: string;
}

export interface TwinSceneProps {
  cfg: LineConfig;
  cells: SceneCell[];
  /** 시점 프리셋 기준 설비 */
  focus: number;
  buffersRef: RefObject<Record<number, TimedSnapshot[]>>;
  labels: Record<string, EquipmentLabel>;
  selected: string | null;
  onSelect: (code: string | null) => void;
  preset: ViewPreset;
  presetToken: number;
  low: boolean;
  active: boolean; // 탭이 보일 때만 렌더
  /** HMI 모니터 카메라 영상 출처 */
  cameraMode?: CameraMode;
  /** 조작반 버튼 클릭(확인 대화상자는 화면 쪽에서) */
  onPanel?: (cell: number, action: PanelAction) => void;
}

const LEVEL_COLOR: Record<PdmLevel, string> = {
  NORMAL: '#2f9e5b',
  WARNING: '#f0a020',
  CRITICAL: '#e5484d',
};
const LEVEL_ICON: Record<PdmLevel, string> = { NORMAL: '✔', WARNING: '▲', CRITICAL: '✖' };
const LEVEL_TONE: Record<PdmLevel, Tone> = { NORMAL: 'ok', WARNING: 'warn', CRITICAL: 'bad' };

declare global {
  interface Window {
    __twinStats?: { fps: number; frames: number; triangles: number; calls: number };
  }
}

// ------------------------------------------------------------ 프레임 구동
/** 설비 1대: 버퍼에서 렌더 시각의 스냅샷을 보간해 장면 상태를 만들고 제품 색을 맞춤 */
function CellDriver({ buffersRef }: { buffersRef: RefObject<Record<number, TimedSnapshot[]>> }) {
  const { cfg, sceneRef, cell, pieceMat, snapRef } = useTwin();
  useFrame(() => {
    const buf = buffersRef.current?.[cell];
    snapRef.current = buf?.[buf.length - 1]?.snap ?? null;
    const snap = buf ? sampleBuffer(buf, performance.now() - RENDER_DELAY_MS) : null;
    sceneRef.current = snap ? toSceneState(snap, cfg) : null;
    const hex = sceneRef.current?.productHex;
    if (hex && `#${pieceMat.color.getHexString()}` !== hex) pieceMat.color.set(hex);
  }, -1);
  return null;
}

/** CAD 내보내기 진입점: window.__twinCad(설비 번호) → 형상 목록(scripts/export_cad.py 입력) */
function CadExportHook() {
  const scene = useThree((s) => s.scene);
  useEffect(() => {
    const w = window as unknown as { __twinCad?: (cell?: number) => CadItem[] };
    w.__twinCad = (cell = 1) => exportCell(scene, cell);
    return () => {
      delete w.__twinCad;
    };
  }, [scene]);
  return null;
}

/** 렌더 통계(fps · 삼각형 · 드로콜) — 성능 측정 스크립트가 읽습니다 */
function Stats() {
  const gl = useThree((s) => s.gl);
  const stat = useRef({ frames: 0, total: 0, last: performance.now() });
  useFrame(() => {
    const s = stat.current;
    s.frames++;
    s.total++;
    const now = performance.now();
    if (now - s.last >= 1000) {
      window.__twinStats = {
        fps: Math.round((s.frames * 1000) / (now - s.last)),
        frames: s.total,
        triangles: gl.info.render.triangles,
        calls: gl.info.render.calls,
      };
      s.frames = 0;
      s.last = now;
    }
  }, -1);
  return null;
}

/** 실내 반사 환경(외부 HDR 파일 없이 RoomEnvironment 로 생성) — 알루미늄 · 유리 질감용 */
function RoomEnv() {
  const gl = useThree((s) => s.gl);
  const scene = useThree((s) => s.scene);
  useEffect(() => {
    const pmrem = new THREE.PMREMGenerator(gl);
    const env = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    scene.environment = env;
    scene.environmentIntensity = 0.7;
    return () => {
      scene.environment = null;
      env.dispose();
      pmrem.dispose();
    };
  }, [gl, scene]);
  return null;
}

/** 저품질 모드: 필요할 때만 그리되 초당 fps 회로 제한 */
function Ticker({ fps }: { fps: number }) {
  const invalidate = useThree((s) => s.invalidate);
  useEffect(() => {
    const t = setInterval(() => invalidate(), 1000 / fps);
    return () => clearInterval(t);
  }, [fps, invalidate]);
  return null;
}

function CameraRig({ preset, token }: { preset: { position: Vec3; target: Vec3 }; token: number }) {
  const camera = useThree((s) => s.camera);
  const controls = useThree((s) => s.controls) as unknown as {
    target: THREE.Vector3;
    update: () => void;
  } | null;
  const anim = useRef<{ pos: THREE.Vector3; target: THREE.Vector3; t: number } | null>(null);
  // 프리셋 값이 실제로 바뀌었거나 버튼을 다시 눌렀을 때만 이동(객체가 새로 만들어진 것만으로는 이동 안 함)
  const key = `${preset.position.join(',')}|${preset.target.join(',')}|${token}`;
  const presetRef = useRef(preset);
  presetRef.current = preset;
  useEffect(() => {
    const p = presetRef.current;
    anim.current = { pos: w2t(p.position), target: w2t(p.target), t: 0 };
  }, [key]);
  useFrame((_, dt) => {
    const a = anim.current;
    if (!a) return;
    a.t += dt;
    const k = 1 - Math.exp(-7 * Math.min(dt, 0.1));
    camera.position.lerp(a.pos, k);
    if (controls) {
      controls.target.lerp(a.target, k);
      controls.update();
    } else {
      camera.lookAt(a.target);
    }
    if (a.t > 1.5) anim.current = null;
  });
  return null;
}

// ------------------------------------------------------------ 공용 부품
const UP = new THREE.Vector3(0, 1, 0);
const tmpA = new THREE.Vector3();
const tmpB = new THREE.Vector3();
const tmpDir = new THREE.Vector3();

/** 두 점 사이를 잇는 원통 링크(매 프레임 갱신) */
function DynLink(props: {
  ends: (s: SceneState) => [Vec3, Vec3];
  radius: number;
  color: string;
  shadow?: boolean;
  metal?: boolean;
}) {
  const ref = useRef<THREE.Mesh>(null);
  const { sceneRef } = useTwin();
  useFrame(() => {
    const s = sceneRef.current;
    const m = ref.current;
    if (!s || !m) return;
    const [a, b] = props.ends(s);
    tmpA.set(a[0], a[1], a[2]);
    tmpB.set(b[0], b[1], b[2]);
    tmpDir.subVectors(tmpB, tmpA);
    const len = tmpDir.length();
    m.position.addVectors(tmpA, tmpB).multiplyScalar(0.5);
    m.scale.set(1, Math.max(len, 1e-4), 1);
    if (len > 1e-6) m.quaternion.setFromUnitVectors(UP, tmpDir.multiplyScalar(1 / len));
  });
  return (
    <mesh ref={ref} castShadow={props.shadow}>
      <cylinderGeometry args={[props.radius, props.radius, 1, 12]} />
      <meshStandardMaterial
        color={props.color}
        metalness={props.metal ? 0.75 : 0.3}
        roughness={props.metal ? 0.3 : 0.55}
      />
    </mesh>
  );
}

function DynBall(props: { at: (s: SceneState) => Vec3; radius: number; color: string }) {
  return (
    <Dyn update={(g, s) => g.position.set(...props.at(s))}>
      <mesh>
        <sphereGeometry args={[props.radius, 12, 8]} />
        <meshStandardMaterial color={props.color} metalness={0.6} roughness={0.3} />
      </mesh>
    </Dyn>
  );
}

const PIECE_COLOR = '#eef0f2';
/** 공작물: 밝은 아노다이징 알루미늄 블록 */
const PIECE_SURFACE = { metalness: 0.35, roughness: 0.4 };

/** 포장박스(골판지): children[0] = 껍데기, children[1..] = 슬롯 공작물(슬롯 수만큼) */
function PackBox({ filled }: { filled: number }) {
  const { cfg, pieceMat } = useTwin();
  const wp = cfg.workpiece;
  const h = cfg.box.size[2];
  const yaw = (cfg.box.slot_theta_deg * Math.PI) / 180;
  return (
    <>
      <CardboardShell size={cfg.box.size} />
      {cfg.box.slots.map(([dx, dy], i) => (
        <mesh
          key={i}
          visible={i < filled}
          position={[dx, dy, -h / 2 + 0.003 + wp.height / 2]}
          rotation={[0, 0, yaw]}
          castShadow
          material={pieceMat}
          userData={{ cad: 'PRODUCT', cadName: '공작물' }}
        >
          <boxGeometry args={[wp.length, wp.width, wp.height]} />
        </mesh>
      ))}
    </>
  );
}

// ------------------------------------------------------------ 컨베이어·공작물
const BELT_PATTERN_M = 0.12;

/** 벨트 컨베이어(X 방향): 프로파일 옆판 · 가이드 · 구동/종동 드럼 · 다리 · 기어드 모터 · 엔코더 */
function BeltConveyor(props: {
  x0: number;
  x1: number;
  y: number;
  width: number;
  top: number;
  travel?: (s: SceneState) => number;
  motorAt?: 'start' | 'end';
  motorSide?: -1 | 1; // 모터가 붙는 쪽(−Y / +Y)
  motorScale?: number;
  guides?: boolean;
}) {
  const { sceneRef } = useTwin();
  const { x0, x1, y, width, top } = props;
  const len = x1 - x0;
  const cx = (x0 + x1) / 2;
  const tex = useMemo(() => makeBeltTexture(len / BELT_PATTERN_M), [len]);
  useFrame(() => {
    const s = sceneRef.current;
    if (s && props.travel) tex.offset.x = -((props.travel(s) / BELT_PATTERN_M) % 1);
  });
  useEffect(() => () => tex.dispose(), [tex]);
  const drumR = Math.min(0.025, top * 0.3);
  const drumZ = top - drumR;
  const sideW = 0.022;
  const sideH = Math.min(0.05, top * 0.6);
  const sideZ = top + 0.004 - sideH / 2;
  const sideY = width / 2 + sideW / 2 + 0.003;
  const legH = sideZ - sideH / 2;
  const motorX = props.motorAt === 'start' ? x0 : x1;
  const motorSide = props.motorSide ?? -1;
  const ms = props.motorScale ?? 1;
  return (
    <group>
      {/* 벨트 윗면(움직임) · 아랫면(리턴) */}
      <mesh position={[cx, y, top]} receiveShadow>
        <planeGeometry args={[len, width]} />
        <meshStandardMaterial map={tex} roughness={0.85} />
      </mesh>
      <mesh position={[cx, y, top - 2 * drumR]} rotation={[Math.PI, 0, 0]}>
        <planeGeometry args={[len, width]} />
        <meshStandardMaterial color="#23272c" roughness={0.9} />
      </mesh>
      {/* 슬라이더 베드 */}
      <mesh position={[cx, y, top - drumR]}>
        <boxGeometry args={[len - 2 * drumR, width - 0.004, drumR * 1.6]} />
        <meshStandardMaterial color="#8e979f" metalness={0.5} roughness={0.5} />
      </mesh>
      {/* 드럼 + 감긴 벨트 */}
      {[x0, x1].map((x) => (
        <group key={x} position={[x, y, drumZ]}>
          <mesh castShadow>
            <cylinderGeometry args={[drumR, drumR, width, 24]} />
            <meshStandardMaterial color="#23272c" roughness={0.85} />
          </mesh>
          <mesh>
            <cylinderGeometry args={[0.006, 0.006, width + 2 * sideW + 0.02, 10]} />
            <meshStandardMaterial color="#d6dade" metalness={0.9} roughness={0.2} />
          </mesh>
        </group>
      ))}
      {/* 옆판 프로파일 · 가이드 */}
      {[-1, 1].map((k) => (
        <Profile key={k} size={[len + 0.05, sideW, sideH]} position={[cx, y + k * sideY, sideZ]} />
      ))}
      {props.guides &&
        [-1, 1].map((k) => (
          <mesh key={k} position={[cx, y + k * (width / 2 - 0.002), top + 0.012]} castShadow>
            <boxGeometry args={[len - 0.02, 0.005, 0.016]} />
            <meshStandardMaterial color="#f3f4f0" roughness={0.6} />
          </mesh>
        ))}
      {/* 다리 + 레벨링 풋 + 하부 가로대 */}
      {legH > 0.03 &&
        [x0 + 0.06, x1 - 0.06].flatMap((x) =>
          [-1, 1].map((k) => (
            <group key={`${x}${k}`}>
              <Profile
                size={[0.025, 0.025, legH - 0.018]}
                position={[x, y + k * sideY, (legH + 0.018) / 2]}
              />
              <Foot position={[x, y + k * sideY, 0]} />
            </group>
          )),
        )}
      {legH > 0.06 &&
        [x0 + 0.06, x1 - 0.06].map((x) => (
          <Profile key={x} size={[0.02, 2 * sideY, 0.02]} position={[x, y, 0.04]} />
        ))}
      {/* 구동 기어드 모터(출력축 → 드럼) */}
      {props.motorAt && (
        <GearMotor
          position={[motorX, y + motorSide * (sideY + 0.055 * ms), drumZ]}
          rotationZ={motorSide > 0 ? Math.PI : 0}
          scale={ms}
        />
      )}
    </group>
  );
}

function Conveyor() {
  const { cfg } = useTwin();
  const c = cfg.conveyor;
  const sideY = c.width / 2 + 0.014;
  return (
    <group>
      <BeltConveyor
        x0={c.x_start}
        x1={c.x_end}
        y={c.y_center}
        width={c.width}
        top={c.belt_z}
        travel={(s) => s.beltTravel}
        motorAt="end"
        guides
      />
      {/* 엔코더(종동 드럼 축) */}
      <group position={[c.x_start, c.y_center - sideY - 0.02, c.belt_z - 0.025]}>
        <mesh>
          <cylinderGeometry args={[0.018, 0.018, 0.03, 20]} />
          <meshStandardMaterial color="#2b2f34" metalness={0.5} roughness={0.4} />
        </mesh>
        <mesh position={[0, -0.018, 0]}>
          <cylinderGeometry args={[0.012, 0.012, 0.006, 16]} />
          <meshStandardMaterial color="#c9ced3" metalness={0.8} roughness={0.3} />
        </mesh>
      </group>
      {/* 공급 감지 광전센서(X5) */}
      <group position={[c.x_start + 0.07, c.y_center - sideY - 0.012, c.belt_z + 0.022]}>
        <mesh>
          <boxGeometry args={[0.018, 0.012, 0.03]} />
          <meshStandardMaterial color="#e7b416" roughness={0.45} />
        </mesh>
        <mesh position={[0, 0.0065, 0.004]}>
          <boxGeometry args={[0.012, 0.001, 0.01]} />
          <meshStandardMaterial color="#1b1f24" roughness={0.1} />
        </mesh>
      </group>
    </group>
  );
}

const dummy = new THREE.Object3D();
const tmpColor = new THREE.Color();
const COLOR_TARGET = new THREE.Color('#ffb020');

/** 벨트 위 공작물(인스턴싱). 다음 픽 대상은 색으로 강조 + 아래 TargetRing 으로 병행 표시 */
function Pieces() {
  const ref = useRef<THREE.InstancedMesh>(null);
  const { cfg, sceneRef } = useTwin();
  const wp = cfg.workpiece;
  useFrame(() => {
    const m = ref.current;
    if (!m) return;
    const list = sceneRef.current?.pieces ?? [];
    const n = Math.min(list.length, MAX_PIECES);
    for (let i = 0; i < n; i++) {
      const p = list[i]!;
      dummy.position.set(p.pos[0], p.pos[1], p.pos[2]);
      dummy.rotation.set(0, 0, p.yaw);
      dummy.updateMatrix();
      m.setMatrixAt(i, dummy.matrix);
      m.setColorAt(i, p.targeted ? COLOR_TARGET : tmpColor.set(p.hex));
    }
    m.count = n;
    m.instanceMatrix.needsUpdate = true;
    if (m.instanceColor) m.instanceColor.needsUpdate = true;
  });
  return (
    <instancedMesh
      ref={ref}
      args={[undefined, undefined, MAX_PIECES]}
      frustumCulled={false}
      castShadow
    >
      <boxGeometry args={[wp.length, wp.width, wp.height]} />
      <meshStandardMaterial color="#ffffff" {...PIECE_SURFACE} />
    </instancedMesh>
  );
}

function TargetRing() {
  const { cfg } = useTwin();
  return (
    <Dyn
      update={(g, s) => {
        const t = s.pieces.find((p) => p.targeted);
        g.visible = !!t;
        if (t) g.position.set(t.pos[0], t.pos[1], cfg.conveyor.belt_z + 0.002);
      }}
    >
      <mesh>
        <ringGeometry args={[0.042, 0.048, 24]} />
        <meshBasicMaterial color="#ffb020" side={THREE.DoubleSide} />
      </mesh>
    </Dyn>
  );
}

// ------------------------------------------------------------ 델타 로봇
const DELTA_PHI = [0, 1, 2].map((i) => Math.PI / 2 + (i * 2 * Math.PI) / 3);
const ROD_HALF = 0.016; // 평행 링크 간격의 절반

/** 평행 링크 한 줄: 팔꿈치 · 손목 점을 어깨 축(접선) 방향으로 k 만큼 벌림 */
const rodEnds =
  (i: number, k: number) =>
  (s: SceneState): [Vec3, Vec3] => {
    const phi = DELTA_PHI[i]!;
    const tx = -Math.sin(phi) * k;
    const ty = Math.cos(phi) * k;
    const a = s.delta.arms[i]!;
    return [
      [a.elbow[0] + tx, a.elbow[1] + ty, a.elbow[2]],
      [a.wrist[0] + tx, a.wrist[1] + ty, a.wrist[2]],
    ];
  };

const elbowAxis =
  (i: number) =>
  (s: SceneState): [Vec3, Vec3] => [rodEnds(i, ROD_HALF)(s)[0], rodEnds(i, -ROD_HALF)(s)[0]];

function DeltaRobot() {
  const { cfg, pieceMat } = useTwin();
  const d = cfg.delta;
  const wp = cfg.workpiece;
  const [bx, by, bz] = d.base;
  const R = d.geometry.base_radius;
  // 캔틸레버 프레임: 앞(−Y) 기둥 2개 + 위 사각 프레임(박스 라인 위까지). 뒤쪽은 UR 동작 공간이라 비움.
  const fx = 0.23;
  const yFront = cfg.conveyor.y_center - cfg.conveyor.width / 2 - 0.06;
  const yBack = cfg.box.station_pos[1] + cfg.box.size[1] / 2 + 0.03;
  const zTop = bz + 0.075;
  const P = 0.03;
  const shoulders = useMemo(() => deltaIk(d.home, d).arms.map((a) => a.shoulder), [d]);
  return (
    <group>
      {[-1, 1].map((k) => (
        <group key={k}>
          <Profile
            size={[P, P, zTop + P / 2]}
            position={[bx + k * fx, yFront, (zTop + P / 2) / 2]}
          />
          <mesh position={[bx + k * fx, yFront, 0.004]} material={aluMat()} receiveShadow>
            <boxGeometry args={[0.07, 0.07, 0.008]} />
          </mesh>
          <Profile
            size={[P, yBack - yFront + P, P]}
            position={[bx + k * fx, (yFront + yBack) / 2, zTop]}
          />
          {/* 모서리 보강(45°) */}
          <mesh
            position={[bx + k * fx, yFront + 0.06, zTop - 0.06]}
            rotation={[Math.PI / 4, 0, 0]}
            material={aluMat()}
            castShadow
          >
            <boxGeometry args={[0.02, 0.17, 0.02]} />
          </mesh>
        </group>
      ))}
      {[yFront, yBack].map((y) => (
        <Profile key={y} size={[2 * fx - P, P, P]} position={[bx, y, zTop]} />
      ))}
      {/* 장착판 + 로봇 몸체(육각 하우징) */}
      <mesh position={[bx, by, zTop - P / 2 - 0.006]} material={aluMat()} castShadow>
        <boxGeometry args={[2 * fx - P, 0.26, 0.012]} />
      </mesh>
      <mesh position={[bx, by, bz + 0.03]} rotation={[Math.PI / 2, 0, 0]} castShadow>
        <cylinderGeometry args={[R + 0.035, R + 0.045, 0.05, 6]} />
        <meshStandardMaterial color="#e8eaec" metalness={0.15} roughness={0.4} />
      </mesh>
      <mesh position={[bx, by, bz + 0.003]} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry args={[R + 0.046, R + 0.046, 0.006, 6]} />
        <meshStandardMaterial color="#2f6fb5" metalness={0.3} roughness={0.45} />
      </mesh>
      {/* 서보 모터 + 감속기(어깨 축 = 접선 방향) */}
      {shoulders.map((sh, i) => (
        <group key={i} position={sh} rotation={[0, 0, DELTA_PHI[i]!]}>
          {/* 감속기 하우징(축 = 로컬 Y = 접선) */}
          <mesh>
            <cylinderGeometry args={[0.02, 0.02, 0.034, 18]} />
            <meshStandardMaterial color="#9aa3ac" metalness={0.7} roughness={0.3} />
          </mesh>
          {/* 서보 모터(축 방향으로 붙음) */}
          <mesh position={[0, 0.045, 0]} castShadow>
            <boxGeometry args={[0.036, 0.056, 0.036]} />
            <meshStandardMaterial color="#25292e" metalness={0.4} roughness={0.45} />
          </mesh>
          <mesh position={[0, 0.078, 0]}>
            <boxGeometry args={[0.026, 0.012, 0.026]} />
            <meshStandardMaterial color="#14171a" roughness={0.6} />
          </mesh>
        </group>
      ))}
      {[0, 1, 2].map((i) => (
        <group key={i}>
          {/* 상완(알루미늄 주물) */}
          <DynLink
            ends={(s) => [s.delta.arms[i]!.shoulder, s.delta.arms[i]!.elbow]}
            radius={0.011}
            color="#e3e6e9"
            metal
            shadow
          />
          {/* 팔꿈치 가로 축 */}
          <DynLink ends={elbowAxis(i)} radius={0.005} color="#c0c6cc" metal />
          {/* 평행 링크(카본 로드 2개) + 볼 조인트 */}
          {[ROD_HALF, -ROD_HALF].map((k) => (
            <group key={k}>
              <DynLink ends={rodEnds(i, k)} radius={0.0035} color="#1c1e21" shadow />
              <DynBall at={(s) => rodEnds(i, k)(s)[0]} radius={0.0055} color="#c9ced3" />
              <DynBall at={(s) => rodEnds(i, k)(s)[1]} radius={0.0055} color="#c9ced3" />
            </group>
          ))}
        </group>
      ))}
      {/* 엔드이펙터: 플랫폼 + 진공 이젝터 + 벨로즈 패드 + 진공 표시등(children[0]) */}
      <Dyn
        update={(g, s) => {
          g.position.set(...s.delta.effector);
          const lamp = g.children[0] as THREE.Mesh | undefined;
          if (lamp) lamp.visible = s.delta.vacuumOn;
        }}
      >
        <mesh position={[0.016, 0.0, 0.04]}>
          <sphereGeometry args={[0.005, 10, 8]} />
          <meshBasicMaterial color="#35e06f" />
        </mesh>
        <mesh position={[0, 0, 0.022]} rotation={[Math.PI / 2, 0, 0]} castShadow>
          <cylinderGeometry
            args={[d.geometry.effector_radius + 0.012, d.geometry.effector_radius + 0.012, 0.01, 6]}
          />
          <meshStandardMaterial color="#d9dde1" metalness={0.6} roughness={0.3} />
        </mesh>
        <mesh position={[0, 0, 0.034]}>
          <boxGeometry args={[0.018, 0.014, 0.014]} />
          <meshStandardMaterial color="#2a83d6" roughness={0.45} />
        </mesh>
        {[0.0135, 0.009].map((z, i) => (
          <mesh key={z} position={[0, 0, z]} rotation={[Math.PI / 2, 0, 0]}>
            <cylinderGeometry args={[0.0085 - i * 0.001, 0.007 + i * 0.002, 0.005, 14]} />
            <meshStandardMaterial color="#2a2d31" roughness={0.85} />
          </mesh>
        ))}
        <mesh position={[0, 0, 0.003]} rotation={[Math.PI / 2, 0, 0]}>
          <cylinderGeometry args={[0.008, 0.011, 0.006, 16]} />
          <meshStandardMaterial color="#17191c" roughness={0.9} />
        </mesh>
      </Dyn>
      {/* 들고 있는 공작물 */}
      <Dyn
        update={(g, s) => {
          g.visible = !!s.heldPiece;
          if (s.heldPiece) {
            g.position.set(...s.heldPiece.pos);
            g.rotation.set(0, 0, s.heldPiece.yaw);
          }
        }}
      >
        <mesh castShadow material={pieceMat}>
          <boxGeometry args={[wp.length, wp.width, wp.height]} />
        </mesh>
      </Dyn>
    </group>
  );
}

// ------------------------------------------------------------ 박스 흐름
function BoxFlow() {
  const { cfg } = useTwin();
  const b = cfg.box;
  const pitch = b.station_pos[0] - b.infeed_pos[0];
  const feedX = b.infeed_pos[0] - pitch; // 빈 박스 매거진 위치(대기 위치 한 칸 앞)
  const x0 = feedX - b.size[0] / 2 - 0.03;
  const x1 = b.ur_pick_pos[0] + b.size[0] / 2 + 0.03;
  const slots = cfg.box.slots.length;
  // 벨트 표면 이동 거리: 인덱스 이송 중 박스가 움직인 만큼 누적(박스와 벨트가 함께 움직이게)
  const beltTravel = useMemo(() => {
    let acc = 0;
    let last: number | null = null;
    return (s: SceneState): number => {
      const x = s.stationBox.pos[0];
      if (s.stationBox.leaving && last !== null && x > last) acc += x - last;
      last = x;
      return acc;
    };
  }, []);
  const magH = b.stand_z + b.size[2] * 4 + 0.03;
  const mag = { x: b.size[0] / 2 + 0.008, y: b.size[1] / 2 + 0.008 };
  const stopper: Vec3 = [
    b.station_pos[0] + b.size[0] / 2 + 0.012,
    b.station_pos[1] + b.size[1] / 2 + 0.045,
    b.stand_z + 0.02,
  ];
  return (
    <group>
      {/* 박스 이송 컨베이어(인덱스 이송) */}
      <BeltConveyor
        x0={x0}
        x1={x1}
        y={b.station_pos[1]}
        width={b.size[1] + 0.02}
        top={b.stand_z}
        travel={beltTravel}
        motorAt="start"
        motorSide={1}
        motorScale={0.8}
      />
      {/* 빈 박스 매거진: 모서리 가이드 4개 + 위에 쌓인 빈 박스(맨 아래 박스가 이송 때 빠져나감) */}
      {[-1, 1].flatMap((i) =>
        [-1, 1].map((j) => (
          <Profile
            key={`${i}${j}`}
            size={[0.016, 0.016, magH - b.stand_z]}
            position={[feedX + i * mag.x, b.station_pos[1] + j * mag.y, (magH + b.stand_z) / 2]}
          />
        )),
      )}
      {[1, 2, 3].map((k) => (
        <group
          key={k}
          position={[feedX, b.station_pos[1], b.stand_z + b.size[2] * (k + 0.5) + 0.002 * k]}
        >
          <CardboardShell size={b.size} />
        </group>
      ))}
      <Dyn update={(g, s) => g.position.set(...s.feedBox.pos)}>
        <PackBox filled={0} />
      </Dyn>
      {/* 적재 위치 스토퍼(공압 실린더) */}
      <group position={stopper}>
        <mesh castShadow>
          <boxGeometry args={[0.02, 0.05, 0.02]} />
          <meshStandardMaterial color="#d9dde1" metalness={0.6} roughness={0.3} />
        </mesh>
        <mesh position={[0, -0.035, 0]}>
          <cylinderGeometry args={[0.004, 0.004, 0.025, 10]} />
          <meshStandardMaterial color="#e6e9ec" metalness={0.9} roughness={0.2} />
        </mesh>
      </group>
      {/* 대기 중인 빈 박스(공급부 표현) */}
      <Dyn
        update={(g, s) => {
          g.visible = s.infeedBox.visible;
          g.position.set(...s.infeedBox.pos);
        }}
      >
        <PackBox filled={0} />
      </Dyn>
      {/* 적재 위치 박스 */}
      <Dyn
        update={(g, s) => {
          g.visible = s.stationBox.visible;
          g.position.set(...s.stationBox.pos);
          const n = s.stationBox.slots.length;
          for (let i = 0; i < slots; i++) {
            const piece = g.children[1 + i];
            if (piece) piece.visible = i < n;
          }
        }}
      >
        <PackBox filled={slots} />
      </Dyn>
      {/* UR 픽 위치의 만재 박스 */}
      <Dyn
        update={(g, s) => {
          g.visible = s.urPickBox.visible;
          g.position.set(...s.urPickBox.pos);
        }}
      >
        <PackBox filled={slots} />
      </Dyn>
    </group>
  );
}

// ------------------------------------------------------------ UR3 (URDF)
const UR_JOINTS = [
  'shoulder_pan_joint',
  'shoulder_lift_joint',
  'elbow_joint',
  'wrist_1_joint',
  'wrist_2_joint',
  'wrist_3_joint',
];

/** public/ 기준 경로 → 페이지 기준 URL (하위 경로 · 상대 경로 빌드 모두) */
export function assetUrl(path: string): string {
  return `${import.meta.env.BASE_URL}${path.replace(/^\//, '')}`;
}

/** ROS 메시(Collada, Z-UP)를 URDF 링크 좌표 그대로 쓰고, 재질은 PBR 로 바꿉니다. */
function loadRosDae(
  path: string,
  manager: THREE.LoadingManager,
  _material: THREE.Material,
  done: (mesh: THREE.Object3D, err?: Error) => void,
): void {
  new ColladaLoader(manager).load(
    path,
    (dae) => {
      if (!dae) return done(new THREE.Object3D(), new Error(`메시를 읽지 못했습니다: ${path}`));
      const scene = dae.scene;
      scene.rotation.set(0, 0, 0); // ColladaLoader 의 Z-UP → Y-UP 회전을 되돌림(URDF 는 Z-UP)
      scene.traverse((o) => {
        if (!(o instanceof THREE.Mesh)) return;
        const src = (Array.isArray(o.material) ? o.material : [o.material]) as THREE.Material[];
        const mats = src.map((m) => {
          const color = (m as THREE.MeshPhongMaterial).color ?? new THREE.Color('#b3b3b3');
          // 밝은 회색 = 알루미늄 도장 링크, 진한 색 = 관절 캡(무광 플라스틱)
          const bright = color.r + color.g + color.b > 1.6;
          return new THREE.MeshStandardMaterial({
            color,
            metalness: bright ? 0.35 : 0.05,
            roughness: bright ? 0.32 : 0.55,
          });
        });
        o.material = Array.isArray(o.material) ? mats : mats[0]!;
        o.castShadow = true;
        o.receiveShadow = true;
      });
      done(scene);
    },
    undefined,
    (err) => done(new THREE.Object3D(), err instanceof Error ? err : new Error(String(err))),
  );
}

/** 툴 플랜지(wrist_3_link, +Z = 툴 방향)에 붙는 부분: 어댑터 + 연장대 + 공압 호스.
 * 그리퍼 본체 · 손가락은 GripperHead(월드 좌표, 박스 축 정렬)가 그립니다. */
function UrGripper() {
  const { cfg } = useTwin();
  const L = cfg.ur.tool_length;
  const ext = Math.max(L - GRIP_BODY_TOP - 0.012, 0.001); // 연장대 길이(손목이 적재함 테두리 위에 머물도록)
  return (
    <group>
      <mesh position={[0, 0, 0.006]} rotation={[Math.PI / 2, 0, 0]} castShadow>
        <cylinderGeometry args={[0.02, 0.02, 0.012, 24]} />
        <meshStandardMaterial color="#2b3036" metalness={0.6} roughness={0.35} />
      </mesh>
      <mesh position={[0, 0, 0.012 + ext / 2]} castShadow>
        <boxGeometry args={[0.026, 0.026, ext]} />
        <meshStandardMaterial color="#d3d8dc" metalness={0.75} roughness={0.3} />
      </mesh>
      {[-0.006, 0.006].map((x) => (
        <mesh key={x} position={[x, 0.017, 0.012 + ext / 2]} rotation={[Math.PI / 2, 0, 0]}>
          <cylinderGeometry args={[0.003, 0.003, ext, 8]} />
          <meshStandardMaterial color={x < 0 ? '#2a83d6' : '#d64a2a'} roughness={0.5} />
        </mesh>
      ))}
    </group>
  );
}

// 2지 평행 그리퍼(공압): 열린 트레이(포장박스)의 긴 벽 바깥을 양쪽에서 집습니다.
const GRIP_BODY_TOP = 0.05; // TCP(트레이 윗면) 위 본체 윗면 높이

/** 그리퍼 본체 · 손가락(월드 좌표, TCP 위치). 서버의 그리퍼 상태(닫는 중 · 닫힘 / 여는 중 · 열림)를
 * 따라 손가락이 파지 시간 동안 움직입니다. */
function GripperHead() {
  const { cfg, sceneRef } = useTwin();
  const [bx, by, bh] = cfg.box.size;
  const fingerT = 0.008;
  const closedY = by / 2 + fingerT / 2 + 0.001;
  const openY = closedY + 0.012; // 적재함 안쪽 벽(폭 0.13 m)에 닿지 않는 행정
  const g = useRef<THREE.Group>(null);
  const fingers = useRef<(THREE.Group | null)[]>([]);
  const opening = useRef(1); // 1 = 열림, 0 = 닫힘
  useFrame((_, dt) => {
    const s = sceneRef.current;
    if (!g.current || !s) return;
    g.current.position.set(...s.ur.tcp);
    const target = s.ur.gripClosed ? 0 : 1;
    const step = Math.min(dt, 0.1) / Math.max(0.15, cfg.ur.cycle.grip_s * 0.8); // 파지 시간 안에 닫힘
    const o = opening.current;
    opening.current = target > o ? Math.min(target, o + step) : Math.max(target, o - step);
    const y = closedY + (openY - closedY) * opening.current;
    fingers.current.forEach((f, i) => f && (f.position.y = i === 0 ? -y : y));
  });
  const fingerH = GRIP_BODY_TOP - 0.03 + bh * 0.75; // 본체 아래 → 트레이 벽 아래쪽 1/4 까지
  return (
    <group ref={g}>
      {/* 본체(실린더 블록) + 가이드 레일 */}
      <mesh position={[0, 0, GRIP_BODY_TOP - 0.015]} castShadow>
        <boxGeometry args={[0.05, 0.075, 0.03]} />
        <meshStandardMaterial color="#3a4048" metalness={0.5} roughness={0.4} />
      </mesh>
      <mesh position={[0, 0, GRIP_BODY_TOP - 0.034]} castShadow>
        <boxGeometry args={[0.03, openY * 2 + 0.02, 0.008]} />
        <meshStandardMaterial color="#c9ced3" metalness={0.85} roughness={0.25} />
      </mesh>
      <mesh position={[0.026, 0, GRIP_BODY_TOP - 0.012]}>
        <boxGeometry args={[0.004, 0.03, 0.012]} />
        <meshStandardMaterial color="#e2b100" roughness={0.5} />
      </mesh>
      {[0, 1].map((i) => (
        <group
          key={i}
          ref={(el) => {
            fingers.current[i] = el;
          }}
          position={[0, i === 0 ? -openY : openY, 0]}
        >
          {/* 손가락 판(위 → 아래) + 안쪽 고무 패드 */}
          <mesh position={[0, 0, GRIP_BODY_TOP - 0.03 - fingerH / 2]} castShadow>
            <boxGeometry args={[Math.min(0.05, bx * 0.35), fingerT, fingerH]} />
            <meshStandardMaterial color="#d3d8dc" metalness={0.75} roughness={0.3} />
          </mesh>
          <mesh
            position={[
              0,
              (i === 0 ? 1 : -1) * (fingerT / 2 + 0.0015),
              GRIP_BODY_TOP - 0.03 - fingerH + 0.012,
            ]}
          >
            <boxGeometry args={[Math.min(0.044, bx * 0.3), 0.003, 0.018]} />
            <meshStandardMaterial color="#1d2024" roughness={0.9} />
          </mesh>
        </group>
      ))}
    </group>
  );
}

/** URDF(관절 6개)를 불러와 RTDE 관절값으로 구동. 불러오기 전 · 실패 시에는 프리미티브 모델. */
function UrUrdfRobot({ url, safety }: { url: string; safety: string }) {
  const { cfg, sceneRef } = useTwin();
  const [robot, setRobot] = useState<URDFRobot | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let alive = true;
    let model: URDFRobot | null = null;
    const manager = new THREE.LoadingManager();
    manager.onLoad = () => {
      if (alive && model) setRobot(model);
    };
    manager.onError = () => {
      if (alive) setFailed(true);
    };
    const loader = new URDFLoader(manager);
    loader.loadMeshCb = loadRosDae;
    loader.load(
      url,
      (r) => {
        model = r;
      },
      undefined,
      () => alive && setFailed(true),
    );
    return () => {
      alive = false;
    };
  }, [url]);
  useEffect(() => {
    if (!robot) return;
    const alarm = safety !== 'NORMAL' && safety !== 'UNKNOWN';
    robot.traverse((o) => {
      if (!(o instanceof THREE.Mesh)) return;
      for (const m of (Array.isArray(o.material) ? o.material : [o.material]) as THREE.Material[]) {
        if (m instanceof THREE.MeshStandardMaterial) {
          m.emissive.set(alarm ? '#ff2a1a' : '#000000');
          m.emissiveIntensity = alarm ? 0.35 : 0;
        }
      }
    });
  }, [robot, safety]);
  useFrame(() => {
    const s = sceneRef.current;
    if (!robot || !s) return;
    UR_JOINTS.forEach((name, i) => robot.setJointValue(name, s.ur.joints[i] ?? 0));
  });
  if (!robot || failed) return <UrPrimitive safety={safety} />;
  const yaw = (cfg.ur.base_yaw_deg * Math.PI) / 180;
  const flange = robot.links['wrist_3_link'];
  return (
    <group>
      <UrMount />
      <group position={cfg.ur.base} rotation={[0, 0, yaw]}>
        <primitive object={robot} />
      </group>
      {flange && createPortal(<UrGripper />, flange)}
      <GripperHead />
      <UrHeldBox />
    </group>
  );
}

/** 로봇 설치판(앵커 볼트 4개) */
function UrMount() {
  const { cfg } = useTwin();
  const [x, y] = cfg.ur.base;
  return (
    <group position={[x, y, 0]}>
      <mesh position={[0, 0, 0.002]} receiveShadow>
        <boxGeometry args={[0.17, 0.17, 0.004]} />
        <meshStandardMaterial color="#8b939b" metalness={0.8} roughness={0.35} />
      </mesh>
      {[-1, 1].flatMap((i) =>
        [-1, 1].map((j) => (
          <mesh
            key={`${i}${j}`}
            position={[i * 0.068, j * 0.068, 0.007]}
            rotation={[Math.PI / 2, 0, 0]}
          >
            <cylinderGeometry args={[0.0075, 0.0075, 0.006, 6]} />
            <meshStandardMaterial color="#d0d4d8" metalness={0.9} roughness={0.25} />
          </mesh>
        )),
      )}
    </group>
  );
}

function UrHeldBox() {
  const { cfg } = useTwin();
  return (
    <Dyn
      update={(g, s) => {
        g.visible = !!s.ur.heldBox;
        if (s.ur.heldBox) g.position.set(...s.ur.heldBox);
      }}
    >
      <PackBox filled={cfg.box.slots.length} />
    </Dyn>
  );
}

function UrRobot({ safety }: { safety: string }) {
  const { cfg } = useTwin();
  const url = cfg.models.ur3;
  return url ? (
    <UrUrdfRobot url={assetUrl(url)} safety={safety} />
  ) : (
    <UrPrimitive safety={safety} />
  );
}

// 프리미티브 UR3 (URDF 가 없거나 불러오는 중)
const UR_RADII = [0.045, 0.04, 0.034, 0.03, 0.03, 0.028];

function UrPrimitive({ safety }: { safety: string }) {
  const { cfg } = useTwin();
  const color = safety === 'NORMAL' ? '#9db2c8' : safety === 'UNKNOWN' ? '#8a8f96' : '#e5484d';
  const joint = safety === 'NORMAL' ? '#3d7fc4' : '#a3231c';
  return (
    <group>
      <mesh
        position={[cfg.ur.base[0], cfg.ur.base[1], cfg.ur.base[2] + 0.01]}
        rotation={[Math.PI / 2, 0, 0]}
      >
        <cylinderGeometry args={[0.065, 0.07, 0.02, 24]} />
        <meshStandardMaterial color="#4a5562" metalness={0.4} roughness={0.5} />
      </mesh>
      {UR_RADII.map((r, i) => (
        <group key={i}>
          <DynLink
            ends={(s) => [s.ur.points[i]!, s.ur.points[i + 1]!]}
            radius={r}
            color={color}
            shadow
          />
          <DynBall at={(s) => s.ur.points[i + 1]!} radius={r * 1.12} color={joint} />
        </group>
      ))}
      {/* 연장대 + 2지 그리퍼 */}
      <DynLink ends={(s) => [s.ur.points[6]!, s.ur.tcp]} radius={0.012} color="#2a3038" />
      <GripperHead />
      <UrHeldBox />
    </group>
  );
}

/** UR 티치 팬던트(물리 장비 표현, 거치대 위). 화면은 정적 그림이며 조작 기능은 없습니다. */
function TeachPendant() {
  const { cfg } = useTwin();
  const [, x1] = cfg.workbench.x_range;
  const [, y1] = cfg.workbench.y_range;
  const pos: Vec3 = [Math.min(x1 - 0.13, cfg.ur.base[0] + 0.1), y1 - 0.1, 0];
  const tex = useMemo(() => {
    const c = document.createElement('canvas');
    c.width = 256;
    c.height = 160;
    const g = c.getContext('2d')!;
    g.fillStyle = '#e9edf1';
    g.fillRect(0, 0, 256, 160);
    g.fillStyle = '#1f4e79';
    g.fillRect(0, 0, 256, 22);
    g.fillStyle = '#ffffff';
    g.font = 'bold 13px sans-serif';
    g.fillText('PROGRAM  box_loading.urp', 8, 15);
    g.fillStyle = '#c9d3dc';
    g.fillRect(8, 32, 110, 118);
    g.fillStyle = '#5b6b7a';
    for (let i = 0; i < 6; i++) g.fillRect(14, 40 + i * 18, 60 + ((i * 37) % 40), 8);
    for (let i = 0; i < 6; i++) {
      g.fillStyle = '#b8c3cd';
      g.fillRect(130, 36 + i * 19, 116, 10);
      g.fillStyle = '#2f80c8';
      g.fillRect(130, 36 + i * 19, 30 + ((i * 53) % 80), 10);
    }
    const t = new THREE.CanvasTexture(c);
    t.colorSpace = THREE.SRGBColorSpace;
    return t;
  }, []);
  useEffect(() => () => tex.dispose(), [tex]);
  return (
    <group position={pos}>
      {/* 거치대 */}
      <mesh position={[0, 0.02, 0.03]} rotation={[-0.35, 0, 0]} material={aluMat()} castShadow>
        <boxGeometry args={[0.2, 0.012, 0.06]} />
      </mesh>
      <mesh position={[0, 0.0, 0.003]} material={aluMat()}>
        <boxGeometry args={[0.2, 0.07, 0.006]} />
      </mesh>
      {/* 본체 */}
      <group position={[0, -0.005, 0.085]} rotation={[-0.35 + Math.PI / 2, 0, 0]}>
        <mesh castShadow>
          <boxGeometry args={[0.24, 0.17, 0.03]} />
          <meshStandardMaterial color="#2a2e33" roughness={0.55} />
        </mesh>
        <mesh position={[-0.012, 0.0, 0.0155]}>
          <planeGeometry args={[0.18, 0.125]} />
          <meshBasicMaterial map={tex} toneMapped={false} />
        </mesh>
        {/* 비상정지 */}
        <mesh position={[0.098, 0.055, 0.02]} rotation={[Math.PI / 2, 0, 0]}>
          <cylinderGeometry args={[0.014, 0.012, 0.012, 20]} />
          <meshStandardMaterial color="#d61f1f" roughness={0.35} />
        </mesh>
      </group>
    </group>
  );
}

// ------------------------------------------------------------ 적재함·출고부
function CrateArea() {
  const { cfg } = useTwin();
  const c = cfg.crate;
  const slots = cfg.box.slots.length;
  const lo = Math.min(c.pos[0], c.ship_to[0]) - c.size[0] / 2 - 0.03;
  const hi = Math.max(c.pos[0], c.ship_to[0]) + c.size[0] / 2 + 0.03;
  const dir = Math.sign(c.ship_to[0] - c.pos[0]) || 1;
  const fullRef = useRef<HTMLDivElement>(null);
  // 적재함 바닥판(두께 5 mm) 윗면 = floor_z → 박스 적층 높이와 UR 적재 높이가 일치
  const crateBottom = c.floor_z - 0.005;
  return (
    <group>
      {/* 출고 롤러 컨베이어 */}
      <RollerConveyor from={lo} to={hi} y={c.pos[1]} width={c.size[1] + 0.02} top={crateBottom} />
      {/* 출고 끝 스토퍼 + 만재 감지 센서(X10) */}
      <mesh
        position={[dir > 0 ? hi - 0.005 : lo + 0.005, c.pos[1], 0.03]}
        material={aluMat()}
        castShadow
      >
        <boxGeometry args={[0.01, c.size[1] + 0.06, 0.06]} />
      </mesh>
      <mesh position={[c.pos[0], c.pos[1] + c.size[1] / 2 + 0.035, 0.05]}>
        <boxGeometry args={[0.018, 0.012, 0.03]} />
        <meshStandardMaterial color="#e7b416" roughness={0.45} />
      </mesh>
      <Dyn
        update={(g, s) => {
          g.visible = s.crate.visible;
          g.position.set(s.crate.pos[0], s.crate.pos[1], crateBottom + c.size[2] / 2);
        }}
      >
        <PlasticCrate size={c.size} />
      </Dyn>
      {Array.from({ length: cfg.CRATE_CAPACITY }, (_, i) => (
        <Dyn
          key={i}
          update={(g, s) => {
            const p = s.crate.stack[i];
            g.visible = s.crate.visible && !!p;
            if (p) g.position.set(p[0], p[1], p[2]);
          }}
        >
          <PackBox filled={slots} />
        </Dyn>
      ))}
      {/* 만재 표시(색 + 문자). HTML 라벨은 부모 visible 을 따르지 않아 직접 숨깁니다. */}
      <Dyn
        update={(g, s) => {
          const on = s.crate.visible && s.crate.full;
          g.visible = on;
          g.position.set(s.crate.pos[0], s.crate.pos[1], c.size[2] + 0.07);
          if (fullRef.current) fullRef.current.style.display = on ? '' : 'none';
        }}
      >
        <Html center zIndexRange={[4, 0]}>
          <div ref={fullRef} className="label3d tone-warn" style={{ display: 'none' }}>
            ■ 만재 · 출고
          </div>
        </Html>
      </Dyn>
    </group>
  );
}

// ------------------------------------------------------------ 카메라
const CAM_DOWN = new THREE.Vector3(0, 0, -1);

function CameraMarkers({ selected }: { selected: string | null }) {
  const { cfg } = useTwin();
  const a = cfg.camera_a;
  const b = cfg.camera_b;
  const z = cfg.conveyor.belt_z + 0.001;
  const corners: Vec3[] = [
    [a.fov_x[0], a.fov_y[0], z],
    [a.fov_x[1], a.fov_y[0], z],
    [a.fov_x[1], a.fov_y[1], z],
    [a.fov_x[0], a.fov_y[1], z],
  ];
  const onA = selected === a.equipment_code;
  const onB = selected === b.equipment_code;
  const bTarget: Vec3 = [
    b.position[0],
    cfg.conveyor.y_center - cfg.conveyor.width / 2,
    cfg.conveyor.belt_z,
  ];
  const bQuat = useMemo(() => {
    const d = new THREE.Vector3(
      bTarget[0] - b.position[0],
      bTarget[1] - b.position[1],
      bTarget[2] - b.position[2],
    ).normalize();
    return new THREE.Quaternion().setFromUnitVectors(CAM_DOWN, d);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [b.position, bTarget[0], bTarget[1], bTarget[2]]);
  // 카메라 A 거치대: 컨베이어 옆(−Y) 기둥 + 위 가로 암
  const postY = cfg.conveyor.y_center - cfg.conveyor.width / 2 - 0.08;
  const armZ = a.position[2] + 0.11;
  return (
    <group>
      <Profile
        size={[0.03, 0.03, armZ + 0.015]}
        position={[a.position[0], postY, (armZ + 0.015) / 2]}
      />
      <mesh position={[a.position[0], postY, 0.004]} material={aluMat()}>
        <boxGeometry args={[0.07, 0.07, 0.008]} />
      </mesh>
      <Profile
        size={[0.03, a.position[1] - postY + 0.03, 0.03]}
        position={[a.position[0], (a.position[1] + postY) / 2, armZ]}
      />
      <mesh position={[a.position[0], a.position[1], armZ - 0.03]} material={aluMat()}>
        <boxGeometry args={[0.04, 0.006, 0.05]} />
      </mesh>
      <group position={[a.position[0], a.position[1], a.position[2] - 0.035]}>
        <IndustrialCamera highlight={onA} light />
      </group>
      <Line
        points={[...corners, corners[0]!]}
        color={onA ? '#1f6feb' : '#5aa2ff'}
        lineWidth={onA ? 2.5 : 1}
      />
      {corners.map((c, i) => (
        <Line
          key={i}
          points={[[a.position[0], a.position[1], a.position[2] - 0.035], c]}
          color={onA ? '#1f6feb' : '#5aa2ff'}
          lineWidth={onA ? 1.5 : 0.6}
          transparent
          opacity={onA ? 0.9 : 0.25}
        />
      ))}
      {/* 카메라 B(예지보전): 기둥 + 각도 브래킷 */}
      <Profile
        size={[0.025, 0.025, b.position[2] + 0.02]}
        position={[b.position[0], b.position[1] - 0.04, (b.position[2] + 0.02) / 2]}
      />
      <mesh position={[b.position[0], b.position[1] - 0.04, 0.004]} material={aluMat()}>
        <boxGeometry args={[0.06, 0.06, 0.008]} />
      </mesh>
      <group position={b.position} quaternion={bQuat}>
        <IndustrialCamera highlight={onB} />
      </group>
      <Line
        points={[b.position, bTarget]}
        color={onB ? '#1f6feb' : '#5aa2ff'}
        lineWidth={onB ? 2 : 0.8}
        transparent
        opacity={onB ? 0.9 : 0.3}
      />
    </group>
  );
}

// ------------------------------------------------------------ 선택·하이라이트·라벨
interface Zone {
  code: string;
  center: Vec3;
  size: Vec3;
  labelAt: Vec3;
}

export function equipmentZones(cfg: LineConfig): Zone[] {
  const c = cfg.conveyor;
  const len = c.x_end - c.x_start;
  const d = cfg.delta;
  const u = cfg.ur.base;
  return [
    {
      code: c.equipment_code,
      center: [(c.x_start + c.x_end) / 2, c.y_center - 0.03, c.belt_z / 2],
      size: [len + 0.06, c.width + 0.14, c.belt_z + 0.03],
      labelAt: [c.x_end - 0.04, c.y_center - c.width / 2 - 0.1, c.belt_z + 0.1],
    },
    {
      code: d.equipment_code,
      center: [d.base[0], d.base[1], (d.base[2] + c.belt_z) / 2 + 0.06],
      size: [0.48, c.width + 0.14, d.base[2] - c.belt_z - 0.02],
      labelAt: [d.base[0], d.base[1], d.base[2] + 0.13],
    },
    {
      code: cfg.ur.equipment_code,
      center: [u[0], u[1], 0.3],
      size: [0.34, 0.34, 0.6],
      labelAt: [u[0], u[1] + 0.1, 0.72],
    },
    {
      code: cfg.camera_a.equipment_code,
      center: cfg.camera_a.position,
      size: [0.1, 0.1, 0.1],
      labelAt: [
        cfg.camera_a.position[0],
        cfg.camera_a.position[1],
        cfg.camera_a.position[2] + 0.34,
      ],
    },
    {
      code: cfg.camera_b.equipment_code,
      center: cfg.camera_b.position,
      size: [0.1, 0.1, 0.1],
      labelAt: [cfg.camera_b.position[0], cfg.camera_b.position[1], cfg.camera_b.position[2] + 0.1],
    },
    {
      code: 'AIR-01',
      center: AIR_POS,
      size: [0.12, 0.12, 0.2],
      labelAt: [AIR_POS[0], AIR_POS[1], 0.28],
    },
  ];
}

const AIR_POS: Vec3 = [0.05, 0.45, 0.09];

function AirUnit({ selected }: { selected: boolean }) {
  return (
    <group position={[AIR_POS[0], AIR_POS[1], 0]}>
      <FrlUnit highlight={selected} />
    </group>
  );
}

function EquipmentZone(props: {
  zone: Zone;
  label?: EquipmentLabel;
  selected: boolean;
  showLabel: boolean;
  onSelect: (code: string) => void;
}) {
  const { zone, label, selected } = props;
  const level = label?.level ?? 'NORMAL';
  const show = selected || level !== 'NORMAL';
  const color = selected && level === 'NORMAL' ? '#1f6feb' : LEVEL_COLOR[level];
  const edges = useMemo(
    () => new THREE.EdgesGeometry(new THREE.BoxGeometry(zone.size[0], zone.size[1], zone.size[2])),
    [zone.size],
  );
  useEffect(() => () => edges.dispose(), [edges]);
  return (
    <group>
      {/* 클릭 영역(보이지 않음): 선택 → 상세 패널 */}
      <mesh
        position={zone.center}
        onClick={(e) => {
          e.stopPropagation();
          props.onSelect(zone.code);
        }}
        onPointerOver={() => (document.body.style.cursor = 'pointer')}
        onPointerOut={() => (document.body.style.cursor = '')}
      >
        <boxGeometry args={zone.size} />
        <meshBasicMaterial transparent opacity={0} depthWrite={false} />
      </mesh>
      {show && (
        <>
          <lineSegments position={zone.center} geometry={edges}>
            <lineBasicMaterial color={color} />
          </lineSegments>
          {level !== 'NORMAL' && (
            <Block size={zone.size} position={zone.center} color={color} opacity={0.12} />
          )}
        </>
      )}
      {label && (props.showLabel || show) && (
        <Html position={zone.labelAt} center zIndexRange={[4, 0]}>
          <div className={`label3d tone-${LEVEL_TONE[level]}`}>
            <strong>
              {LEVEL_ICON[level]} {label.title}
            </strong>
            {props.showLabel && label.lines.map((l) => <div key={l}>{l}</div>)}
          </div>
        </Html>
      )}
      {label?.bubble && (
        <Html
          position={[zone.labelAt[0], zone.labelAt[1], zone.labelAt[2] + 0.06]}
          zIndexRange={[4, 0]}
        >
          <div className={`bubble3d tone-${LEVEL_TONE[level]}`}>
            {LEVEL_ICON[level]} {label.bubble}
          </div>
        </Html>
      )}
    </group>
  );
}

// ------------------------------------------------------------ 장면
/** 설비 배치 전체에 까는 공장 바닥(에폭시) */
function Floor({ min, max, z }: { min: Vec3; max: Vec3; z: number }) {
  const w = max[0] - min[0] + 5;
  const d = max[1] - min[1] + 4;
  const tex = useMemo(() => {
    const t = floorTex().clone();
    t.repeat.set(w, d);
    t.needsUpdate = true;
    return t;
  }, [w, d]);
  useEffect(() => () => tex.dispose(), [tex]);
  return (
    <mesh position={[(min[0] + max[0]) / 2, (min[1] + max[1]) / 2, z - 0.002]} receiveShadow>
      <boxGeometry args={[w, d, 0.004]} />
      <meshStandardMaterial map={tex} roughness={0.55} metalness={0.05} />
    </mesh>
  );
}

/** 주광(그림자): 배치 중심을 비추고 그림자 범위를 배치 크기에 맞춤 */
function Sun({ center, span, low }: { center: Vec3; span: number; low: boolean }) {
  const ref = useRef<THREE.DirectionalLight>(null);
  const scene = useThree((s) => s.scene);
  const c = w2t(center);
  const half = Math.max(2, span * 0.75);
  useEffect(() => {
    const light = ref.current;
    if (!light) return;
    light.target.position.copy(c);
    scene.add(light.target);
    light.target.updateMatrixWorld();
    return () => {
      scene.remove(light.target);
    };
  }, [scene, c.x, c.y, c.z]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <directionalLight
      ref={ref}
      position={[c.x + 2.0, c.y + 3.6, c.z + 1.8]}
      intensity={1.6}
      castShadow={!low}
      shadow-mapSize={[2048, 2048]}
      shadow-bias={-0.0003}
      shadow-normalBias={0.015}
      shadow-camera-left={-half}
      shadow-camera-right={half}
      shadow-camera-top={half}
      shadow-camera-bottom={-half}
      shadow-camera-near={0.5}
      shadow-camera-far={8 + span}
    />
  );
}

/** 설비 1대(작업대) — 배치 위치로 옮긴 그룹 안에서 셀 로컬 좌표 그대로 그립니다. */
function CellScene(props: {
  cell: SceneCell;
  buffersRef: RefObject<Record<number, TimedSnapshot[]>>;
  labels: Record<string, EquipmentLabel>;
  selected: string | null;
  onSelect: (code: string | null) => void;
  low: boolean;
  focused: boolean;
  cameraMode: CameraMode;
  onPanel?: (cell: number, action: PanelAction) => void;
}) {
  const { cell, low } = props;
  const sceneRef = useRef<SceneState | null>(null);
  const snapRef = useRef<LineSnapshot | null>(null);
  const pieceMat = useMemo(
    () => new THREE.MeshStandardMaterial({ color: PIECE_COLOR, ...PIECE_SURFACE }),
    [],
  );
  useEffect(() => () => pieceMat.dispose(), [pieceMat]);
  const { cameraMode, focused, onPanel } = props;
  const ctx = useMemo(
    () => ({
      cfg: cell.cfg,
      sceneRef,
      cell: cell.no,
      pieceMat,
      snapRef,
      cameraMode,
      focused,
      onPanel,
    }),
    [cell.cfg, cell.no, pieceMat, cameraMode, focused, onPanel],
  );
  const zones = useMemo(() => equipmentZones(cell.cfg), [cell.cfg]);
  const air = eqCode('AIR', cell.no);
  return (
    <group
      position={cell.place.offset}
      rotation={[0, 0, cell.place.yaw]}
      userData={{ cadCell: cell.no }}
    >
      <Ctx.Provider value={ctx}>
        <CellDriver buffersRef={props.buffersRef} />
        <Workbench />
        <group userData={{ cad: 'CONVEYOR', cadName: '공급 컨베이어' }}>
          <Conveyor />
        </group>
        <group userData={{ cad: 'PRODUCT', cadName: '공작물' }}>
          <Pieces />
        </group>
        <group userData={{ cadSkip: true }}>
          <TargetRing />
        </group>
        <group userData={{ cad: 'DELTA', cadName: '델타 로봇' }}>
          <DeltaRobot />
        </group>
        <group userData={{ cad: 'BOXLINE', cadName: '박스 컨베이어' }}>
          <BoxFlow />
        </group>
        <group userData={{ cad: 'UR', cadName: 'UR3' }}>
          <UrRobot safety={cell.urSafety} />
        </group>
        <group userData={{ cad: 'CRATE', cadName: '적재함 · 출고' }}>
          <CrateArea />
        </group>
        <group userData={{ cad: 'CAMERA', cadName: '카메라' }}>
          <CameraMarkers selected={props.selected} />
        </group>
        <group userData={{ cad: 'PANEL', cadName: '공압 FRL' }}>
          <AirUnit selected={props.selected === air} />
        </group>
        {!low && (
          <group userData={{ cad: 'UR', cadName: '티치 팬던트' }}>
            <TeachPendant />
          </group>
        )}
        <group userData={{ cadSkip: true }}>
          {zones.map((z) => (
            <EquipmentZone
              key={z.code}
              zone={z}
              label={props.labels[z.code]}
              selected={props.selected === z.code}
              showLabel={!low && props.focused}
              onSelect={props.onSelect}
            />
          ))}
        </group>
        <CellTag no={cell.no} focused={props.focused} />
      </Ctx.Provider>
    </group>
  );
}

/** 작업대 앞 바닥의 설비 번호 · 생산 품목 표시 */
function CellTag({ no, focused }: { no: number; focused: boolean }) {
  const { cfg, sceneRef } = useTwin();
  const ref = useRef<HTMLDivElement>(null);
  const [x0, x1] = cfg.workbench.x_range;
  const [y0] = cfg.workbench.y_range;
  useFrame(() => {
    const el = ref.current;
    const s = sceneRef.current;
    if (!el) return;
    const hex = s?.productHex ?? '#eef0f2';
    el.style.setProperty('--product', hex);
  });
  return (
    <Html position={[(x0 + x1) / 2, y0 - 0.12, 0.02]} center zIndexRange={[5, 0]}>
      <div ref={ref} className={focused ? 'cell-tag focused' : 'cell-tag'}>
        <i aria-hidden="true" />
        설비 #{no}
      </div>
    </Html>
  );
}

/** 프리셋 → 월드 시점: 설비 프리셋은 선택한 설비 위치로 옮기고, 공장 전체는 배치 경계에 맞춤 */
export function resolvePreset(
  preset: ViewPreset,
  cells: SceneCell[],
  focus: number,
  bounds: [Vec3, Vec3],
): { position: Vec3; target: Vec3 } {
  if (preset.scope === 'factory') {
    const [min, max] = bounds;
    const cx = (min[0] + max[0]) / 2;
    const cy = (min[1] + max[1]) / 2;
    const span = Math.max(max[0] - min[0], (max[1] - min[1]) * 1.3, 1.6);
    return {
      position: [cx + 0.3 * span, min[1] - 0.95 * span - 0.4, 0.75 * span + 0.5],
      target: [cx, cy + 0.1, -0.25],
    };
  }
  const place = cells.find((c) => c.no === focus)?.place ?? cells[0]?.place;
  if (!place) return preset;
  return { position: toWorld(preset.position, place), target: toWorld(preset.target, place) };
}

export function TwinScene(props: TwinSceneProps) {
  const { cfg, low, cells } = props;
  const bounds = useMemo(
    () =>
      layoutBounds(
        cells.map((c) => c.place),
        cfg,
      ),
    [cells, cfg],
  );
  const view = useMemo(
    () => resolvePreset(props.preset, cells, props.focus, bounds),
    [props.preset, cells, props.focus, bounds],
  );
  const first = useRef(view).current;
  // 컨트롤 초기 목표는 한 번만 만듭니다. 렌더마다 새 Vector3 를 넘기면 스냅샷(10 Hz)마다 목표가
  // 처음 위치로 되돌아가 마우스 이동(팬)이 끌려 돌아오는 것처럼 보였습니다.
  const [initialTarget] = useState(() => w2t(first.target));
  const [initialCamera] = useState(() => w2t(first.position));
  const frameloop = !props.active ? 'never' : low ? 'demand' : 'always';
  const [min, max] = bounds;
  const center: Vec3 = [(min[0] + max[0]) / 2, (min[1] + max[1]) / 2, 0];
  const span = Math.max(max[0] - min[0], max[1] - min[1]);

  return (
    <Canvas
      frameloop={frameloop}
      dpr={low ? 0.75 : [1, 1.5]}
      shadows={!low}
      gl={{ antialias: !low, powerPreference: 'high-performance' }}
      camera={{ position: initialCamera, fov: 38, near: 0.05, far: 40 }}
      onPointerMissed={() => props.onSelect(null)}
    >
      <Stats />
      <CadExportHook />
      {low && props.active && <Ticker fps={15} />}
      <CameraRig preset={view} token={props.presetToken} />
      <OrbitControls
        makeDefault
        enableDamping={!low}
        maxPolarAngle={Math.PI / 2 + 0.05}
        minDistance={0.3}
        maxDistance={9 + span}
        target={initialTarget}
      />
      {!low && <RoomEnv />}
      <color attach="background" args={['#eef1f4']} />
      <hemisphereLight args={['#ffffff', '#8792a0', low ? 1.1 : 0.5]} />
      {/* 주광(천장 조명 방향, 그림자) + 반대편 보조광 */}
      <Sun center={center} span={span} low={low} />
      {!low && <directionalLight position={[-2.2, 2.0, -2.4]} intensity={0.35} />}
      {/* 월드 좌표계(+Z 위)를 three(+Y 위)로 돌려 놓습니다. 이 그룹 안은 line.yaml 좌표 그대로. */}
      <group rotation={[-Math.PI / 2, 0, 0]}>
        <Floor min={min} max={max} z={-cfg.workbench.height} />
        {cells.map((c) => (
          <CellScene
            key={c.no}
            cell={c}
            buffersRef={props.buffersRef}
            labels={props.labels}
            selected={props.selected}
            onSelect={props.onSelect}
            low={low || cells.length > 2}
            focused={c.no === props.focus}
            cameraMode={low ? 'off' : (props.cameraMode ?? 'synthetic')}
            onPanel={props.onPanel}
          />
        ))}
      </group>
    </Canvas>
  );
}

export function isWebglAvailable(): boolean {
  try {
    const canvas = document.createElement('canvas');
    return !!(canvas.getContext('webgl2') || canvas.getContext('webgl'));
  } catch {
    return false;
  }
}
