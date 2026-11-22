"""3D 트윈 형상 → DXF 2D 도면(단위 mm, 모형 공간 1:1, A1 1:10 출력 도곽).

1) 외형도: 정면도 · 평면도 · 우측면도(제3각법) + 등각도. 실제 솔리드에 OpenCASCADE 은선 처리(HLR)를 해
   보이는 선(VISIBLE) · 숨은 선(HIDDEN, 파선)을 나눕니다. UR3 다면체 메시는 가림에 함께 넣되,
   삼각형 경계선은 빼고 윤곽(실루엣) · 꺾인 모서리(크리스) · 열린 경계만 남깁니다.
   투명 부품(캐비닛 유리)은 가리지 않도록 따로(GLASS 레이어) 그립니다.
2) 배치도(평면): 장비 그룹마다 레이어 EQ_*(켜고 끄기), 원점 · 장비 좌표 · 위치 치수.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import cadquery as cq
import ezdxf
import numpy as np
from cad_twin import GROUPS, MM, TwinPart, compound_of
from ezdxf.enums import TextEntityAlignment
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape

SCALE = 10  # 출력 축척 1:10 → 문자 · 화살표 크기는 출력 mm × 10
FONT = "malgun.ttf"  # 맑은 고딕(한글)
CREASE_DEG = 35.0  # 메시에서 이보다 크게 꺾인 모서리는 선으로 남김


@dataclass
class View:
    key: str
    title: str
    normal: tuple[float, float, float]  # 보는 사람 쪽 방향
    xdir: tuple[float, float, float]
    hidden: bool = True

    def axes(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        n = np.array(self.normal, float)
        n /= np.linalg.norm(n)
        x = np.array(self.xdir, float)
        x /= np.linalg.norm(x)
        return x, np.cross(n, x), n


FRONT = View("front", "정면도 (FRONT)", (0, -1, 0), (1, 0, 0))
TOP = View("top", "평면도 (TOP)", (0, 0, 1), (1, 0, 0))
RIGHT = View("right", "우측면도 (RIGHT)", (1, 0, 0), (0, 1, 0))
ISO = View("iso", "등각도 (ISOMETRIC)", (1, -1, 1), (1, 1, 0), hidden=False)

Seg = tuple[float, float, float, float]


# --- 메시 모서리 분류 ---------------------------------------------------------------
class MeshEdges:
    """메시 모서리를 보기 방향마다 '남길 선'(윤곽 · 꺾임 · 경계)과 '버릴 선'으로 나눕니다."""

    def __init__(self, tris_mm: np.ndarray) -> None:
        pts = tris_mm.reshape(-1, 3)
        self.v, inv = np.unique(np.round(pts, 5), axis=0, return_inverse=True)
        f = inv.reshape(-1, 3)
        nrm = np.cross(self.v[f[:, 1]] - self.v[f[:, 0]], self.v[f[:, 2]] - self.v[f[:, 0]])
        ln = np.linalg.norm(nrm, axis=1, keepdims=True)
        self.normals = nrm / np.where(ln > 0, ln, 1)
        faces: dict[tuple[int, int], list[int]] = defaultdict(list)
        for i, (a, b, c) in enumerate(f):
            for u, w in ((a, b), (b, c), (c, a)):
                faces[(int(min(u, w)), int(max(u, w)))].append(i)
        self.edges = list(faces.items())
        cos_c = math.cos(math.radians(CREASE_DEG))
        self.static_keep = [
            len(fs) != 2 or float(self.normals[fs[0]] @ self.normals[fs[1]]) < cos_c
            for _, fs in self.edges
        ]

    def classify(self, n: np.ndarray, x: np.ndarray, y: np.ndarray) -> tuple[list[Seg], list[Seg]]:
        keep: list[Seg] = []
        drop: list[Seg] = []
        facing = self.normals @ n
        px, py = self.v @ x, self.v @ y
        for ((a, b), fs), static in zip(self.edges, self.static_keep, strict=True):
            sil = len(fs) == 2 and (facing[fs[0]] > 0) != (facing[fs[1]] > 0)
            seg = (float(px[a]), float(py[a]), float(px[b]), float(py[b]))
            (keep if (static or sil) else drop).append(seg)
        return keep, drop


class SegIndex:
    """2D 선분 격자 색인: HLR 결과 선분이 어떤 메시 모서리 위에 있는지 찾습니다."""

    def __init__(self, segs: list[Seg], cell: float = 20.0) -> None:
        self.segs = segs
        self.cell = cell
        self.grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for i, (x0, y0, x1, y1) in enumerate(segs):
            for gx in range(int(min(x0, x1) // cell), int(max(x0, x1) // cell) + 1):
                for gy in range(int(min(y0, y1) // cell), int(max(y0, y1) // cell) + 1):
                    self.grid[(gx, gy)].append(i)

    @staticmethod
    def _on(p: tuple[float, float], s: Seg, tol: float) -> bool:
        x0, y0, x1, y1 = s
        dx, dy = x1 - x0, y1 - y0
        L2 = dx * dx + dy * dy
        if L2 < 1e-12:
            return math.hypot(p[0] - x0, p[1] - y0) < tol
        t = ((p[0] - x0) * dx + (p[1] - y0) * dy) / L2
        if t < -1e-3 or t > 1 + 1e-3:
            return False
        return math.hypot(p[0] - (x0 + t * dx), p[1] - (y0 + t * dy)) < tol

    def contains(self, a: tuple[float, float], b: tuple[float, float], tol: float = 0.02) -> bool:
        m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        for i in self.grid.get((int(m[0] // self.cell), int(m[1] // self.cell)), []):
            s = self.segs[i]
            if self._on(a, s, tol) and self._on(b, s, tol) and self._on(m, s, tol):
                return True
        return False


# --- HLR ---------------------------------------------------------------------------
def _hlr(shape: cq.Shape, view: View) -> tuple[list[cq.Edge], list[cq.Edge]]:
    algo = HLRBRep_Algo()
    algo.Add(shape.wrapped)
    algo.Projector(HLRAlgo_Projector(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(*view.normal),
                                            gp_Dir(*view.xdir))))
    algo.Update()
    algo.Hide()
    h = HLRBRep_HLRToShape(algo)

    def edges(*comps: Any) -> list[cq.Edge]:
        out: list[cq.Edge] = []
        for c in comps:
            if c is not None and not c.IsNull():
                out.extend(cq.Shape.cast(c).Edges())
        return out

    vis = edges(h.VCompound(), h.Rg1LineVCompound(), h.OutLineVCompound())
    hid = edges(h.HCompound(), h.OutLineHCompound()) if view.hidden else []
    return vis, hid


def project(parts: list[TwinPart], view: View,
            mesh_edges: dict[int, MeshEdges]) -> tuple[list[cq.Edge], list[cq.Edge]]:
    """부품들의 보이는 선 · 숨은 선(메시는 윤곽 · 꺾임 · 경계만)."""
    shapes = [p.shape for p in parts if p.shape is not None]
    if not shapes:
        return [], []
    vis, hid = _hlr(compound_of(shapes), view)
    meshes = [p for p in parts if p.is_mesh]
    if not meshes:
        return vis, hid
    x, y, n = view.axes()
    keep: list[Seg] = []
    drop: list[Seg] = []
    for p in meshes:
        k, d = mesh_edges[id(p)].classify(n, x, y)
        keep += k
        drop += d
    keep_ix, drop_ix = SegIndex(keep), SegIndex(drop)

    def filt(edges: list[cq.Edge]) -> list[cq.Edge]:
        out = []
        for e in edges:
            if e.geomType() == "LINE":
                a, b = e.startPoint(), e.endPoint()
                pa, pb = (a.x, a.y), (b.x, b.y)
                if drop_ix.contains(pa, pb) and not keep_ix.contains(pa, pb):
                    continue
            out.append(e)
        return out

    return filt(vis), filt(hid)


def bbox2d(edges: list[cq.Edge]) -> tuple[float, float, float, float]:
    xs: list[float] = []
    ys: list[float] = []
    for e in edges:
        bb = e.BoundingBox()
        xs += [bb.xmin, bb.xmax]
        ys += [bb.ymin, bb.ymax]
    return min(xs), min(ys), max(xs), max(ys)


def draw_edges(msp: Any, edges: list[cq.Edge], layer: str, dx: float, dy: float) -> None:
    for e in edges:
        gt = e.geomType()
        if gt == "LINE":
            a, b = e.startPoint(), e.endPoint()
            if math.hypot(a.x - b.x, a.y - b.y) < 1e-4:
                continue
            msp.add_line((a.x + dx, a.y + dy), (b.x + dx, b.y + dy), dxfattribs={"layer": layer})
        elif gt == "CIRCLE":
            c = e.arcCenter()
            r = e.radius()
            if e.IsClosed():
                msp.add_circle((c.x + dx, c.y + dy), r, dxfattribs={"layer": layer})
                continue
            a, b, m = e.startPoint(), e.endPoint(), e.positionAt(0.5)
            s, t, mid = (math.degrees(math.atan2(p.y - c.y, p.x - c.x)) % 360 for p in (a, b, m))
            if not (mid - s) % 360 <= (t - s) % 360:
                s, t = t, s
            msp.add_arc((c.x + dx, c.y + dy), r, s, t, dxfattribs={"layer": layer})
        else:
            n = max(8, int(e.Length() / 6))
            pts = [e.positionAt(i / n) for i in range(n + 1)]
            msp.add_lwpolyline([(p.x + dx, p.y + dy) for p in pts], dxfattribs={"layer": layer})


# --- 문서 · 스타일 -------------------------------------------------------------------
def new_doc() -> Any:
    doc = ezdxf.new("R2013", setup=True)
    doc.units = ezdxf.units.MM
    doc.header["$INSUNITS"] = 4
    doc.header["$MEASUREMENT"] = 1
    doc.header["$LTSCALE"] = SCALE
    doc.styles.new("KOREAN", dxfattribs={"font": FONT})
    ds = doc.dimstyles.new("MF_1_10")
    ds.dxf.dimtxsty = "KOREAN"
    for k, v in {"dimtxt": 2.5 * SCALE, "dimasz": 2.5 * SCALE, "dimexo": 1.0 * SCALE,
                 "dimexe": 1.5 * SCALE, "dimgap": 0.8 * SCALE, "dimdec": 0, "dimtad": 1,
                 "dimclrd": 3, "dimclre": 3, "dimclrt": 3, "dimlunit": 2}.items():
        ds.set_dxf_attrib(k, v)
    for name, (col, lt, lw) in {
        "VISIBLE": (7, "CONTINUOUS", 35), "HIDDEN": (8, "DASHED", 18),
        "GLASS": (4, "CONTINUOUS", 13), "DIM": (3, "CONTINUOUS", 18),
        "TEXT": (7, "CONTINUOUS", 18), "BORDER": (7, "CONTINUOUS", 70),
        "TITLE": (7, "CONTINUOUS", 35), "CENTER": (1, "CENTER", 18),
    }.items():
        doc.layers.add(name, color=col, linetype=lt, lineweight=lw)
    return doc


def text(msp: Any, s: str, x: float, y: float, h: float = 3.5, layer: str = "TEXT",
         align: TextEntityAlignment = TextEntityAlignment.LEFT) -> None:
    t = msp.add_text(s, height=h * SCALE, dxfattribs={"layer": layer, "style": "KOREAN"})
    t.set_placement((x, y), align=align)


def dim(msp: Any, p1: tuple[float, float], p2: tuple[float, float], base: tuple[float, float],
        angle: float = 0) -> None:
    msp.add_linear_dim(base=base, p1=p1, p2=p2, angle=angle, dimstyle="MF_1_10",
                       dxfattribs={"layer": "DIM"}).render()


def rect(msp: Any, x0: float, y0: float, x1: float, y1: float, layer: str) -> None:
    msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True,
                       dxfattribs={"layer": layer})


def title_block(msp: Any, x1: float, y0: float, title: str, sheet: str, note: str) -> None:
    w, h = 180 * SCALE, 48 * SCALE
    x0 = x1 - w
    rect(msp, x0, y0, x1, y0 + h, "TITLE")
    for f in (0.25, 0.5, 0.75):
        msp.add_line((x0, y0 + h * f), (x1, y0 + h * f), dxfattribs={"layer": "TITLE"})
    msp.add_line((x0 + 40 * SCALE, y0), (x0 + 40 * SCALE, y0 + h), dxfattribs={"layer": "TITLE"})
    cells = [("도면명", title), ("도면 번호", sheet), ("척도 · 단위", "1:10 (A1) · mm · 제3각법"),
             ("작성", f"스마트 미니팩토리 · {date.today():%Y-%m-%d} · {note}")]
    for i, (k, v) in enumerate(reversed(cells)):
        yy = y0 + h * (i * 0.25 + 0.09)
        text(msp, k, x0 + 3 * SCALE, yy, 3.0)
        text(msp, v, x0 + 43 * SCALE, yy, 3.5 if i == 3 else 3.0)


def _split(parts: list[TwinPart]) -> tuple[list[TwinPart], list[TwinPart]]:
    solid = [p for p in parts if not p.cosmetic and not p.transparent]
    glass = [p for p in parts if not p.cosmetic and p.transparent]
    return solid, glass


def _mesh_edges(solid: list[TwinPart]) -> dict[int, MeshEdges]:
    return {id(p): MeshEdges(p.tris * MM) for p in solid if p.is_mesh and p.tris is not None}


# --- 외형도 ------------------------------------------------------------------------
def drawing(parts: list[TwinPart], path: Path, cfg: dict[str, Any], ur_note: str) -> dict[str, Any]:
    doc = new_doc()
    msp = doc.modelspace()
    solid, glass = _split(parts)
    medges = _mesh_edges(solid)
    glass_shape = compound_of([p.shape for p in glass if p.shape is not None]) if glass else None
    gap = 520.0
    proj: dict[str, Any] = {}
    for v in (FRONT, TOP, RIGHT, ISO):
        vis, hid = project(solid, v, medges)
        gvis = _hlr(glass_shape, View(v.key, "", v.normal, v.xdir, hidden=False))[0] \
            if glass_shape is not None and v.key in ("front", "right") else []
        # ↑ 유리는 정면 · 측면(정면으로 보임)에서만. 평면 · 등각에서는 상판에 가려질 선까지 그려져 생략.
        proj[v.key] = (vis, hid, gvis, bbox2d(vis))
    fb, tb, rb, ib = (proj[k][3] for k in ("front", "top", "right", "iso"))
    off = {"front": (0.0, 0.0), "top": (0.0, fb[3] + gap - tb[1]),
           "right": (fb[2] + gap - rb[0], 0.0),
           "iso": (fb[2] + gap + (rb[2] - rb[0]) + gap - ib[0],
                   (fb[3] + gap + (tb[3] - tb[1]) / 2) - (ib[1] + ib[3]) / 2)}
    titles = {"front": FRONT.title, "top": TOP.title, "right": RIGHT.title, "iso": ISO.title}
    for key, (vis, hid, gvis, bb) in proj.items():
        dx, dy = off[key]
        draw_edges(msp, hid, "HIDDEN", dx, dy)
        draw_edges(msp, gvis, "GLASS", dx, dy)
        draw_edges(msp, vis, "VISIBLE", dx, dy)
        text(msp, titles[key], (bb[0] + bb[2]) / 2 + dx, bb[1] + dy - 300, 5.0,
             align=TextEntityAlignment.TOP_CENTER)

    w = cfg["workbench"]
    x0, x1 = (v * MM for v in w["x_range"])
    y0, y1 = (v * MM for v in w["y_range"])
    floor = -w["height"] * MM
    c = cfg["conveyor"]
    top_z = fb[3]
    dim(msp, (x0, floor), (x1, floor), (0, floor - 180))
    dim(msp, (x1, floor), (x1, 0), (x1 + 160, 0), angle=90)
    dim(msp, (x1, 0), (x1, top_z), (x1 + 160, 0), angle=90)
    dim(msp, (x0, floor), (x0, top_z), (x0 - 200, 0), angle=90)
    dim(msp, (c["x_start"] * MM, c["belt_z"] * MM), (c["x_end"] * MM, c["belt_z"] * MM),
        (0, top_z + 120))
    tdx, tdy = off["top"]
    dim(msp, (x0 + tdx, y0 + tdy), (x1 + tdx, y0 + tdy), (0, y0 + tdy - 150))
    dim(msp, (x0 + tdx, y0 + tdy), (x0 + tdx, y1 + tdy), (x0 + tdx - 150, 0), angle=90)
    for name, (px, py) in (("원점", (0.0, 0.0)), ("UR3", cfg["ur"]["base"][:2]),
                           ("델타", cfg["delta"]["base"][:2]), ("적재함", cfg["crate"]["pos"])):
        X, Y = px * MM + tdx, py * MM + tdy
        msp.add_line((X - 40, Y), (X + 40, Y), dxfattribs={"layer": "CENTER"})
        msp.add_line((X, Y - 40), (X, Y + 40), dxfattribs={"layer": "CENTER"})
        if name != "원점":
            text(msp, f"{name} ({px * MM:.0f}, {py * MM:.0f})", X + 30, Y + 30, 2.5)
    text(msp, "+ 원점(0,0,0) = 컨베이어 입구 중심 · 상판 윗면, +X 이송 · +Y 박스/UR 쪽",
         x0 + tdx, y1 + tdy + 80, 2.5)
    rdx, _ = off["right"]
    dim(msp, (y0 + rdx, floor), (y1 + rdx, floor), (0, floor - 180))
    dim(msp, (y1 + rdx, floor), (y1 + rdx, 0), (y1 + rdx + 160, 0), angle=90)

    xs = [off[k][0] + proj[k][3][i] for k in proj for i in (0, 2)]
    ys = [off[k][1] + proj[k][3][i] for k in proj for i in (1, 3)]
    margin, band = 25 * SCALE, 75 * SCALE
    cw, ch = max(xs) - min(xs) + 2 * margin, max(ys) - min(ys) + 2 * margin + 30 * SCALE
    W, H = max(841 * SCALE, cw), max(594 * SCALE, ch + band)
    bx0 = (min(xs) + max(xs)) / 2 - W / 2
    by0 = min(ys) - margin - 30 * SCALE - band - (H - ch - band) / 2
    rect(msp, bx0, by0, bx0 + W, by0 + H, "BORDER")
    rect(msp, bx0 + 10 * SCALE, by0 + 10 * SCALE, bx0 + W - 10 * SCALE, by0 + H - 10 * SCALE,
         "BORDER")
    msp.add_line((bx0 + 10 * SCALE, by0 + band), (bx0 + W - 10 * SCALE, by0 + band),
                 dxfattribs={"layer": "BORDER"})
    title_block(msp, bx0 + W - 10 * SCALE, by0 + 10 * SCALE, "미니팩토리 설비(셀) #1 외형도",
                "MF-CELL-01-GA", "3D 트윈 형상 · 대기 자세")
    notes = [
        "주기",
        "1. 3D 디지털트윈(/line)에 그려진 형상을 그대로 추출(대기 자세). 단위 mm, 좌표 = config/line.yaml.",
        f"2. UR3 = ros-industrial ur_description 메시(BSD) {ur_note}. 바닥 = Z -850.",
        "3. 숨은 선 = 파선(HIDDEN), 캐비닛 유리 = GLASS 레이어. 체결부 · 배선 · 공차 · 재질 없음.",
        "4. 12장 미확정 항목은 [가정값] 치수 — line.yaml 수정 후 다시 생성.",
    ]
    for i, s in enumerate(notes):
        text(msp, s, bx0 + 15 * SCALE, by0 + (58 - i * 9) * SCALE, 3.0 if i else 3.5)
    doc.saveas(path)
    return {"views": {k: [round(v, 1) for v in proj[k][3]] for k in proj}, "entities": len(msp)}


# --- 배치도(장비별 레이어) ----------------------------------------------------------
LAYER_COLORS = {"FRAME": 8, "CABINET": 9, "CONVEYOR": 5, "BOXLINE": 4, "DELTA": 6, "UR": 150,
                "CRATE": 3, "CAMERA": 1, "PANEL": 30, "PRODUCT": 42}


def layout(parts: list[TwinPart], path: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    doc = new_doc()
    msp = doc.modelspace()
    solid, _ = _split(parts)
    medges = _mesh_edges(solid)
    for g, ko in GROUPS.items():
        doc.layers.add(f"EQ_{g}", color=LAYER_COLORS.get(g, 7), lineweight=35)
        doc.layers.get(f"EQ_{g}").description = ko
    top = View("top", "", (0, 0, 1), (1, 0, 0), hidden=False)
    for g in GROUPS:
        if g == "CABINET":  # 상판 아래(평면에서 가려짐)
            continue
        vis, _ = project([p for p in solid if p.group == g], top, medges)
        draw_edges(msp, vis, f"EQ_{g}", 0, 0)
    w = cfg["workbench"]
    x0, x1 = (v * MM for v in w["x_range"])
    y0, y1 = (v * MM for v in w["y_range"])
    dim(msp, (x0, y0), (x1, y0), (0, y0 - 150))
    dim(msp, (x0, y0), (x0, y1), (x0 - 150, 0), angle=90)
    labels = [
        ("공급 컨베이어", (cfg["conveyor"]["x_start"] + 0.05, -0.17)),
        ("델타 로봇", tuple(cfg["delta"]["base"][:2])),
        ("UR3", tuple(cfg["ur"]["base"][:2])),
        ("적재함 · 출고", tuple(cfg["crate"]["pos"])),
        ("카메라 A", tuple(cfg["camera_a"]["position"][:2])),
        ("카메라 B", tuple(cfg["camera_b"]["position"][:2])),
        ("박스 컨베이어", (cfg["box"]["infeed_pos"][0], cfg["box"]["infeed_pos"][1] + 0.08)),
    ]
    for name, (px, py) in labels:
        X, Y = px * MM, py * MM
        msp.add_circle((X, Y), 12, dxfattribs={"layer": "CENTER"})
        text(msp, f"{name} ({X:.0f}, {Y:.0f})", X + 25, Y + 25, 2.5)
    for i, pos in enumerate((cfg["delta"]["base"], cfg["crate"]["pos"], cfg["ur"]["base"])):
        dim(msp, (0, 0), (pos[0] * MM, pos[1] * MM), (0, y0 - 320 - i * 110))
        if abs(pos[1]) > 1e-6:
            dim(msp, (0, 0), (pos[0] * MM, pos[1] * MM), (x1 + 160 + i * 110, 0), angle=90)
    lx = x1 + 600
    text(msp, "원점(0,0) = 컨베이어 입구 중심 · 상판 윗면", lx, y1, 3.0)
    text(msp, "+X 이송 방향, +Y 박스 · UR 쪽, 단위 mm", lx, y1 - 60, 3.0)
    text(msp, "레이어(장비 그룹, 켜고 끄기)", lx, y1 - 180, 3.5)
    for i, (g, ko) in enumerate(GROUPS.items()):
        yy = y1 - 260 - i * 55
        msp.add_line((lx, yy + 10), (lx + 60, yy + 10), dxfattribs={"layer": f"EQ_{g}"})
        text(msp, f"EQ_{g} : {ko}", lx + 80, yy, 2.5)
    title_block(msp, lx + 180 * SCALE, y0 - 200, "미니팩토리 설비(셀) #1 배치도(평면)",
                "MF-CELL-01-LAYOUT", "3D 트윈 형상 · 장비별 레이어")
    doc.saveas(path)
    return {"entities": len(msp)}
