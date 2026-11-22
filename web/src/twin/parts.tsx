// 실사형 기구 부품: 알루미늄 프로파일, 골판지 박스, 플라스틱 적재함, 기어드 모터, 산업용 카메라,
// 공압 FRL 유닛, 롤러 컨베이어. 텍스처는 캔버스로 한 번만 만들어 공유합니다(외부 파일 없음).
// 월드 좌표(+Z 위) 기준이며, 모두 읽기 전용 시각화입니다.
import { useEffect, useMemo } from 'react';
import * as THREE from 'three';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import type { Vec3 } from './types';

// ------------------------------------------------------------ 형상 병합(그리기 호출 수 절감)
interface Part {
  geo: THREE.BufferGeometry;
  pos?: Vec3;
  rot?: Vec3;
  color?: string; // 하나라도 있으면 정점 색으로 병합(재질 vertexColors)
}
/** 병합된 형상의 원래 기본 형상(CAD 내보내기에서 정확한 솔리드로 다시 만듦) */
export interface CadSource {
  type: string;
  params: Record<string, unknown>;
  matrix: number[];
  color: string | null;
}
const _m = new THREE.Matrix4();
const _q = new THREE.Quaternion();
const _e = new THREE.Euler();
const _one = new THREE.Vector3(1, 1, 1);
const _p = new THREE.Vector3();

/** 여러 기본 형상을 위치 · 회전 적용 후 하나로 합칩니다(재질 1개 = 그리기 1회). */
export function mergeParts(parts: Part[]): THREE.BufferGeometry {
  const colored = parts.some((p) => p.color);
  // CAD 내보내기용: 병합 전 원래 기본 형상(종류 · 치수 · 배치)을 기록해 둡니다(그리기에는 영향 없음).
  const cadParts: CadSource[] = [];
  const list = parts.map((p) => {
    const g = p.geo;
    _e.set(...(p.rot ?? [0, 0, 0]));
    _m.compose(_p.set(...(p.pos ?? [0, 0, 0])), _q.setFromEuler(_e), _one);
    cadParts.push({
      type: g.type,
      params: { ...(g as unknown as { parameters?: Record<string, unknown> }).parameters },
      matrix: _m.toArray(),
      color: p.color ?? null,
    });
    g.applyMatrix4(_m);
    if (colored) {
      const c = new THREE.Color(p.color ?? '#ffffff');
      const n = g.getAttribute('position').count;
      const arr = new Float32Array(n * 3);
      for (let i = 0; i < n; i++) arr.set([c.r, c.g, c.b], i * 3);
      g.setAttribute('color', new THREE.BufferAttribute(arr, 3));
    }
    return g;
  });
  const out = mergeGeometries(list, false);
  list.forEach((g) => g.dispose());
  if (!out) throw new Error('형상 병합 실패');
  out.userData.cadParts = cadParts;
  return out;
}

/** 같은 치수의 정적 형상은 한 번만 만들어 공유(장면 수명 동안 유지) */
const geoCache = new Map<string, THREE.BufferGeometry>();
function cached(key: string, make: () => THREE.BufferGeometry): THREE.BufferGeometry {
  let g = geoCache.get(key);
  if (!g) geoCache.set(key, (g = make()));
  return g;
}
const box = (x: number, y: number, z: number) => new THREE.BoxGeometry(x, y, z);
const cyl = (rt: number, rb: number, h: number, seg: number) =>
  new THREE.CylinderGeometry(rt, rb, h, seg);

// ------------------------------------------------------------ 공유 재질 · 텍스처
type Lazy<T> = () => T;
function lazy<T>(make: () => T): Lazy<T> {
  let v: T | undefined;
  return () => (v ??= make());
}

