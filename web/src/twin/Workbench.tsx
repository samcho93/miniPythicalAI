// MPS 실습 작업대: 알루미늄 프로파일 프레임 + 슬롯 상판 + 아래 유리 캐비닛(PC · PLC 제어반),
// 상판 위 조작반 · 경광등 · HMI 모니터. 월드 좌표(+Z 위, 상판 윗면 = z 0) 기준.
// 표시등(경광등 · 버튼 램프 · PLC LED)은 라인 상태를 그대로 보여 주고, HMI 화면에는 카메라 A · B 영상을 띄웁니다.
// 조작반 버튼은 클릭하면 화면이 확인 대화상자를 띄워 상위 명령(기동 · 정지 · 리셋)을 보냅니다(감사 로그).
// 비상정지는 시뮬레이터의 가상 입력만 바꿉니다 — 실제 비상정지 회로는 하드웨어 책임(불변 원칙 2).
import { Html } from '@react-three/drei';
import { useFrame } from '@react-three/fiber';
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import * as THREE from 'three';
import { mergeParts, Profile } from './parts';
import { Block, Dyn, useTwin, type CameraMode, type PanelAction } from './sceneKit';
import { CAM_H, CAM_W, drawCameraA, drawCameraB } from './syntheticCamera';
import type { SceneState } from './sceneState';
import type { Vec3 } from './types';

const ALU = { color: '#c3c9cf', metalness: 0.65, roughness: 0.32 };
const PROFILE = 0.045;
const TOP_T = 0.03;

/** 슬롯 상판 텍스처(홈 간격 40 mm, 길이 방향 = X) */
function useSlotTexture(lenX: number, lenY: number): THREE.CanvasTexture {
  return useMemo(() => {
    const c = document.createElement('canvas');
    c.width = 64;
    c.height = 256;
    const g = c.getContext('2d')!;
    const grad = g.createLinearGradient(0, 0, 0, 256);
    grad.addColorStop(0, '#d3d8dd');
    grad.addColorStop(1, '#c4cad0');
    g.fillStyle = grad;
    g.fillRect(0, 0, 64, 256);
    for (let i = 0; i < 8; i++) {
      const y = i * 32;
      g.fillStyle = '#6e767e';
      g.fillRect(0, y + 13, 64, 6);
      g.fillStyle = '#9aa2aa';
      g.fillRect(0, y + 12, 64, 1);
      g.fillStyle = '#eef1f3';
      g.fillRect(0, y + 19, 64, 1);
    }
    const tex = new THREE.CanvasTexture(c);
    tex.wrapS = THREE.RepeatWrapping;
    tex.wrapT = THREE.RepeatWrapping;
    tex.repeat.set(lenX / 0.2, lenY / 0.32);
    tex.anisotropy = 8;
    tex.colorSpace = THREE.SRGBColorSpace;
    return tex;
  }, [lenX, lenY]);
}

/** 상태에 따라 켜지는 표시등(색 + 밝기). 꺼지면 어두운 같은 색. */
function Lamp(props: {
  on: (s: SceneState) => boolean;
  color: string;
  position: Vec3;
  radius?: number;
  height?: number;
  box?: Vec3;
  blink?: boolean;
}) {
  const { sceneRef } = useTwin();
  const mat = useMemo(
    () =>
      new THREE.MeshStandardMaterial({
        color: new THREE.Color(props.color).multiplyScalar(0.25),
        emissive: new THREE.Color(props.color),
        emissiveIntensity: 0,
        roughness: 0.3,
      }),
    [props.color],
  );
  useEffect(() => () => mat.dispose(), [mat]);
  useFrame(({ clock }) => {
    const s = sceneRef.current;
    let on = !!s && props.on(s);
    if (on && props.blink) on = Math.floor(clock.elapsedTime * 2) % 2 === 0;
    mat.emissiveIntensity = on ? 2.2 : 0.04;
  });
  return (
    <mesh
      position={props.position}
      material={mat}
      rotation={props.box ? undefined : [Math.PI / 2, 0, 0]}
    >
      {props.box ? (
        <boxGeometry args={props.box} />
      ) : (
        <cylinderGeometry
          args={[props.radius ?? 0.004, props.radius ?? 0.004, props.height ?? 0.004, 18]}
        />
      )}
    </mesh>
  );
}

