"""config/plc_map.yaml → plc/ 의 I/O 목록·라벨·디바이스 코멘트 CSV 생성.

    python plc/tools/gen_from_map.py

GX Works3 가져오기 형식(열 이름·순서)은 버전에 따라 다를 수 있습니다. 가져오기 전에
GX Works3 에서 빈 라벨/코멘트를 CSV 로 내보내 열 구성을 확인하고 맞추세요(형식 실장비 미검증).
"""

import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "common"))

import yaml  # noqa: E402

from factory_common.lineconfig import PlcMap  # noqa: E402

DATA_TYPE = {"bit": "Bit", "word": "Word [Signed]", "dword": "Double Word [Signed]",
             "block": "Word [Signed]"}
DIRECTION = {"X": "입력", "Y": "출력", "M": "내부", "D": "데이터"}


def main() -> None:
    with (ROOT / "config" / "plc_map.yaml").open(encoding="utf-8") as f:
        pm = PlcMap(yaml.safe_load(f))
    out = ROOT / "plc"
    tags = sorted(pm.tags.values(), key=lambda t: ("XYMD".index(t.kind), t.address))

    with (out / "io_list.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["label", "device", "kind", "direction", "type", "length", "scale", "unit",
                    "comment", "draft_extension"])
        for t in tags:
            w.writerow([t.name, t.device, t.kind, DIRECTION[t.kind], t.type, t.length,
                        t.scale if t.scale != 1.0 else "", t.unit, t.comment,
                        "Y" if t.ext else ""])

    # GX Works3 전역 라벨(Global Label) 가져오기용 초안
    with (out / "gxworks3_global_labels.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Label Name", "Data Type", "Class", "Assign (Device/Label)", "Comment"])
        for t in tags:
            dtype = DATA_TYPE[t.type]
            if t.type == "block":
                dtype = f"{dtype}(0..{t.length - 1})"
            w.writerow([t.name, dtype, "VAR_GLOBAL", t.device, t.comment])

    # 디바이스 코멘트 가져오기용 초안
    with (out / "gxworks3_device_comments.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Device Name", "Comment"])
        for t in tags:
            w.writerow([t.device, f"{t.name} {t.comment}"[:64]])
    print(f"생성: {len(tags)}개 태그 → plc/io_list.csv, gxworks3_*.csv")


if __name__ == "__main__":
    main()
