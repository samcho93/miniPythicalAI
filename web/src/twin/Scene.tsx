// 3D 디지털트윈 장면 (읽기 전용 시각화).
// 모델 클릭은 상세 패널을 여는 선택만 하며, 로봇을 움직이는 조작은 없습니다(불변 원칙 3).
import { Html, Line, OrbitControls } from '@react-three/drei';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { useEffect, useMemo, useRef, useState, type RefObject } from 'react';
import * as THREE from 'three';
import { ColladaLoader } from 'three/examples/jsm/loaders/ColladaLoader.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import URDFLoader, { type URDFRobot } from 'urdf-loader';
import type { Tone } from '../lib/format';
import { RENDER_DELAY_MS, sampleBuffer, type TimedSnapshot } from './interpolate';
import { Block, Ctx, Dyn, OpenShell, useTwin, w2t } from './sceneKit';
import { toSceneState, type SceneState } from './sceneState';
import { Workbench } from './Workbench';
import type { LineConfig, PdmLevel, Vec3 } from './types';

export const MAX_PIECES = 64;

export interface ViewPreset {
  id: string;
  label: string;
  position: Vec3; // 월드 좌표(+Z 위)
  target: Vec3;
}

export const VIEW_PRESETS: ViewPreset[] = [
  { id: 'all', label: '전체', position: [1.55, -2.55, 1.25], target: [0.95, 0.15, -0.2] },
  { id: 'delta', label: '델타 셀', position: [0.42, -0.8, 0.62], target: [0.75, 0.08, 0.2] },
  { id: 'ur', label: 'UR 셀', position: [1.95, -0.35, 0.75], target: [1.22, 0.38, 0.14] },
  { id: 'ship', label: '적재·출고', position: [2.3, 0.0, 0.7], target: [1.6, 0.5, 0.1] },
  {
    id: 'panel',
    label: '제어반(PC·PLC)',
    position: [1.2, -1.3, -0.28],
    target: [1.2, 0.6, -0.42],
  },
];

export interface EquipmentLabel {
  title: string;
  lines: string[];
  level: PdmLevel;
  bubble?: string; // 예지보전 알람 말풍선
}

