"""3D 트윈에서 추출한 형상(twin_geometry.json) → CadQuery/OCC 솔리드.

입력은 web/scripts/export-twin-geometry.mjs 가 3D 장면에서 그대로 꺼낸 부품 목록입니다(설비 로컬 좌표, m).
- 기본 형상(three.js Box · Cylinder · Sphere · Plane · Circle · Ring)은 같은 치수 · 배치의 정확한 솔리드로
- UR3 메시(URDF · DAE)는 삼각형 면으로 된 다면체 솔리드로(필요하면 정점 군집으로 단순화)
three.js 원통 축은 로컬 Y, 행렬은 열 우선. 단위 변환(m → mm)은 여기서 합니다.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cadquery as cq
import numpy as np
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeShapeOnMesh, BRepBuilderAPI_MakeSolid
from OCP.gp import gp_Pnt, gp_Trsf
from OCP.Poly import Poly_Triangle, Poly_Triangulation
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound

MM = 1000.0
THIN = 0.0005  # 평면 · 원판(벨트 표면 · 화면 · 렌즈)을 얇은 판으로(m)

GROUPS: dict[str, str] = {
    "FRAME": "작업대 · 캐비닛",
    "CABINET": "캐비닛 내부(PC · PLC 제어반)",
    "CONVEYOR": "공급 컨베이어",
    "BOXLINE": "박스 컨베이어 · 매거진",
    "DELTA": "델타 로봇 · 프레임",
    "UR": "UR3 · 그리퍼 · 티치 팬던트",
    "CRATE": "적재함 · 출고 롤러 컨베이어",
    "CAMERA": "카메라 A · B · 거치대",
    "PANEL": "조작반 · 경광등 · HMI · 공압",
    "PRODUCT": "포장박스 · 공작물",
}


@dataclass
class TwinPart:
    group: str
    name: str
    type: str
    params: dict[str, Any]
    m: np.ndarray  # 4×4(m)
    color: str
    opacity: float
    tris: np.ndarray | None = None  # (n, 3, 3) m — Mesh 만
    shape: cq.Shape | None = field(default=None, repr=False)

    @property
    def is_mesh(self) -> bool:
        return self.type == "Mesh"

    @property
    def transparent(self) -> bool:
        """유리처럼 거의 투명한 부품(캐비닛 유리). 반투명 램프 렌즈 · FRL 보울은 보통 부품으로."""
        return self.opacity < 0.3

    @property
    def cosmetic(self) -> bool:
        """두께 없는 표면(벨트 무늬 · 화면 · 렌즈 · 링): 도면 은선 처리에서는 뺍니다."""
        return self.type in ("PlaneGeometry", "CircleGeometry", "RingGeometry")


def load(path: Path) -> tuple[dict[str, Any], list[TwinPart]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    parts: list[TwinPart] = []
    for it in data["items"]:
        m = np.array(it["matrix"], dtype=float).reshape(4, 4).T  # 열 우선 → 행렬
        tris = None
        if it["type"] == "Mesh":
            pos = np.array(it["positions"], dtype=float).reshape(-1, 3)
            idx = np.array(it["index"], dtype=int).reshape(-1, 3) if it.get("index") else \
                np.arange(len(pos)).reshape(-1, 3)
            if len(pos) < 12:  # 시야 표시 등 보조 형상
                continue
            tris = pos[idx]
        if it["type"] == "PlaneGeometry" and it["group"] == "FRAME":
            continue  # 바닥 안전선(바닥 표시, 설비 아님)
        parts.append(TwinPart(it["group"], it["name"], it["type"], it.get("params") or {}, m,
                              it["color"], float(it.get("opacity", 1.0)), tris))
    return data, parts


# --- 기본 형상 → 솔리드 ------------------------------------------------------------
def _decompose(m: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """행렬 → (스케일 3, 회전 · 이동 4×4). 전단(shear)은 없다고 봅니다."""
    s = np.linalg.norm(m[:3, :3], axis=0)
    r = m.copy()
    r[:3, :3] = m[:3, :3] / np.where(s > 1e-12, s, 1.0)
    return s, r


def _trsf(m: np.ndarray) -> gp_Trsf:
    t = gp_Trsf()
    t.SetValues(*[float(m[i, j]) * (MM if j == 3 else 1.0) for i in range(3) for j in range(4)])
    return t


def _cyl_y(r_bottom: float, r_top: float, h: float, open_ended: bool) -> cq.Shape:
    """three.js 원통: 축 = 로컬 Y, 위(+Y) 반지름 r_top. mm 단위."""
    def solid(r0: float, r1: float, hh: float, z0: float) -> cq.Shape:
        if abs(r0 - r1) < 1e-6:
            return cq.Solid.makeCylinder(r0, hh, cq.Vector(0, 0, z0))
        return cq.Solid.makeCone(r0, r1, hh, cq.Vector(0, 0, z0))

    if open_ended:  # 뚜껑 없는 관(링 조명 등): 얇은 벽
        t = 0.8
        s: cq.Shape = solid(r_bottom, r_top, h, -h / 2).cut(
            solid(max(r_bottom - t, 0.1), max(r_top - t, 0.1), h + 0.2, -h / 2 - 0.1))
    else:
        s = solid(r_bottom, r_top, h, -h / 2)
    return s.rotate(cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), -90)  # +Z → +Y


def primitive(p: TwinPart) -> cq.Shape:
    s, r = _decompose(p.m)
    q = p.params
    if p.type == "BoxGeometry":
        w, h, d = (q["width"] * s[0] * MM, q["height"] * s[1] * MM, q["depth"] * s[2] * MM)
        shape: cq.Shape = cq.Solid.makeBox(w, h, d, cq.Vector(-w / 2, -h / 2, -d / 2))
    elif p.type == "CylinderGeometry":
        rad = (s[0] + s[2]) / 2 * MM
        shape = _cyl_y(q["radiusBottom"] * rad, q["radiusTop"] * rad, q["height"] * s[1] * MM,
                       bool(q.get("openEnded")))
    elif p.type == "SphereGeometry":
        shape = cq.Solid.makeSphere(q["radius"] * s[0] * MM, angleDegrees1=-90, angleDegrees2=90)
    elif p.type == "PlaneGeometry":
        w, h = q["width"] * s[0] * MM, q["height"] * s[1] * MM
        shape = cq.Solid.makeBox(w, h, THIN * MM, cq.Vector(-w / 2, -h / 2, -THIN * MM))
    elif p.type == "CircleGeometry":
        shape = cq.Solid.makeCylinder(q["radius"] * s[0] * MM, THIN * MM,
                                      cq.Vector(0, 0, -THIN * MM))
    elif p.type == "RingGeometry":
        ro, ri = q["outerRadius"] * s[0] * MM, q["innerRadius"] * s[0] * MM
        shape = cq.Solid.makeCylinder(ro, THIN * MM, cq.Vector(0, 0, -THIN * MM)).cut(
            cq.Solid.makeCylinder(ri, THIN * MM * 3, cq.Vector(0, 0, -THIN * MM * 2)))
    else:
        raise ValueError(p.type)
    return shape.moved(cq.Location(_trsf(r)))


# --- 메시 → 다면체 -----------------------------------------------------------------
def simplify(tris: np.ndarray, cell: float) -> np.ndarray:
    """정점 군집(cell m 격자)으로 삼각형 수를 줄입니다. cell ≤ 0 이면 그대로."""
    pts = tris.reshape(-1, 3)
    if cell <= 0:
        key = np.round(pts / 1e-7).astype(np.int64)
    else:
        key = np.floor(pts / cell).astype(np.int64)
    _, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    n = inv.max() + 1
    centers = np.zeros((n, 3))
    np.add.at(centers, inv, pts)
    centers /= np.bincount(inv, minlength=n)[:, None]
    f = inv.reshape(-1, 3)
    ok = (f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])
    f = f[ok]
    f = np.unique(np.sort(f, axis=1), axis=0, return_index=True)[1]
    faces = inv.reshape(-1, 3)[ok][np.sort(f)]
    return centers[faces]


def decimate(tris: np.ndarray, keep: float) -> np.ndarray:
    """2차 오차(quadric) 단순화: 모양을 유지하며 삼각형을 keep 비율로 줄입니다(1 이면 그대로)."""
    if keep >= 1.0 or len(tris) < 200:
        return tris
    import fast_simplification

    pts = tris.reshape(-1, 3)
    uniq, inv = np.unique(np.round(pts, 7), axis=0, return_inverse=True)
    faces = inv.reshape(-1, 3)
    out_p, out_f = fast_simplification.simplify(uniq.astype(np.float32), faces.astype(np.int32),
                                                target_reduction=1.0 - keep)
    return np.asarray(out_p, dtype=float)[np.asarray(out_f)]


def mesh_shape(tris: np.ndarray) -> cq.Shape:
    """삼각형(n,3,3, m) → 면을 공유하는 다면체(닫혀 있으면 솔리드). mm 단위."""
    pts = tris.reshape(-1, 3)
    uniq, inv = np.unique(np.round(pts * MM, 5), axis=0, return_inverse=True)
    f = inv.reshape(-1, 3)
    tri = Poly_Triangulation(len(uniq), len(f), False)
    for i, (x, y, z) in enumerate(uniq, 1):
        tri.SetNode(i, gp_Pnt(float(x), float(y), float(z)))
    for i, (a, b, c) in enumerate(f, 1):
        tri.SetTriangle(i, Poly_Triangle(int(a) + 1, int(b) + 1, int(c) + 1))
    shape = BRepBuilderAPI_MakeShapeOnMesh(tri).Shape()
    exp = TopExp_Explorer(shape, TopAbs_SHELL)
    shells = []
    while exp.More():
        shells.append(TopoDS.Shell_s(exp.Current()))
        exp.Next()
    if len(shells) == 1:
        mk = BRepBuilderAPI_MakeSolid(shells[0])
        if mk.IsDone():
            return cq.Shape.cast(mk.Solid())
    return cq.Shape.cast(shape)


def build_shapes(parts: list[TwinPart], mesh_keep: float = 1.0) -> None:
    for p in parts:
        if p.is_mesh:
            assert p.tris is not None
            p.tris = decimate(simplify(p.tris, 0.0), mesh_keep)
            p.shape = mesh_shape(p.tris)
        else:
            p.shape = primitive(p)


def compound_of(shapes: list[cq.Shape]) -> cq.Compound:
    comp = TopoDS_Compound()
    b = BRep_Builder()
    b.MakeCompound(comp)
    for s in shapes:
        b.Add(comp, s.wrapped)
    return cq.Compound(comp)


def color(hexstr: str) -> cq.Color:
    h = hexstr.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return cq.Color(r, g, b, 1.0)


def export_step(parts: list[TwinPart], path: Path, name: str = "MF_CELL_01") -> dict[str, Any]:
    root = cq.Assembly(name=name)
    subs: dict[str, cq.Assembly] = {}
    counts: dict[str, int] = {}
    for p in parts:
        assert p.shape is not None
        sub = subs.get(p.group)
        if sub is None:
            sub = subs[p.group] = cq.Assembly(name=f"{p.group}_{GROUPS.get(p.group, p.group)}")
        key = f"{p.group}/{p.name}"
        counts[key] = counts.get(key, 0) + 1
        sub.add(p.shape, name=f"{p.name} {counts[key]:03d}", color=color(p.color))
    for g in GROUPS:
        if g in subs:
            root.add(subs[g], name=subs[g].name)
    path.parent.mkdir(parents=True, exist_ok=True)
    root.export(str(path), exportType="STEP")
    bb = root.toCompound().BoundingBox()
    return {"parts": len(parts), "bbox_mm": [round(bb.xlen, 1), round(bb.ylen, 1),
                                             round(bb.zlen, 1)],
            "size_mb": round(path.stat().st_size / 1e6, 1)}


_ = math