function canvasTexture(
  w: number,
  h: number,
  draw: (g: CanvasRenderingContext2D) => void,
  srgb = true,
): THREE.CanvasTexture {
  const c = document.createElement('canvas');
  c.width = w;
  c.height = h;
  draw(c.getContext('2d')!);
  const t = new THREE.CanvasTexture(c);
  t.wrapS = THREE.RepeatWrapping;
  t.wrapT = THREE.RepeatWrapping;
  t.anisotropy = 8;
  if (srgb) t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

/** 결정적 의사 난수(텍스처가 매번 같게) */
function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function speckle(
  g: CanvasRenderingContext2D,
  w: number,
  h: number,
  n: number,
  alpha: number,
  seed: number,
) {
  const r = rng(seed);
  for (let i = 0; i < n; i++) {
    const v = Math.floor(r() * 255);
    g.fillStyle = `rgba(${v},${v},${v},${alpha * r()})`;
    g.fillRect(r() * w, r() * h, 1 + r() * 2, 1 + r() * 2);
  }
}

/** 헤어라인(브러시드) 알루미늄 — 길이 방향 = 텍스처 U */
const brushedTex = lazy(() =>
  canvasTexture(256, 64, (g) => {
    g.fillStyle = '#c6ccd2';
    g.fillRect(0, 0, 256, 64);
    const r = rng(7);
    for (let i = 0; i < 260; i++) {
      const y = r() * 64;
      const v = 175 + Math.floor(r() * 70);
      g.strokeStyle = `rgba(${v},${v + 4},${v + 8},${0.15 + r() * 0.25})`;
      g.lineWidth = 0.6;
      g.beginPath();
      g.moveTo(0, y);
      g.lineTo(256, y + (r() - 0.5) * 2);
      g.stroke();
    }
  }),
);

export const aluMat = lazy(
  () =>
    new THREE.MeshStandardMaterial({
      color: '#d7dce1',
      map: brushedTex(),
      metalness: 0.75,
      roughness: 0.33,
    }),
);
const profileMat = lazy(
  () =>
    new THREE.MeshStandardMaterial({
      color: '#eef1f3',
      map: brushedTex(),
      metalness: 0.75,
      roughness: 0.33,
      vertexColors: true,
    }),
);
export const slotMat = lazy(
  () => new THREE.MeshStandardMaterial({ color: '#2f3439', metalness: 0.4, roughness: 0.7 }),
);
const capMat = lazy(() => new THREE.MeshStandardMaterial({ color: '#1e2226', roughness: 0.75 }));

/** 컨베이어 벨트(PVC 직물) — 진행 방향 = U */
export function makeBeltTexture(repeatX: number): THREE.CanvasTexture {
  const t = canvasTexture(128, 128, (g) => {
    g.fillStyle = '#2a2f35';
    g.fillRect(0, 0, 128, 128);
    // 직물 결(가로 · 세로 미세 줄)
    for (let i = 0; i < 128; i += 2) {
      g.fillStyle = i % 4 === 0 ? 'rgba(255,255,255,0.035)' : 'rgba(0,0,0,0.08)';
      g.fillRect(0, i, 128, 1);
      g.fillRect(i, 0, 1, 128);
    }
    speckle(g, 128, 128, 900, 0.18, 11);
    // 이음매(벨트 접합부) 한 줄 — 움직임이 보이도록
    g.fillStyle = 'rgba(0,0,0,0.35)';
    g.fillRect(60, 0, 3, 128);
    g.fillStyle = 'rgba(255,255,255,0.07)';
    g.fillRect(63, 0, 1, 128);
  });
  t.repeat.set(repeatX, 1);
  return t;
}

/** 골판지(크라프트) — 세로 골 무늬 + 얼룩 + 테이프 */
const cardboardTex = lazy(() =>
  canvasTexture(128, 64, (g) => {
    const grad = g.createLinearGradient(0, 0, 0, 64);
    grad.addColorStop(0, '#c99a5f');
    grad.addColorStop(1, '#b98a52');
    g.fillStyle = grad;
    g.fillRect(0, 0, 128, 64);
    for (let x = 0; x < 128; x += 4) {
      g.fillStyle = 'rgba(90,55,20,0.08)';
      g.fillRect(x, 0, 2, 64);
    }
    speckle(g, 128, 64, 500, 0.12, 23);
    g.fillStyle = 'rgba(225,200,150,0.55)'; // 위 테두리 절단면
    g.fillRect(0, 0, 128, 2);
    g.fillStyle = 'rgba(60,40,20,0.5)'; // 인쇄 표시(로트 라벨 자리)
    g.fillRect(84, 26, 30, 14);
    g.fillStyle = 'rgba(245,240,230,0.95)';
    g.fillRect(85, 27, 28, 12);
    g.fillStyle = '#333';
    for (let i = 0; i < 9; i++) g.fillRect(88 + i * 2.6, 30, i % 3 === 0 ? 1.4 : 0.8, 7);
  }),
);
export const cardboardMat = lazy(
  () => new THREE.MeshStandardMaterial({ map: cardboardTex(), roughness: 0.92, metalness: 0 }),
);

/** 플라스틱 적재함 벽: 환기 슬롯(알파) + 손잡이 구멍 */
const crateAlpha = lazy(() =>
  canvasTexture(
    128,
    128,
    (g) => {
      g.fillStyle = '#fff';
      g.fillRect(0, 0, 128, 128);
      g.fillStyle = '#000';
      // 손잡이 구멍(위쪽 가운데)
      g.beginPath();
      g.roundRect(44, 10, 40, 12, 6);
      g.fill();
      // 세로 슬롯 격자
      for (let row = 0; row < 4; row++)
        for (let col = 0; col < 7; col++) {
          g.beginPath();
          g.roundRect(12 + col * 15.5, 34 + row * 22, 8, 16, 3);
          g.fill();
        }
    },
    false,
  ),
);
export const crateMat = lazy(
  () =>
    new THREE.MeshStandardMaterial({
      color: '#2f6dc4',
      alphaMap: crateAlpha(),
      alphaTest: 0.5,
      side: THREE.DoubleSide,
      roughness: 0.45,
      metalness: 0,
    }),
);
const crateRimMat = lazy(
  () => new THREE.MeshStandardMaterial({ color: '#285fae', roughness: 0.4 }),
);

/** 공장 바닥(에폭시) */
export const floorTex = lazy(() => {
  const t = canvasTexture(256, 256, (g) => {
    g.fillStyle = '#b9c2bf';
    g.fillRect(0, 0, 256, 256);
    speckle(g, 256, 256, 3000, 0.1, 5);
    g.strokeStyle = 'rgba(90,100,98,0.35)'; // 타일 줄눈
    g.lineWidth = 1.5;
    g.strokeRect(0, 0, 256, 256);
  });
  t.repeat.set(7, 5);
  return t;
});

// ------------------------------------------------------------ 알루미늄 프로파일
/**
 * 알루미늄 프로파일(T 슬롯). size 중 가장 긴 축이 길이 방향이며, 나머지 4면에 슬롯 홈을 그립니다.
 * 끝면은 검은 캡.
 */
export function Profile({ size, position }: { size: Vec3; position: Vec3 }) {
  const geo = cached(`profile:${size.map((v) => v.toFixed(4)).join(',')}`, () => {
    const long = size.indexOf(Math.max(...size)) as 0 | 1 | 2;
    const others = ([0, 1, 2] as const).filter((a) => a !== long);
    const parts: Part[] = [{ geo: box(...size), color: '#ffffff' }];
    for (const face of others) {
      const across = others.find((a) => a !== face)!;
      for (const sign of [-1, 1]) {
        const pos: Vec3 = [0, 0, 0];
        pos[face] = sign * (size[face] / 2 + 0.0004);
        const dim: Vec3 = [0, 0, 0];
        dim[long] = size[long] * 0.995;
        dim[face] = 0.001;
        dim[across] = Math.min(0.008, size[across] * 0.22);
        parts.push({ geo: box(...dim), pos, color: '#3b4146' });
      }
    }
    const capDim: Vec3 = [...size];
    capDim[long] = 0.002;
    for (const k of [1, -1]) {
      const pos: Vec3 = [0, 0, 0];
      pos[long] = (k * size[long]) / 2;
      parts.push({ geo: box(...capDim), pos, color: '#202428' });
    }
    return mergeParts(parts);
  });
  return (
    <mesh position={position} geometry={geo} material={profileMat()} castShadow receiveShadow />
  );
}

/** 두 점 사이 프로파일(축 정렬된 경우만) */
export function ProfileBetween({ a, b, t = 0.03 }: { a: Vec3; b: Vec3; t?: number }) {
  const size: Vec3 = [
    Math.max(Math.abs(b[0] - a[0]), t),
    Math.max(Math.abs(b[1] - a[1]), t),
    Math.max(Math.abs(b[2] - a[2]), t),
  ];
  return (
    <Profile size={size} position={[(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2]} />
  );
}

/** 조절식 레벨링 풋 */
export function Foot({ position }: { position: Vec3 }) {
  return (
    <group position={position}>
      <mesh rotation={[Math.PI / 2, 0, 0]} position={[0, 0, 0.004]} material={capMat()}>
        <cylinderGeometry args={[0.018, 0.02, 0.008, 16]} />
      </mesh>
      <mesh rotation={[Math.PI / 2, 0, 0]} position={[0, 0, 0.014]}>
        <cylinderGeometry args={[0.004, 0.004, 0.014, 8]} />
        <meshStandardMaterial color="#cfd4d8" metalness={0.9} roughness={0.25} />
      </mesh>
    </group>
  );
}

// ------------------------------------------------------------ 포장박스 · 적재함
/** 윗면이 열린 골판지 박스(바닥 + 벽 4면을 한 형상으로 병합) */
export function CardboardShell({ size }: { size: Vec3 }) {
  const [sx, sy, sz] = size;
  const geo = cached(`card:${size.join(',')}`, () => {
    const w = 0.003;
    return mergeParts([
      { geo: box(sx, sy, w), pos: [0, 0, -sz / 2 + w / 2] },
      { geo: box(sx, w, sz), pos: [0, sy / 2 - w / 2, 0] },
      { geo: box(sx, w, sz), pos: [0, -sy / 2 + w / 2, 0] },
      { geo: box(w, sy - 2 * w, sz), pos: [sx / 2 - w / 2, 0, 0] },
      { geo: box(w, sy - 2 * w, sz), pos: [-sx / 2 + w / 2, 0, 0] },
    ]);
  });
  return (
    <mesh
      geometry={geo}
      material={cardboardMat()}
      castShadow
      receiveShadow
      userData={{ cad: 'PRODUCT', cadName: '포장박스' }}
    />
  );
}

/** 플라스틱 적재함: 슬롯 벽 4면 + 바닥 + 위 테두리 */
export function PlasticCrate({ size }: { size: Vec3 }) {
  const [sx, sy, sz] = size;
  const key = size.join(',');
  const w = 0.005;
  const rim = 0.012;
  const walls = cached(`crate-w:${key}`, () =>
    mergeParts([
      { geo: box(sx, w, sz), pos: [0, (sy - w) / 2, 0] },
      { geo: box(sx, w, sz), pos: [0, -(sy - w) / 2, 0] },
      { geo: box(sy - 2 * w, w, sz), pos: [(sx - w) / 2, 0, 0], rot: [0, 0, Math.PI / 2] },
      { geo: box(sy - 2 * w, w, sz), pos: [-(sx - w) / 2, 0, 0], rot: [0, 0, Math.PI / 2] },
    ]),
  );
  const frame = cached(`crate-f:${key}`, () =>
    mergeParts([
      { geo: box(sx, sy, w), pos: [0, 0, -sz / 2 + w / 2] },
      ...[1, -1].map((k): Part => ({
        geo: box(sx + 0.004, rim / 2, rim),
        pos: [0, (k * (sy + 0.004 - rim / 2)) / 2, sz / 2 - rim / 2],
      })),
      ...[1, -1].map((k): Part => ({
        geo: box(rim / 2, sy, rim),
        pos: [(k * (sx + 0.004 - rim / 2)) / 2, 0, sz / 2 - rim / 2],
      })),
    ]),
  );
  return (
    <group>
      <mesh geometry={frame} material={crateRimMat()} castShadow receiveShadow />
      <mesh geometry={walls} material={crateMat()} castShadow />
    </group>
  );
}

// ------------------------------------------------------------ 구동부
/** 기어드 모터(축 = +Y 방향으로 출력): 냉각핀 모터 + 기어박스 + 단자함 */
export function GearMotor({
  position,
  rotationZ = 0,
  color = '#3a6fa8',
  scale = 1,
}: {
  position: Vec3;
  rotationZ?: number;
  color?: string;
  scale?: number;
}) {
  const body = cached('gearmotor', () => {
    const fins = 10;
    const parts: Part[] = [
      { geo: box(0.06, 0.05, 0.06), pos: [0, 0.015, 0] }, // 기어박스(출력축 쪽)
      { geo: cyl(0.024, 0.024, 0.1, 20), pos: [-0.075, 0.015, 0], rot: [0, 0, Math.PI / 2] },
      { geo: box(0.03, 0.028, 0.016), pos: [-0.07, 0.015, 0.034] }, // 단자함
    ];
    for (let i = 0; i < fins; i++) {
      const a = (i / fins) * Math.PI * 2;
      parts.push({
        geo: box(0.09, 0.006, 0.002),
        pos: [-0.075, 0.015 + Math.sin(a) * 0.026, Math.cos(a) * 0.026],
        rot: [Math.PI / 2 - a, 0, 0],
      });
    }
    return mergeParts(parts);
  });
  const mat = useMemo(
    () => new THREE.MeshStandardMaterial({ color, metalness: 0.35, roughness: 0.45 }),
    [color],
  );
  useEffect(() => () => mat.dispose(), [mat]);
  return (
    <group position={position} rotation={[0, 0, rotationZ]} scale={scale}>
      <mesh geometry={body} material={mat} castShadow />
      {/* 팬 커버 */}
      <mesh position={[-0.131, 0.015, 0]} rotation={[0, 0, Math.PI / 2]}>
        <cylinderGeometry args={[0.027, 0.027, 0.014, 20]} />
        <meshStandardMaterial color="#25292e" roughness={0.6} />
      </mesh>
      {/* 출력축 */}
      <mesh position={[0, 0.05, 0]}>
        <cylinderGeometry args={[0.006, 0.006, 0.03, 12]} />
        <meshStandardMaterial color="#d5d9dd" metalness={0.9} roughness={0.2} />
      </mesh>
    </group>
  );
}

// ------------------------------------------------------------ 카메라 · 공압
/** 산업용 카메라(박스형 바디 + 렌즈 + 링 조명). 원점 = 렌즈 끝, 광축 = −Z(아래) */
export function IndustrialCamera({ highlight, light }: { highlight?: boolean; light?: boolean }) {
  return (
    <group>
      <mesh position={[0, 0, 0.07]} castShadow>
        <boxGeometry args={[0.03, 0.03, 0.045]} />
        <meshStandardMaterial
          color={highlight ? '#1f6feb' : '#22272d'}
          metalness={0.5}
          roughness={0.35}
        />
      </mesh>
      {/* 방열 홈 */}
      {[0.06, 0.07, 0.08].map((z) => (
        <mesh key={z} position={[0, 0, z]}>
          <boxGeometry args={[0.031, 0.031, 0.002]} />
          <meshStandardMaterial color="#111417" roughness={0.6} />
        </mesh>
      ))}
      {/* 커넥터(GigE · I/O) */}
      <mesh position={[0, 0.006, 0.096]} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry args={[0.005, 0.005, 0.008, 10]} />
        <meshStandardMaterial color="#c9cdd1" metalness={0.8} roughness={0.3} />
      </mesh>
      {/* 렌즈 */}
      <mesh position={[0, 0, 0.03]} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry args={[0.013, 0.012, 0.04, 20]} />
        <meshStandardMaterial color="#15181b" metalness={0.6} roughness={0.3} />
      </mesh>
      <mesh position={[0, 0, 0.035]} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry args={[0.0135, 0.0135, 0.004, 20]} />
        <meshStandardMaterial color="#b8bdc2" metalness={0.9} roughness={0.25} />
      </mesh>
      <mesh position={[0, 0, 0.0095]} rotation={[Math.PI, 0, 0]}>
        <circleGeometry args={[0.009, 20]} />
        <meshStandardMaterial color="#0a1a2c" metalness={0.2} roughness={0.05} />
      </mesh>
      {/* 링 조명 */}
      {light !== undefined && (
        <group position={[0, 0, 0.004]}>
          <mesh rotation={[Math.PI / 2, 0, 0]}>
            <cylinderGeometry args={[0.032, 0.032, 0.008, 28, 1, true]} />
            <meshStandardMaterial
              color="#2a2f35"
              metalness={0.5}
              roughness={0.4}
              side={THREE.DoubleSide}
            />
          </mesh>
          <mesh position={[0, 0, -0.004]}>
            <ringGeometry args={[0.016, 0.031, 28]} />
            <meshStandardMaterial
              color="#e9f2ff"
              emissive="#dceaff"
              emissiveIntensity={light ? 1.6 : 0.05}
              side={THREE.DoubleSide}
            />
          </mesh>
        </group>
      )}
    </group>
  );
}

/** 공압 FRL(필터 · 레귤레이터 + 압력계) 유닛. 원점 = 바닥 */
export function FrlUnit({ highlight }: { highlight?: boolean }) {
  return (
    <group>
      <mesh position={[0, 0, 0.004]} material={aluMat()}>
        <boxGeometry args={[0.12, 0.06, 0.008]} />
      </mesh>
      {/* 브래킷 */}
      <mesh position={[0, 0.02, 0.09]} material={aluMat()}>
        <boxGeometry args={[0.12, 0.004, 0.17]} />
      </mesh>
      {[-0.03, 0.03].map((x, i) => (
        <group key={x} position={[x, 0, 0]}>
          {/* 본체 */}
          <mesh position={[0, 0, 0.15]} castShadow>
            <boxGeometry args={[0.04, 0.04, 0.04]} />
            <meshStandardMaterial
              color={highlight ? '#1f6feb' : '#d9dde1'}
              metalness={0.4}
              roughness={0.35}
            />
          </mesh>
          {/* 투명 보울 */}
          <mesh position={[0, 0, 0.095]} rotation={[Math.PI / 2, 0, 0]}>
            <cylinderGeometry args={[0.016, 0.012, 0.07, 18]} />
            <meshStandardMaterial
              color="#cfe6f5"
              transparent
              opacity={0.45}
              roughness={0.05}
              depthWrite={false}
            />
          </mesh>
          <mesh position={[0, 0, 0.056]} rotation={[Math.PI / 2, 0, 0]}>
            <cylinderGeometry args={[0.008, 0.008, 0.012, 12]} />
            <meshStandardMaterial color="#34393f" />
          </mesh>
          {i === 1 && (
            <>
              {/* 조절 노브 */}
              <mesh position={[0, 0, 0.18]} rotation={[Math.PI / 2, 0, 0]}>
                <cylinderGeometry args={[0.012, 0.012, 0.022, 16]} />
                <meshStandardMaterial color="#20252a" roughness={0.6} />
              </mesh>
              {/* 압력계 */}
              <group position={[0, -0.03, 0.15]}>
                <mesh>
                  <cylinderGeometry args={[0.017, 0.017, 0.012, 22]} />
                  <meshStandardMaterial color="#c4c9ce" metalness={0.8} roughness={0.25} />
                </mesh>
                <mesh position={[0, -0.0065, 0]} rotation={[Math.PI / 2, 0, 0]}>
                  <circleGeometry args={[0.014, 22]} />
                  <meshStandardMaterial color="#f7f7f5" roughness={0.4} side={THREE.DoubleSide} />
                </mesh>
                <mesh position={[0.004, -0.0072, 0.003]} rotation={[0, 0.9, 0]}>
                  <boxGeometry args={[0.011, 0.0008, 0.0012]} />
                  <meshBasicMaterial color="#c21f1f" />
                </mesh>
              </group>
            </>
          )}
        </group>
      ))}
      {/* 배관(원터치 피팅 + 우레탄 튜브) */}
      <mesh position={[0.075, 0, 0.15]} rotation={[0, 0, Math.PI / 2]}>
        <cylinderGeometry args={[0.004, 0.004, 0.05, 10]} />
        <meshStandardMaterial color="#2a83d6" roughness={0.5} />
      </mesh>
    </group>
  );
}

// ------------------------------------------------------------ 롤러 컨베이어
const rollerMat = lazy(
  () => new THREE.MeshStandardMaterial({ color: '#c3c8cd', metalness: 0.85, roughness: 0.25 }),
);

/** X 방향 롤러 컨베이어(옆판 프로파일 + 롤러 + 다리). 원점 = 바닥 가운데, 윗면 높이 = top */
export function RollerConveyor({
  from,
  to,
  y,
  width,
  top,
  pitch = 0.045,
}: {
  from: number;
  to: number;
  y: number;
  width: number;
  top: number;
  pitch?: number;
}) {
  const x0 = Math.min(from, to);
  const x1 = Math.max(from, to);
  const len = x1 - x0;
  const n = Math.max(2, Math.floor(len / pitch));
  const r = Math.min(0.01, top / 2);
  const side = 0.02;
  const zAxis = top - r;
  const railH = 0.03;
  const railZ = Math.max(zAxis, railH / 2);
  const rollers = useMemo(
    () =>
      mergeParts(
        Array.from({ length: n }, (_, i) => ({
          geo: cyl(r, r, width, 14),
          pos: [x0 + ((i + 0.5) * len) / n, y, zAxis] as Vec3,
        })),
      ),
    [n, r, width, x0, len, y, zAxis],
  );
  useEffect(() => () => rollers.dispose(), [rollers]);
  return (
    <group>
      {[-1, 1].map((k) => (
        <Profile
          key={k}
          size={[len, side, railH]}
          position={[(x0 + x1) / 2, y + k * (width / 2 + side / 2), railZ]}
        />
      ))}
      <mesh geometry={rollers} material={rollerMat()} castShadow receiveShadow />
      {railZ - railH / 2 > 0.02 &&
        [x0 + 0.03, x1 - 0.03].flatMap((x) =>
          [-1, 1].map((k) => (
            <Profile
              key={`${x}${k}`}
              size={[0.02, 0.02, railZ - railH / 2]}
              position={[x, y + k * (width / 2 + side / 2), (railZ - railH / 2) / 2]}
            />
          )),
        )}
    </group>
  );
}