export interface TwinSceneProps {
  cfg: LineConfig;
  bufferRef: RefObject<TimedSnapshot[]>;
  labels: Record<string, EquipmentLabel>;
  urSafety: string;
  selected: string | null;
  onSelect: (code: string | null) => void;
  preset: ViewPreset;
  presetToken: number;
  low: boolean;
  active: boolean; // 탭이 보일 때만 렌더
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
function Driver({ bufferRef }: { bufferRef: RefObject<TimedSnapshot[]> }) {
  const { cfg, sceneRef } = useTwin();
  const gl = useThree((s) => s.gl);
  const stat = useRef({ frames: 0, total: 0, last: performance.now() });
  useFrame(() => {
    const snap = sampleBuffer(bufferRef.current, performance.now() - RENDER_DELAY_MS);
    sceneRef.current = snap ? toSceneState(snap, cfg) : null;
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
    scene.environmentIntensity = 0.55;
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

function CameraRig({ preset, token }: { preset: ViewPreset; token: number }) {
  const camera = useThree((s) => s.camera);
  const controls = useThree((s) => s.controls) as unknown as {
    target: THREE.Vector3;
    update: () => void;
  } | null;
  const anim = useRef<{ pos: THREE.Vector3; target: THREE.Vector3; t: number } | null>(null);
  useEffect(() => {
    anim.current = { pos: w2t(preset.position), target: w2t(preset.target), t: 0 };
  }, [preset, token]);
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
      <meshStandardMaterial color={props.color} metalness={0.3} roughness={0.55} />
    </mesh>
  );
}

function DynBall(props: { at: (s: SceneState) => Vec3; radius: number; color: string }) {
  return (
    <Dyn update={(g, s) => g.position.set(...props.at(s))}>
      <mesh>
        <sphereGeometry args={[props.radius, 12, 8]} />
        <meshStandardMaterial color={props.color} metalness={0.3} roughness={0.5} />
      </mesh>
    </Dyn>
  );
}

const PIECE_COLOR = '#f1f3f5';
const BOX_COLOR = '#c08a4a';

/** 포장박스: children[0] = 껍데기, children[1..] = 슬롯 공작물(슬롯 수만큼) */
function PackBox({ filled }: { filled: number }) {
  const { cfg } = useTwin();
  const wp = cfg.workpiece;
  const h = cfg.box.size[2];
  const yaw = (cfg.box.slot_theta_deg * Math.PI) / 180;
  return (
    <>
      <OpenShell size={cfg.box.size} wall={0.003} color={BOX_COLOR} />
      {cfg.box.slots.map(([dx, dy], i) => (
        <mesh
          key={i}
          visible={i < filled}
          position={[dx, dy, -h / 2 + 0.003 + wp.height / 2]}
          rotation={[0, 0, yaw]}
        >
          <boxGeometry args={[wp.length, wp.width, wp.height]} />
          <meshStandardMaterial color={PIECE_COLOR} roughness={0.6} />
        </mesh>
      ))}
    </>
  );
}

// ------------------------------------------------------------ 컨베이어·공작물
function useBeltTexture(repeatX: number): THREE.CanvasTexture {
  return useMemo(() => {
    const c = document.createElement('canvas');
    c.width = 64;
    c.height = 64;
    const g = c.getContext('2d')!;
    g.fillStyle = '#2b3138';
    g.fillRect(0, 0, 64, 64);
    g.fillStyle = '#3a424c';
    g.fillRect(0, 0, 6, 64);
    g.fillStyle = '#323a43';
    g.fillRect(32, 0, 3, 64);
    const tex = new THREE.CanvasTexture(c);
    tex.wrapS = THREE.RepeatWrapping;
    tex.wrapT = THREE.RepeatWrapping;
    tex.repeat.set(repeatX, 1);
    return tex;
  }, [repeatX]);
}

const BELT_PATTERN_M = 0.1;

function Conveyor() {
  const { cfg, sceneRef } = useTwin();
  const c = cfg.conveyor;
  const len = c.x_end - c.x_start;
  const cx = (c.x_start + c.x_end) / 2;
  const tex = useBeltTexture(len / BELT_PATTERN_M);
  useFrame(() => {
    const s = sceneRef.current;
    if (s) tex.offset.x = -((s.beltTravel / BELT_PATTERN_M) % 1);
  });
  useEffect(() => () => tex.dispose(), [tex]);
  return (
    <group>
      <Block
        size={[len, c.width + 0.03, c.belt_z - 0.004]}
        position={[cx, c.y_center, (c.belt_z - 0.004) / 2]}
        color="#5b6673"
        shadow
        receive
      />
      <mesh position={[cx, c.y_center, c.belt_z]} receiveShadow>
        <planeGeometry args={[len, c.width]} />
        <meshStandardMaterial map={tex} roughness={0.9} />
      </mesh>
      {[c.x_start, c.x_end].map((x) => (
        <mesh key={x} position={[x, c.y_center, c.belt_z - 0.02]}>
          <cylinderGeometry args={[0.02, 0.02, c.width, 16]} />
          <meshStandardMaterial color="#8b96a3" metalness={0.5} roughness={0.4} />
        </mesh>
      ))}
      {/* 구동 모터 */}
      <mesh position={[c.x_end - 0.04, c.y_center - c.width / 2 - 0.06, c.belt_z - 0.03]}>
        <cylinderGeometry args={[0.03, 0.03, 0.09, 16]} />
        <meshStandardMaterial color="#3c6ea8" metalness={0.4} roughness={0.5} />
      </mesh>
    </group>
  );
}

const dummy = new THREE.Object3D();
const COLOR_PIECE = new THREE.Color(PIECE_COLOR);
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
      m.setColorAt(i, p.targeted ? COLOR_TARGET : COLOR_PIECE);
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
      <meshStandardMaterial color="#ffffff" roughness={0.6} />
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
function DeltaRobot() {
  const { cfg } = useTwin();
  const d = cfg.delta;
  const wp = cfg.workpiece;
  const postX = 0.22;
  const postY = cfg.conveyor.width / 2 + 0.05;
  return (
    <group>
      {/* 프레임: 기둥 4개 + 상판 */}
      {[-1, 1].flatMap((sx) =>
        [-1, 1].map((sy) => (
          <Block
            key={`${sx}${sy}`}
            size={[0.02, 0.02, d.base[2] + 0.03]}
            position={[d.base[0] + sx * postX, d.base[1] + sy * postY, (d.base[2] + 0.03) / 2]}
            color="#7c8794"
          />
        )),
      )}
      <Block
        size={[postX * 2 + 0.02, postY * 2 + 0.02, 0.015]}
        position={[d.base[0], d.base[1], d.base[2] + 0.03]}
        color="#7c8794"
        shadow
      />
      <mesh position={[d.base[0], d.base[1], d.base[2] + 0.005]} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry
          args={[d.geometry.base_radius + 0.02, d.geometry.base_radius + 0.02, 0.03, 24]}
        />
        <meshStandardMaterial color="#2f6fb5" metalness={0.4} roughness={0.5} />
      </mesh>
      {[0, 1, 2].map((i) => (
        <group key={i}>
          <DynLink
            ends={(s) => [s.delta.arms[i]!.shoulder, s.delta.arms[i]!.elbow]}
            radius={0.012}
            color="#2f6fb5"
            shadow
          />
          <DynLink
            ends={(s) => [s.delta.arms[i]!.elbow, s.delta.arms[i]!.wrist]}
            radius={0.005}
            color="#c9d1da"
          />
          <DynBall at={(s) => s.delta.arms[i]!.elbow} radius={0.012} color="#1d4f86" />
        </group>
      ))}
      {/* 엔드이펙터 플랫폼 + 흡착 패드 + 진공 표시등 */}
      <Dyn
        update={(g, s) => {
          g.position.set(...s.delta.effector);
          const lamp = g.children[2] as THREE.Mesh | undefined;
          if (lamp) lamp.visible = s.delta.vacuumOn;
        }}
      >
        <mesh position={[0, 0, 0.02]} rotation={[Math.PI / 2, 0, 0]}>
          <cylinderGeometry
            args={[
              d.geometry.effector_radius + 0.008,
              d.geometry.effector_radius + 0.008,
              0.012,
              20,
            ]}
          />
          <meshStandardMaterial color="#444d58" metalness={0.4} roughness={0.5} />
        </mesh>
        <mesh position={[0, 0, 0.007]} rotation={[Math.PI / 2, 0, 0]}>
          <cylinderGeometry args={[0.006, 0.011, 0.014, 12]} />
          <meshStandardMaterial color="#1b1f24" roughness={0.9} />
        </mesh>
        <mesh position={[0, 0, 0.034]}>
          <sphereGeometry args={[0.009, 12, 8]} />
          <meshBasicMaterial color="#35e06f" />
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
        <mesh>
          <boxGeometry args={[wp.length, wp.width, wp.height]} />
          <meshStandardMaterial color={PIECE_COLOR} roughness={0.6} />
        </mesh>
      </Dyn>
    </group>
  );
}

// ------------------------------------------------------------ 박스 흐름
function BoxFlow() {
  const { cfg } = useTwin();
  const b = cfg.box;
  const x0 = b.infeed_pos[0] - b.size[0] / 2 - 0.02;
  const x1 = b.ur_pick_pos[0] + b.size[0] / 2 + 0.02;
  const slots = cfg.box.slots.length;
  return (
    <group>
      {/* 박스 이송 레일 */}
      <Block
        size={[x1 - x0, b.size[1] + 0.03, b.stand_z]}
        position={[(x0 + x1) / 2, b.station_pos[1], b.stand_z / 2]}
        color="#6b7683"
        shadow
        receive
      />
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
          return new THREE.MeshStandardMaterial({ color, metalness: 0.2, roughness: 0.42 });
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
  return (
    <group>
      <group position={cfg.ur.base} rotation={[0, 0, yaw]}>
        <primitive object={robot} />
      </group>
      <UrHeldBox />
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
      {/* 흡착 그리퍼 */}
      <DynLink ends={(s) => [s.ur.points[6]!, s.ur.tcp]} radius={0.012} color="#2a3038" />
      <DynBall at={(s) => s.ur.tcp} radius={0.016} color="#1b1f24" />
      <UrHeldBox />
    </group>
  );
}

// ------------------------------------------------------------ 적재함·출고부
function CrateArea() {
  const { cfg } = useTwin();
  const c = cfg.crate;
  const slots = cfg.box.slots.length;
  const x0 = c.pos[0] - c.size[0] / 2 - 0.03;
  const x1 = c.ship_to[0] + c.size[0] / 2 + 0.03;
  return (
    <group>
      {/* 출고 롤러 컨베이어 */}
      <Block
        size={[x1 - x0, c.size[1] + 0.05, 0.008]}
        position={[(x0 + x1) / 2, c.pos[1], 0.004]}
        color="#4f7f5a"
        receive
      />
      {Array.from({ length: 9 }, (_, i) => (
        <mesh key={i} position={[x0 + ((i + 0.5) * (x1 - x0)) / 9, c.pos[1], 0.008]}>
          <cylinderGeometry args={[0.006, 0.006, c.size[1] + 0.04, 8]} />
          <meshStandardMaterial color="#a9b4bf" metalness={0.5} roughness={0.4} />
        </mesh>
      ))}
      <Dyn
        update={(g, s) => {
          g.visible = s.crate.visible;
          g.position.set(s.crate.pos[0], s.crate.pos[1], c.size[2] / 2 + 0.008);
        }}
      >
        <OpenShell size={c.size} wall={0.006} color="#3f6fb0" opacity={0.45} />
      </Dyn>
      {Array.from({ length: cfg.CRATE_CAPACITY }, (_, i) => (
        <Dyn
          key={i}
          update={(g, s) => {
            const p = s.crate.stack[i];
            g.visible = s.crate.visible && !!p;
            if (p) g.position.set(p[0], p[1], p[2] + 0.008);
          }}
        >
          <PackBox filled={slots} />
        </Dyn>
      ))}
      {/* 만재 표시(색 + 문자) */}
      <Dyn
        update={(g, s) => {
          g.visible = s.crate.visible && s.crate.full;
          g.position.set(s.crate.pos[0], s.crate.pos[1], c.size[2] + 0.07);
        }}
      >
        <Html center zIndexRange={[4, 0]}>
          <div className="label3d tone-warn">■ 만재 · 출고</div>
        </Html>
      </Dyn>
    </group>
  );
}

// ------------------------------------------------------------ 카메라 마커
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
  return (
    <group>
      <Block size={[0.05, 0.04, 0.04]} position={a.position} color={onA ? '#1f6feb' : '#20262d'} />
      <Block
        size={[0.012, 0.012, 0.25]}
        position={[a.position[0], a.position[1], a.position[2] + 0.14]}
        color="#7c8794"
      />
      <Line
        points={[...corners, corners[0]!]}
        color={onA ? '#1f6feb' : '#5aa2ff'}
        lineWidth={onA ? 2.5 : 1}
      />
      {corners.map((c, i) => (
        <Line
          key={i}
          points={[a.position, c]}
          color={onA ? '#1f6feb' : '#5aa2ff'}
          lineWidth={onA ? 1.5 : 0.6}
          transparent
          opacity={onA ? 0.9 : 0.35}
        />
      ))}
      <Block size={[0.04, 0.05, 0.04]} position={b.position} color={onB ? '#1f6feb' : '#20262d'} />
      <Block
        size={[0.012, 0.012, b.position[2]]}
        position={[b.position[0], b.position[1] - 0.03, b.position[2] / 2]}
        color="#7c8794"
      />
      <Line
        points={[b.position, bTarget]}
        color={onB ? '#1f6feb' : '#5aa2ff'}
        lineWidth={onB ? 2 : 0.8}
        transparent
        opacity={onB ? 0.9 : 0.4}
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

const AIR_POS: Vec3 = [0.2, 0.36, 0.09];

function AirUnit() {
  return (
    <group>
      <mesh position={AIR_POS} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry args={[0.04, 0.04, 0.16, 16]} />
        <meshStandardMaterial color="#b8862b" metalness={0.5} roughness={0.4} />
      </mesh>
      <Block size={[0.1, 0.1, 0.01]} position={[AIR_POS[0], AIR_POS[1], 0.005]} color="#4a5562" />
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
export function TwinScene(props: TwinSceneProps) {
  const { cfg, low } = props;
  const sceneRef = useRef<SceneState | null>(null);
  const ctx = useMemo(() => ({ cfg, sceneRef }), [cfg]);
  const zones = useMemo(() => equipmentZones(cfg), [cfg]);
  const first = VIEW_PRESETS[0]!;
  const frameloop = !props.active ? 'never' : low ? 'demand' : 'always';

  return (
    <Canvas
      frameloop={frameloop}
      dpr={low ? 0.75 : [1, 1.5]}
      shadows={!low}
      gl={{ antialias: !low, powerPreference: 'high-performance' }}
      camera={{ position: w2t(first.position), fov: 38, near: 0.05, far: 30 }}
      onPointerMissed={() => props.onSelect(null)}
    >
      <Ctx.Provider value={ctx}>
        <Driver bufferRef={props.bufferRef} />
        {low && props.active && <Ticker fps={15} />}
        <CameraRig preset={props.preset} token={props.presetToken} />
        <OrbitControls
          makeDefault
          enableDamping={!low}
          maxPolarAngle={Math.PI / 2 + 0.05}
          minDistance={0.3}
          maxDistance={7}
          target={w2t(first.target)}
        />
        {!low && <RoomEnv />}
        <color attach="background" args={['#eef1f4']} />
        <hemisphereLight args={['#ffffff', '#8792a0', low ? 1.1 : 0.6]} />
        <directionalLight
          position={[2.4, 3.4, 1.6]}
          intensity={1.5}
          castShadow={!low}
          shadow-mapSize={[2048, 2048]}
          shadow-bias={-0.0004}
          shadow-camera-left={-2.2}
          shadow-camera-right={2.2}
          shadow-camera-top={2.2}
          shadow-camera-bottom={-2.2}
          shadow-camera-near={0.5}
          shadow-camera-far={8}
        />
        {/* 월드 좌표계(+Z 위)를 three(+Y 위)로 돌려 놓습니다. 이 그룹 안은 line.yaml 좌표 그대로. */}
        <group rotation={[-Math.PI / 2, 0, 0]}>
          <Workbench />
          <Conveyor />
          <Pieces />
          <TargetRing />
          <DeltaRobot />
          <BoxFlow />
          <UrRobot safety={props.urSafety} />
          <CrateArea />
          <CameraMarkers selected={props.selected} />
          <AirUnit />
          {zones.map((z) => (
            <EquipmentZone
              key={z.code}
              zone={z}
              label={props.labels[z.code]}
              selected={props.selected === z.code}
              showLabel={!low}
              onSelect={props.onSelect}
            />
          ))}
        </group>
      </Ctx.Provider>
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