// ------------------------------------------------------------ 프레임 · 상판 · 캐비닛
function Frame() {
  const { cfg } = useTwin();
  const [x0, x1] = cfg.workbench.x_range;
  const [y0, y1] = cfg.workbench.y_range;
  const h = cfg.workbench.height;
  const lx = x1 - x0;
  const ly = y1 - y0;
  const cx = (x0 + x1) / 2;
  const cy = (y0 + y1) / 2;
  const p = PROFILE;
  const zTop = -TOP_T;
  const zBot = -h + 0.07;
  const postH = zTop - zBot;
  const tex = useSlotTexture(lx, ly);
  useEffect(() => () => tex.dispose(), [tex]);
  const posts: [number, number][] = [
    [x0 + p / 2, y0 + p / 2],
    [x1 - p / 2, y0 + p / 2],
    [x0 + p / 2, y1 - p / 2],
    [x1 - p / 2, y1 - p / 2],
    [cx, y0 + p / 2], // 앞 문 가운데 기둥
    [cx, y1 - p / 2],
  ];
  const glass = { color: '#bcd7ee', transparent: true, opacity: 0.16, roughness: 0.05 };
  const gh = postH - 2 * p;
  const gz = zBot + p + gh / 2;
  return (
    <group>
      {/* 슬롯 상판 + 테두리 */}
      <mesh position={[cx, cy, -TOP_T / 2]} receiveShadow castShadow>
        <boxGeometry args={[lx, ly, TOP_T]} />
        <meshStandardMaterial attach="material-0" {...ALU} />
        <meshStandardMaterial attach="material-1" {...ALU} />
        <meshStandardMaterial attach="material-2" color="#1d2125" roughness={0.6} />
        <meshStandardMaterial attach="material-3" color="#1d2125" roughness={0.6} />
        <meshStandardMaterial attach="material-4" map={tex} metalness={0.55} roughness={0.38} />
        <meshStandardMaterial attach="material-5" {...ALU} />
      </mesh>
      {/* 기둥 · 가로대(위 · 아래) */}
      {posts.map(([x, y], i) => (
        <Profile key={i} size={[p, p, postH]} position={[x, y, zBot + postH / 2]} />
      ))}
      {[zTop - p / 2, zBot + p / 2].map((z) => (
        <group key={z}>
          <Profile size={[lx, p, p]} position={[cx, y0 + p / 2, z]} />
          <Profile size={[lx, p, p]} position={[cx, y1 - p / 2, z]} />
          <Profile size={[p, ly, p]} position={[x0 + p / 2, cy, z]} />
          <Profile size={[p, ly, p]} position={[x1 - p / 2, cy, z]} />
        </group>
      ))}
      {/* 바닥판 */}
      <mesh position={[cx, cy, zBot + 0.006]} receiveShadow>
        <boxGeometry args={[lx - 2 * p, ly - 2 * p, 0.012]} />
        <meshStandardMaterial color="#8d959d" metalness={0.3} roughness={0.6} />
      </mesh>
      {/* 유리 패널: 앞(문 2짝) · 옆 · 뒤 */}
      {[x0 + p + (cx - x0 - 1.5 * p) / 2, cx + p / 2 + (x1 - cx - 1.5 * p) / 2].map((x) => (
        <mesh key={x} position={[x, y0 + p / 2, gz]}>
          <boxGeometry args={[(lx - 3 * p) / 2, 0.006, gh]} />
          <meshStandardMaterial {...glass} />
        </mesh>
      ))}
      {[x0 + p / 2, x1 - p / 2].map((x) => (
        <mesh key={x} position={[x, cy, gz]}>
          <boxGeometry args={[0.006, ly - 2 * p, gh]} />
          <meshStandardMaterial {...glass} />
        </mesh>
      ))}
      {/* 문 손잡이 */}
      {[cx - 0.06, cx + 0.06].map((x) => (
        <mesh key={x} position={[x, y0 - 0.02, gz + 0.05]} rotation={[Math.PI / 2, 0, 0]}>
          <cylinderGeometry args={[0.007, 0.007, 0.24, 12]} />
          <meshStandardMaterial color="#e4e7ea" metalness={0.9} roughness={0.2} />
        </mesh>
      ))}
      {/* 바퀴 */}
      {posts.slice(0, 4).map(([x, y], i) => (
        <group key={i} position={[x, y, zBot - 0.04]}>
          <Block size={[0.05, 0.05, 0.01]} position={[0, 0, 0.035]} color="#2b2f33" />
          <mesh rotation={[0, 0, Math.PI / 2]}>
            <cylinderGeometry args={[0.032, 0.032, 0.025, 18]} />
            <meshStandardMaterial color="#1c1f22" roughness={0.8} />
          </mesh>
        </group>
      ))}
      {/* 작업 구역 안전선(황색). 바닥은 장면(Scene.Floor)이 설비 배치 전체에 깝니다. */}
      {(
        [
          [
            [lx + 0.6, 0.05],
            [cx, y0 - 0.3],
          ],
          [
            [lx + 0.6, 0.05],
            [cx, y1 + 0.3],
          ],
          [
            [0.05, ly + 0.6],
            [x0 - 0.3, cy],
          ],
          [
            [0.05, ly + 0.6],
            [x1 + 0.3, cy],
          ],
        ] as const
      ).map(([[sx, sy], [px, py]], i) => (
        <mesh key={i} position={[px, py, -h + 0.0005]}>
          <planeGeometry args={[sx, sy]} />
          <meshStandardMaterial color="#f0c419" roughness={0.6} />
        </mesh>
      ))}
    </group>
  );
}

