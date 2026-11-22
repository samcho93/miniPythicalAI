"""설비(셀) 1대의 CAD 내보내기: 3D 디지털트윈에 그려진 형상을 그대로 STEP · DXF 로.

    python scripts/export_cad.py              # 3D 장면 추출 → docs/cad/ (STEP · DXF · CSV · 미리보기)
    python scripts/export_cad.py --png        # DXF 미리보기 PNG 포함
    python scripts/export_cad.py --ur-keep 1  # UR3 메시를 단순화하지 않음(STEP 이 매우 커짐)

1단계(형상 추출): web/scripts/export-twin-geometry.mjs 가 Vite + 헤드리스 브라우저로
  /line?mock=1&freeze=1&cad=1(설비 1대 · 대기 자세)을 열고 장면의 모든 부품을 꺼냅니다
  (build/cad/twin_geometry.json).
2단계(이 스크립트): 기본 형상은 같은 치수의 정확한 솔리드로, UR3 메시는 다면체로 만들어 STEP · DXF 를 씁니다.
필요: Node(웹 의존성 설치됨) · Edge/Chrome, Python 패키지 requirements-cad.txt.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cad_dxf import drawing, layout  # noqa: E402
from cad_twin import GROUPS, MM, build_shapes, compound_of, export_step, load  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def extract(geometry: Path) -> None:
    node = "node.exe" if os.name == "nt" else "node"
    subprocess.run([node, "scripts/export-twin-geometry.mjs", str(geometry)],
                   cwd=ROOT / "web", check=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="설비 1대 CAD 내보내기(3D 트윈 형상 그대로)")
    ap.add_argument("--out", default=str(ROOT / "docs" / "cad"))
    ap.add_argument("--geometry", default=str(ROOT / "build" / "cad" / "twin_geometry.json"),
                    help="3D 장면에서 추출한 형상(JSON). 없거나 --refresh 면 새로 추출")
    ap.add_argument("--refresh", action="store_true", help="3D 장면에서 형상을 다시 추출")
    ap.add_argument("--ur-keep", type=float, default=0.15,
                    help="UR3 메시 삼각형 유지 비율(0~1, 기본 0.15 ≈ 1.3만 개)")
    ap.add_argument("--png", action="store_true", help="DXF 미리보기 PNG 도 만들기")
    args = ap.parse_args()
    out, geometry = Path(args.out), Path(args.geometry)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    if args.refresh or not geometry.exists():
        extract(geometry)
    meta, parts = load(geometry)
    with open(ROOT / "config" / "line.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    build_shapes(parts, mesh_keep=args.ur_keep)
    ur_tris = sum(len(p.tris) for p in parts if p.is_mesh and p.tris is not None)
    ur_note = (f"(삼각형 {ur_tris:,}개, 원본의 {args.ur_keep:.0%})" if args.ur_keep < 1
               else f"(원본 삼각형 {ur_tris:,}개)")
    report: dict[str, object] = {"source": meta.get("created"), "pose": meta.get("pose"),
                                 "parts": len(parts), "ur_triangles": ur_tris}
    report["step"] = export_step(parts, out / "mf_cell_01.step")
    report["drawing"] = drawing(parts, out / "mf_cell_01_drawing.dxf", cfg, ur_note)
    report["layout"] = layout(parts, out / "mf_cell_01_layout.dxf", cfg)
    with open(out / "mf_cell_01_parts.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["no", "group", "group_ko", "name", "shape", "params", "x_mm", "y_mm", "z_mm",
                    "color"])
        for i, p in enumerate(parts, 1):
            params = "" if p.is_mesh else json.dumps(
                {k: v for k, v in p.params.items() if not k.endswith("Segments")},
                ensure_ascii=False)
            w.writerow([i, p.group, GROUPS.get(p.group, p.group), p.name,
                        "Mesh" if p.is_mesh else p.type.replace("Geometry", ""), params,
                        *(f"{p.m[k, 3] * MM:.1f}" for k in range(3)), p.color])
    import cadquery as cq

    cq.exporters.export(
        cq.Workplane().add(compound_of([p.shape for p in parts
                                        if p.shape is not None and not p.cosmetic])),
        str(out / "mf_cell_01_preview.svg"),
        opt={"projectionDir": (1, -1, 0.8), "showHidden": False, "width": 1400, "height": 1000,
             "strokeWidth": 0.3})
    if args.png:
        from ezdxf import recover
        from ezdxf.addons.drawing import matplotlib as dm

        for name in ("mf_cell_01_drawing", "mf_cell_01_layout"):
            doc, _ = recover.readfile(out / f"{name}.dxf")
            dm.qsave(doc.modelspace(), str(out / f"{name}.png"), bg="#FFFFFF", dpi=150,
                     size_inches=(16, 11.3))
    report["seconds"] = round(time.perf_counter() - t0, 1)
    (out / "export_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                            encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
