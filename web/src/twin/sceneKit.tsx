// 3D 장면 공용 부품: 장면 컨텍스트, 매 프레임 갱신 그룹(Dyn), 기본 형상.
import { useFrame } from '@react-three/fiber';
import { createContext, useContext, useRef, type ReactNode, type RefObject } from 'react';
import * as THREE from 'three';
import type { SceneState } from './sceneState';
import type { LineConfig, LineSnapshot, Vec3 } from './types';

/** 조작반 버튼(3D 클릭 → 확인 대화상자 → 상위 명령 · 감사 로그) */
export type PanelAction = 'start' | 'stop' | 'reset' | 'estop';
/** HMI 화면의 카메라 영상: stream = 서버 스냅샷 폴링, synthetic = 합성(목 모드), off = 표시 안 함 */
export type CameraMode = 'stream' | 'synthetic' | 'off';

export interface TwinCtx {
  cfg: LineConfig;
  sceneRef: RefObject<SceneState | null>;
  /** 설비 번호(1~4) */
  cell: number;
  /** 박스 안 · 델타가 든 공작물 재질 — 생산 색(제품)에 맞춰 매 프레임 갱신 */
  pieceMat: THREE.MeshStandardMaterial;
  /** 보간 전 최신 스냅샷(HMI 합성 카메라용) */
  snapRef: RefObject<LineSnapshot | null>;
  cameraMode: CameraMode;
  /** 설비 화면(포커스) 여부 — 다른 설비는 카메라 갱신을 늦춤 */
  focused: boolean;
  onPanel?: (cell: number, action: PanelAction) => void;
}
export const Ctx = createContext<TwinCtx | null>(null);
export const useTwin = (): TwinCtx => {
  const v = useContext(Ctx);
  if (!v) throw new Error('TwinScene 밖에서 사용할 수 없습니다.');
  return v;
};

/** 월드(+Z 위) → three(+Y 위) */
export const w2t = (p: Vec3): THREE.Vector3 => new THREE.Vector3(p[0], p[2], -p[1]);

export function Dyn(props: {
  update: (g: THREE.Group, s: SceneState) => void;
  children?: ReactNode;
}) {
  const ref = useRef<THREE.Group>(null);
  const { sceneRef } = useTwin();
  useFrame(() => {
    const s = sceneRef.current;
    if (ref.current && s) props.update(ref.current, s);
  });
  return <group ref={ref}>{props.children}</group>;
}

export function Block(props: {
  size: Vec3;
  position: Vec3;
  color: string;
  opacity?: number;
  shadow?: boolean;
  receive?: boolean;
}) {
  return (
    <mesh position={props.position} castShadow={props.shadow} receiveShadow={props.receive}>
      <boxGeometry args={props.size} />
      <meshStandardMaterial
        color={props.color}
        roughness={0.8}
        transparent={props.opacity !== undefined}
        opacity={props.opacity ?? 1}
      />
    </mesh>
  );
}

/** 윗면이 열린 상자(바닥 + 벽 4면). 원점은 상자 중심. */
export function OpenShell({
  size,
  wall,
  color,
  opacity,
}: {
  size: Vec3;
  wall: number;
  color: string;
  opacity?: number;
}) {
  const [sx, sy, sz] = size;
  return (
    <group>
      <Block size={[sx, sy, wall]} position={[0, 0, -sz / 2 + wall / 2]} color={color} shadow />
      <Block
        size={[sx, wall, sz]}
        position={[0, sy / 2 - wall / 2, 0]}
        color={color}
        opacity={opacity}
      />
      <Block
        size={[sx, wall, sz]}
        position={[0, -sy / 2 + wall / 2, 0]}
        color={color}
        opacity={opacity}
      />
      <Block
        size={[wall, sy, sz]}
        position={[sx / 2 - wall / 2, 0, 0]}
        color={color}
        opacity={opacity}
      />
      <Block
        size={[wall, sy, sz]}
        position={[-sx / 2 + wall / 2, 0, 0]}
        color={color}
        opacity={opacity}
      />
    </group>
  );
}