// ------------------------------------------------------------ 캐비닛 안: PC · PLC
/** 캐비닛 안 라벨: 상판에 가려지므로 시점이 상판보다 낮을 때만 표시(HTML 라벨은 3D 가림이 없음) */
function CabinetLabel({ position, text }: { position: Vec3; text: string }) {
  const ref = useRef<HTMLDivElement>(null);
  useFrame(({ camera }) => {
    // three 좌표 y = 월드 z(상판 윗면 = 0)
    if (ref.current) ref.current.style.display = camera.position.y < 0.02 ? '' : 'none';
  });
  return (
    <Html position={position} center zIndexRange={[3, 0]}>
      <div ref={ref} className="label3d" style={{ display: 'none' }}>
        {text}
      </div>
    </Html>
  );
}

function MiniPC({ position }: { position: Vec3 }) {
  return (
    <group position={position}>
      <Block size={[0.2, 0.42, 0.42]} position={[0, 0, 0.21]} color="#2c333b" shadow />
      <Block size={[0.004, 0.36, 0.1]} position={[-0.101, 0, 0.32]} color="#3c444d" />
      {[0.25, 0.2, 0.15, 0.1].map((z) => (
        <Block key={z} size={[0.004, 0.3, 0.004]} position={[-0.102, 0, z]} color="#1a1f24" />
      ))}
      <Lamp
        on={() => true}
        color="#4aa8ff"
        position={[-0.103, -0.14, 0.38]}
        box={[0.002, 0.01, 0.01]}
      />
      <CabinetLabel position={[0, 0, 0.5]} text="PC (엣지 게이트웨이 · 웹 서버)" />
    </group>
  );
}

