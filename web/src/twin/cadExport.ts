// CAD 내보내기(scripts/export_cad.py 입력): 3D 장면에 실제로 그려진 형상을 그대로 꺼냅니다.
// - 기본 형상(Box · Cylinder · Sphere · Plane · Circle · Ring)은 종류 · 치수 · 배치 행렬(설비 로컬, +Z 위, m)
// - 병합된 정적 부품은 병합 전 기본 형상(userData.cadParts)으로 풀어서
// - 그 밖의 형상(UR3 메시 등)은 삼각형 메시(정점 · 인덱스)로
// 장비 그룹은 가장 가까운 조상의 userData.cad, 이름은 조상 userData.cadName · 객체 이름에서 가져옵니다.
import * as THREE from 'three';
import type { CadSource } from './parts';

export interface CadItem {
  group: string;
  name: string;
  type: string; // BoxGeometry · CylinderGeometry · … · Mesh
  params?: Record<string, unknown>;
  matrix: number[]; // 열 우선 4×4(설비 로컬)
  color: string;
  opacity: number;
  positions?: number[]; // Mesh: 설비 로컬 좌표(이미 행렬 적용)
  index?: number[];
}

const PRIMS = new Set([
  'BoxGeometry',
  'CylinderGeometry',
  'SphereGeometry',
  'PlaneGeometry',
  'CircleGeometry',
  'RingGeometry',
]);

function tag(o: THREE.Object3D): { group: string; name: string; skip: boolean } {
  let group = 'OTHER';
  let name = '';
  let skip = false;
  for (let p: THREE.Object3D | null = o; p; p = p.parent) {
    if (p.userData.cadSkip) skip = true;
    if (!name && (p.userData.cadName || p.name)) name = String(p.userData.cadName || p.name);
    if (p.userData.cad) {
      group = String(p.userData.cad);
      break;
    }
  }
  return { group, name, skip };
}

function colorOf(m: THREE.Material | THREE.Material[]): { color: string; opacity: number } {
  const mat = (Array.isArray(m) ? m[0] : m) as THREE.MeshStandardMaterial | undefined;
  const c = mat?.color ? `#${mat.color.getHexString()}` : '#b0b6bc';
  return { color: c, opacity: mat?.transparent ? (mat.opacity ?? 1) : 1 };
}

/** 설비(cellNo) 하나의 형상 목록. 장면에 userData.cadCell 이 붙은 그룹을 기준 좌표로 씁니다. */
export function exportCell(scene: THREE.Scene, cellNo: number): CadItem[] {
  let root: THREE.Object3D | null = null;
  scene.traverse((o) => {
    if (o.userData.cadCell === cellNo) root = o;
  });
  if (!root) throw new Error(`설비 #${cellNo} 를 장면에서 찾을 수 없습니다.`);
  const cell = root as THREE.Object3D;
  scene.updateMatrixWorld(true);
  const inv = new THREE.Matrix4().copy(cell.matrixWorld).invert();
  const out: CadItem[] = [];
  const rel = new THREE.Matrix4();
  const tmp = new THREE.Matrix4();
  const v = new THREE.Vector3();
  cell.traverseVisible((o) => {
    const mesh = o as THREE.Mesh;
    if (!mesh.isMesh) return;
    const t = tag(mesh);
    if (t.skip) return;
    const { color, opacity } = colorOf(mesh.material);
    if (opacity < 0.05) return; // 클릭 영역 등 보이지 않는 형상
    const geo = mesh.geometry;
    const inst = (mesh as THREE.InstancedMesh).isInstancedMesh
      ? (mesh as THREE.InstancedMesh)
      : null;
    const count = inst ? inst.count : 1;
    for (let k = 0; k < count; k++) {
      rel.multiplyMatrices(inv, mesh.matrixWorld);
      if (inst) {
        inst.getMatrixAt(k, tmp);
        rel.multiply(tmp);
      }
      const base = { group: t.group, name: t.name || geo.type, color, opacity };
      const sources = geo.userData.cadParts as CadSource[] | undefined;
      if (sources) {
        for (const s of sources) {
          tmp.fromArray(s.matrix);
          out.push({
            ...base,
            type: s.type,
            params: s.params,
            matrix: new THREE.Matrix4().multiplyMatrices(rel, tmp).toArray(),
            color: s.color ?? color,
          });
        }
      } else if (PRIMS.has(geo.type)) {
        const params = (geo as unknown as { parameters: Record<string, unknown> }).parameters;
        out.push({ ...base, type: geo.type, params: { ...params }, matrix: rel.toArray() });
      } else {
        const pos = geo.getAttribute('position');
        const positions: number[] = new Array(pos.count * 3);
        for (let i = 0; i < pos.count; i++) {
          v.fromBufferAttribute(pos, i).applyMatrix4(rel);
          positions[i * 3] = v.x;
          positions[i * 3 + 1] = v.y;
          positions[i * 3 + 2] = v.z;
        }
        const idx = geo.getIndex();
        out.push({
          ...base,
          type: 'Mesh',
          matrix: new THREE.Matrix4().toArray(),
          positions,
          index: idx ? Array.from(idx.array as ArrayLike<number>) : undefined,
        });
      }
    }
  });
  return out;
}