/** PLC 제어반: 뒤판에 DIN 레일 · 배선 덕트 · 차단기 · 단자대 · PLC 베이스(전원 · CPU · I/O · 이더넷) */
function PlcPanel({ position }: { position: Vec3 }) {
  const mods: { w: number; color: string; kind: 'psu' | 'cpu' | 'in' | 'out' | 'eth' }[] = [
    { w: 0.055, color: '#c9ced3', kind: 'psu' },
    { w: 0.028, color: '#30363d', kind: 'cpu' },
    { w: 0.028, color: '#30363d', kind: 'in' },
    { w: 0.028, color: '#30363d', kind: 'in' },
    { w: 0.028, color: '#30363d', kind: 'out' },
    { w: 0.028, color: '#30363d', kind: 'out' },
    { w: 0.028, color: '#30363d', kind: 'eth' },
  ];
  const total = mods.reduce((a, m) => a + m.w + 0.002, 0);
  const centers = mods.reduce<number[]>((acc, m, i) => {
    const prev = i === 0 ? -total / 2 : acc[i - 1]! + mods[i - 1]!.w / 2 + 0.002;
    acc.push(prev + m.w / 2);
    return acc;
  }, []);
  const running = (s: SceneState) => s.line.state === 'RUNNING';
  // 움직이지 않는 부품(뒤판 · 덕트 · 레일 · 모듈 몸체 · 차단기 · 단자대)은 한 형상으로 병합
  const body = useMemo(() => {
    const parts: { geo: THREE.BufferGeometry; pos: Vec3; color: string }[] = [];
    const add = (size: Vec3, pos: Vec3, color: string) =>
      parts.push({ geo: new THREE.BoxGeometry(...size), pos, color });
    add([0.62, 0.006, 0.5], [0, 0.003, 0], '#aab2ba');
    for (const z of [0.2, -0.2]) add([0.58, 0.04, 0.04], [0, -0.02, z], '#8f979f');
    add([0.5, 0.008, 0.035], [0, -0.004, 0.04], '#b5bcc3');
    mods.forEach((m, i) => {
      const cx = centers[i]!;
      add([m.w, 0.11, 0.1], [cx, -0.055, 0.04], m.color);
      add([m.w * 0.85, 0.002, 0.022], [cx, -0.111, 0.07], '#20262c');
      if (m.kind === 'eth') add([0.014, 0.004, 0.012], [cx, -0.112, 0.03], '#3a3f45');
    });
    for (const bx of [-0.24, -0.21, -0.18]) add([0.026, 0.07, 0.08], [bx, -0.035, -0.1], '#f2f3f4');
    for (let k = 0; k < 16; k++)
      add([0.01, 0.04, 0.05], [-0.1 + k * 0.011, -0.02, -0.1], k % 4 === 3 ? '#e1b12c' : '#b9bfc5');
    return mergeParts(parts);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => () => body.dispose(), [body]);
  return (
    // 뒤판(XZ 평면)에 붙어 −Y(앞)을 바라봄
    <group position={position} scale={1.35}>
      <mesh geometry={body} castShadow receiveShadow>
        <meshStandardMaterial vertexColors roughness={0.6} metalness={0.15} />
      </mesh>
      {mods.map((m, i) => {
        const cx = centers[i]!;
        const front = -0.06;
        return (
          <group key={i} position={[cx, 0, 0.04]}>
            {m.kind === 'psu' && (
              <Lamp
                on={() => true}
                color="#35e06f"
                position={[0, front - 0.053, 0.03]}
                box={[0.006, 0.002, 0.004]}
              />
            )}
            {m.kind === 'cpu' && (
              <>
                <Lamp
                  on={running}
                  color="#35e06f"
                  position={[-0.006, front - 0.053, 0.036]}
                  box={[0.005, 0.002, 0.004]}
                />
                <Lamp
                  on={(s) => s.line.state === 'ERROR'}
                  blink
                  color="#ff3b30"
                  position={[0.006, front - 0.053, 0.036]}
                  box={[0.005, 0.002, 0.004]}
                />
                <Lamp
                  on={() => true}
                  color="#35e06f"
                  position={[-0.006, front - 0.053, 0.026]}
                  box={[0.005, 0.002, 0.004]}
                />
              </>
            )}
            {(m.kind === 'in' || m.kind === 'out') &&
              Array.from({ length: 8 }, (_, k) => (
                <Lamp
                  key={k}
                  on={(s) => {
                    const c = s.line.counters;
                    const v =
                      m.kind === 'in'
                        ? [
                            s.line.interlocks.estop_ok,
                            s.line.interlocks.door_ok,
                            s.line.interlocks.air_ok,
                            s.line.auto_mode,
                            (c.infeed & 1) === 1,
                            c.box_count > 0,
                            c.crate_count > 0,
                            (c.good & 2) === 2,
                          ]
                        : [
                            running(s),
                            running(s),
                            s.line.lamps.green,
                            s.line.lamps.yellow,
                            s.line.lamps.red,
                            s.line.lamps.buzzer,
                            c.crate_count >= c.crate_target,
                            false,
                          ];
                    return !!v[k];
                  }}
                  color={m.kind === 'in' ? '#35e06f' : '#ffb020'}
                  position={[
                    ((k % 2) - 0.5) * 0.008,
                    front - 0.053,
                    0.038 - Math.floor(k / 2) * 0.005,
                  ]}
                  box={[0.004, 0.002, 0.003]}
                />
              ))}
          </group>
        );
      })}
      <CabinetLabel position={[0, -0.08, 0.27]} text="PLC 제어반 (MELSEC · 기종 미정)" />
    </group>
  );
}

// ------------------------------------------------------------ 상판 위: 조작반 · 경광등 · HMI
/** 조작반 버튼: 클릭하면 화면이 확인 대화상자를 띄우고(상위 명령 · 감사 로그), 장면은 눌림만 보여 줍니다. */
function PanelButton(props: {
  action: PanelAction;
  title: string;
  position: Vec3;
  children: ReactNode;
}) {
  const { onPanel, cell } = useTwin();
  const [hover, setHover] = useState(false);
  useEffect(() => {
    if (!hover) return;
    document.body.style.cursor = 'pointer';
    return () => {
      document.body.style.cursor = '';
    };
  }, [hover]);
  if (!onPanel) return <group position={props.position}>{props.children}</group>;
  return (
    <group
      position={props.position}
      scale={hover ? 1.08 : 1}
      onClick={(e) => {
        e.stopPropagation();
        onPanel(cell, props.action);
      }}
      onPointerOver={(e) => {
        e.stopPropagation();
        setHover(true);
      }}
      onPointerOut={() => setHover(false)}
    >
      {props.children}
      {hover && (
        <Html position={[0, -0.03, 0.05]} center zIndexRange={[20, 10]}>
          <span className="panel-tip">{props.title}</span>
        </Html>
      )}
    </group>
  );
}

/** 비상정지(버섯형, 누르면 잠김): 시뮬레이터의 비상정지 입력(X0)이 끊기면 눌린 모양 */
function EStopButton() {
  return (
    <PanelButton
      action="estop"
      title="비상정지 (누름 / 당겨서 해제)"
      position={[0.07, -0.005, 0.09]}
    >
      <mesh position={[0, 0.002, -0.002]} rotation={[Math.PI / 2 + 0.35, 0, 0]}>
        <cylinderGeometry args={[0.03, 0.03, 0.004, 24]} />
        <meshStandardMaterial color="#f2c21b" roughness={0.5} />
      </mesh>
      <Dyn
        update={(g, s) => {
          // 눌림 = 비상정지 입력 끊김(estop_ok=false): 버섯 머리가 6 mm 들어감
          const pressed = !s.line.interlocks.estop_ok;
          g.position.set(0, pressed ? 0.004 : 0, pressed ? 0.002 : 0.008);
        }}
      >
        <mesh rotation={[Math.PI / 2 + 0.35, 0, 0]}>
          <cylinderGeometry args={[0.022, 0.018, 0.02, 24]} />
          <meshStandardMaterial color="#d61f1f" roughness={0.35} />
        </mesh>
      </Dyn>
    </PanelButton>
  );
}

function OperationPanel({ position }: { position: Vec3 }) {
  return (
    <group position={position}>
      <Block size={[0.24, 0.12, 0.06]} position={[0, 0, 0.03]} color="#eceef0" shadow />
      <mesh position={[0, -0.01, 0.07]} rotation={[0.35, 0, 0]} castShadow>
        <boxGeometry args={[0.24, 0.11, 0.03]} />
        <meshStandardMaterial color="#e2e5e8" roughness={0.5} />
      </mesh>
      <Block size={[0.24, 0.02, 0.006]} position={[0, -0.04, 0.094]} color="#2f6fb5" />
      {/* 버튼: 기동(녹, 운전 중 점등) · 정지(적) · 리셋(황, 이상 시 점멸) — 클릭하면 확인 후 상위 명령 */}
      <PanelButton action="start" title="기동" position={[-0.08, -0.005, 0.094]}>
        <Lamp
          on={(s) => s.line.state === 'RUNNING'}
          color="#2fd15b"
          position={[0, 0, 0]}
          radius={0.012}
        />
      </PanelButton>
      <PanelButton action="stop" title="정지" position={[-0.04, -0.005, 0.094]}>
        <Lamp
          on={(s) => s.line.state === 'READY' || s.line.state === 'PAUSED'}
          color="#ff4d4d"
          position={[0, 0, 0]}
          radius={0.012}
        />
      </PanelButton>
      <PanelButton action="reset" title="리셋" position={[0.0, -0.005, 0.094]}>
        <Lamp
          on={(s) => s.line.state === 'ERROR'}
          blink
          color="#ffc21a"
          position={[0, 0, 0]}
          radius={0.012}
        />
      </PanelButton>
      <EStopButton />
    </group>
  );
}

function StackLight({ position }: { position: Vec3 }) {
  const L = (s: SceneState) => s.line.lamps;
  return (
    <group position={position}>
      <Block size={[0.06, 0.06, 0.01]} position={[0, 0, 0.005]} color="#30363d" />
      <mesh position={[0, 0, 0.2]} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry args={[0.009, 0.009, 0.38, 12]} />
        <meshStandardMaterial {...ALU} />
      </mesh>
      {(
        [
          ['#2fd15b', (s: SceneState) => L(s).green, false],
          ['#ffc21a', (s: SceneState) => L(s).yellow, false],
          ['#ff3b30', (s: SceneState) => L(s).red, true],
        ] as const
      ).map(([color, on, blink], i) => (
        <group key={color} position={[0, 0, 0.41 + i * 0.045]}>
          <Lamp
            on={on}
            blink={blink}
            color={color}
            position={[0, 0, 0]}
            radius={0.016}
            height={0.036}
          />
          <mesh rotation={[Math.PI / 2, 0, 0]}>
            <cylinderGeometry args={[0.025, 0.025, 0.042, 20]} />
            <meshStandardMaterial
              color={color}
              transparent
              opacity={0.35}
              roughness={0.2}
              depthWrite={false}
            />
          </mesh>
        </group>
      ))}
      <mesh position={[0, 0, 0.55]} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry args={[0.024, 0.026, 0.02, 20]} />
        <meshStandardMaterial color="#2b3036" />
      </mesh>
    </group>
  );
}

const HMI_W = 640;
const HMI_H = 400;
const BAR_H = 64;

/** 카메라 영상 받기: stream = 서버 스냅샷(JPEG) 폴링, synthetic = 최신 스냅샷으로 합성 그림 */
function useCameraFrames(cell: number, mode: CameraMode, focused: boolean) {
  const frames = useRef<Record<'a' | 'b', CanvasImageSource | null>>({ a: null, b: null });
  const synth = useMemo(() => {
    const mk = () => {
      const c = document.createElement('canvas');
      c.width = CAM_W;
      c.height = CAM_H;
      return c;
    };
    return { a: mk(), b: mk() };
  }, []);
  useEffect(() => {
    // 서버 영상은 선택한 설비만 받습니다(서버 부하 · 연결 수 제한)
    if (mode !== 'stream' || !focused) return;
    let stop = false;
    const period = 1000;
    const tick = async () => {
      for (const id of ['a', 'b'] as const) {
        try {
          const r = await fetch(`/api/line/cameras/${id}/snapshot?cell=${cell}`);
          if (!r.ok) throw new Error(String(r.status));
          const bmp = await createImageBitmap(await r.blob());
          const old = frames.current[id];
          frames.current[id] = bmp;
          if (old instanceof ImageBitmap) old.close();
        } catch {
          frames.current[id] = null;
        }
      }
      if (!stop) timer = window.setTimeout(() => void tick(), period);
    };
    let timer = window.setTimeout(() => void tick(), 50);
    return () => {
      stop = true;
      window.clearTimeout(timer);
    };
  }, [cell, mode, focused]);
  return { frames, synth };
}

/** HMI 모니터(LCD): 위쪽 상태 줄 + 카메라 A(검출) · 카메라 B(예지보전) 영상 2분할. */
function HmiMonitor({ position, yaw }: { position: Vec3; yaw: number }) {
  const { sceneRef, snapRef, cfg, cell, cameraMode, focused } = useTwin();
  const { canvas, tex } = useMemo(() => {
    const c = document.createElement('canvas');
    c.width = HMI_W;
    c.height = HMI_H;
    const t = new THREE.CanvasTexture(c);
    t.colorSpace = THREE.SRGBColorSpace;
    t.anisotropy = 4;
    return { canvas: c, tex: t };
  }, []);
  useEffect(() => () => tex.dispose(), [tex]);
  const { frames, synth } = useCameraFrames(cell, cameraMode, focused);
  const last = useRef(0);
  useFrame(({ clock }) => {
    const period = cameraMode === 'off' || !focused ? 0.5 : 0.2;
    if (clock.elapsedTime - last.current < period) return;
    last.current = clock.elapsedTime;
    const s = sceneRef.current;
    const g = canvas.getContext('2d');
    if (!g) return;
    g.fillStyle = '#071018';
    g.fillRect(0, 0, HMI_W, HMI_H);
    g.fillStyle = '#13303f';
    g.fillRect(0, 0, HMI_W, BAR_H);
    g.font = 'bold 22px sans-serif';
    g.fillStyle = '#e8f6ff';
    g.fillText(`MINI FACTORY  CELL #${cell}`, 14, 28);
    if (s) {
      const st = s.line.state;
      g.fillStyle = st === 'RUNNING' ? '#35e06f' : st === 'ERROR' ? '#ff5a4f' : '#ffc21a';
      g.font = 'bold 24px sans-serif';
      g.fillText(st, HMI_W - 150, 28);
      const c = s.line.counters;
      g.font = '17px monospace';
      g.fillStyle = '#cfe8f5';
      g.fillText(
        `OK ${c.good}  NG ${c.defect}  BOX ${c.box_count}/4  CRATE ${c.crate_count}/${c.crate_target}  SHIP ${c.crates_shipped}`,
        14,
        54,
      );
      if (!s.line.interlocks.estop_ok) {
        g.fillStyle = '#ff3b30';
        g.font = 'bold 20px sans-serif';
        g.fillText('E-STOP', HMI_W - 150, 54);
      }
    }
    // 카메라 2분할
    const pad = 8;
    const w = (HMI_W - pad * 3) / 2;
    const h = (w * CAM_H) / CAM_W;
    const y = BAR_H + pad + 18;
    const snap = snapRef.current;
    (['a', 'b'] as const).forEach((id, k) => {
      const x = pad + k * (w + pad);
      g.fillStyle = '#9fc3d6';
      g.font = '15px sans-serif';
      g.fillText(id === 'a' ? 'CAM A · 공작물 검출' : 'CAM B · 예지보전', x, y - 5);
      let src: CanvasImageSource | null = null;
      if (!focused) src = null;
      else if (cameraMode === 'stream') src = frames.current[id];
      else if (cameraMode === 'synthetic' && snap) {
        const sc = synth[id].getContext('2d');
        if (sc) {
          if (id === 'a') drawCameraA(sc, snap, cfg);
          else drawCameraB(sc, snap, cfg);
          src = synth[id];
        }
      }
      if (src) g.drawImage(src, x, y, w, h);
      else {
        g.fillStyle = '#0f1c25';
        g.fillRect(x, y, w, h);
        g.fillStyle = '#5d7686';
        g.font = '16px sans-serif';
        g.fillText(
          cameraMode === 'off'
            ? '영상 끔(저품질)'
            : !focused
              ? '설비 선택 시 영상'
              : '영상 대기 중',
          x + 12,
          y + h / 2,
        );
      }
      g.strokeStyle = '#27485a';
      g.strokeRect(x + 0.5, y + 0.5, w - 1, h - 1);
    });
    if (s?.line.error_text) {
      g.fillStyle = '#ff5a4f';
      g.font = '16px sans-serif';
      g.fillText(s.line.error_text.slice(0, 48), pad, HMI_H - 10);
    }
    tex.needsUpdate = true;
  });
  // 화면 16:10(0.32 × 0.2 m)
  return (
    <group position={position} rotation={[0, 0, yaw]}>
      <Block size={[0.12, 0.09, 0.008]} position={[0, 0.02, 0.004]} color="#30363d" />
      <mesh position={[0, 0.03, 0.1]}>
        <boxGeometry args={[0.03, 0.022, 0.19]} />
        <meshStandardMaterial {...ALU} />
      </mesh>
      <group position={[0, 0, 0.28]} rotation={[0.2, 0, 0]}>
        <Block size={[0.34, 0.025, 0.22]} position={[0, 0.012, 0]} color="#1a1d21" shadow />
        <mesh position={[0, -0.0015, 0]} rotation={[Math.PI / 2, 0, 0]}>
          <planeGeometry args={[0.32, 0.2]} />
          <meshBasicMaterial map={tex} side={THREE.DoubleSide} toneMapped={false} />
        </mesh>
      </group>
    </group>
  );
}

export function Workbench() {
  const { cfg } = useTwin();
  const [x0, x1] = cfg.workbench.x_range;
  const [y0, y1] = cfg.workbench.y_range;
  const h = cfg.workbench.height;
  const zShelf = -h + 0.07 + 0.012;
  return (
    <group>
      <group userData={{ cad: 'FRAME', cadName: '작업대' }}>
        <Frame />
      </group>
      <group userData={{ cad: 'CABINET', cadName: '미니 PC' }}>
        <MiniPC position={[x0 + 0.25, y0 + 0.4, zShelf]} />
      </group>
      <group userData={{ cad: 'CABINET', cadName: 'PLC 제어반' }}>
        <PlcPanel position={[(x0 + x1) / 2 + 0.22, y1 - PROFILE - 0.01, -h / 2 + 0.02]} />
      </group>
      <group userData={{ cad: 'PANEL', cadName: '조작반' }}>
        <OperationPanel position={[x0 + 0.2, y0 + 0.12, 0]} />
      </group>
      <group userData={{ cad: 'PANEL', cadName: '경광등' }}>
        <StackLight position={[x0 + 0.08, y1 - 0.1, 0]} />
      </group>
      <group userData={{ cad: 'PANEL', cadName: 'HMI 모니터' }}>
        <HmiMonitor position={[x1 - 0.2, y0 + 0.13, 0]} yaw={0.3} />
      </group>
    </group>
  );
}
