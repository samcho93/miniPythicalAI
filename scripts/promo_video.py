"""홍보 동영상 만들기(음성 없음 · 배경 음악 · 화면 자막 + SRT).

    python scripts/promo_video.py
        [--shots build/promo/shots]       # 화면 스틸(UI, 1920x1080 @1.5x)
        [--twin build/promo5]             # 3D 클립 · 스틸(공장 전체 = 설비 4대)
        [--twin-cell build/promo4]        # 3D 클립(설비 1대 근접)
        [--out docs/promo]

촬영은 web/scripts/promo-capture.mjs(HEADED=1 DSF=1 LINE_PATH=/line?mock=1&cells=4 …).
배경 음악은 이 스크립트가 직접 합성(저작권 걱정 없는 자작곡),
영상은 Pillow 로 프레임을 그려 ffmpeg 에 넘깁니다.
"""

from __future__ import annotations

import argparse
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from scipy.io import wavfile
from scipy.signal import butter, fftconvolve, sosfilt

ROOT = Path(__file__).resolve().parents[1]
W, H, FPS = 1920, 1080, 30
XFADE = 0.6
FONT_B = "C:/Windows/Fonts/malgunbd.ttf"
FONT_R = "C:/Windows/Fonts/malgun.ttf"
ACCENT = (59, 130, 246)
NAVY = (11, 22, 40)


def font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_B if bold else FONT_R, size)


# =============================================================== 배경 음악(합성)
SR = 44100


def _midi(n: float) -> float:
    return 440.0 * 2 ** ((n - 69) / 12)


def _saw(f: float, t: np.ndarray, harmonics: int = 14) -> np.ndarray:
    out = np.zeros_like(t)
    for k in range(1, harmonics + 1):
        if f * k > 9000:
            break
        out += np.sin(2 * np.pi * f * k * t) / k
    return out


def music(total: float, path: Path) -> None:
    """96 BPM 잔잔한 테크 팝: 패드 · 베이스 · 아르페지오 · 가벼운 비트(전부 합성)."""
    rng = np.random.default_rng(7)
    n = int(total * SR) + SR
    L, R = np.zeros(n), np.zeros(n)
    beat = 60 / 96
    bar = beat * 4
    chords = [[53, 57, 60, 64], [55, 59, 62, 66 - 2], [52, 55, 59, 62], [57, 60, 64, 67]]
    span = bar * 2
    drums_on, drums_off = 9.0, total - 9.0
    clap_on = 40.0

    def add(sig: np.ndarray, start: float, gl: float, gr: float) -> None:
        i = int(start * SR)
        if i >= n:
            return
        m = min(len(sig), n - i)
        L[i:i + m] += sig[:m] * gl
        R[i:i + m] += sig[:m] * gr

    pad_l, pad_r = np.zeros(n), np.zeros(n)
    k = 0
    t0 = 0.0
    while t0 < total:
        notes = chords[k % len(chords)]
        dur = span + 0.8
        t = np.arange(int(dur * SR)) / SR
        env = np.minimum(1, t / 0.9) * np.minimum(1, np.maximum(0, (dur - t) / 0.8))
        for side, det in ((pad_l, -5), (pad_r, 5)):
            v = np.zeros_like(t)
            for note in notes:
                for c in (det, 0):
                    v += _saw(_midi(note) * 2 ** (c / 1200), t, 10)
            i = int(t0 * SR)
            m = min(len(v), n - i)
            side[i:i + m] += (v * env)[:m]
        # 베이스(4분음표, 근음)
        root = _midi(notes[0] - 12)
        for b in range(8):
            bt = t0 + b * beat
            tt = np.arange(int(beat * SR)) / SR
            s = (np.sin(2 * np.pi * root * tt) + 0.25 * np.sin(4 * np.pi * root * tt))
            s *= np.exp(-tt * 3.2) * np.minimum(1, tt / 0.01)
            g = 0.55 if bt >= drums_on - bar else 0.3
            add(s * g, bt, 1, 1)
        # 아르페지오(16분음표)
        if t0 >= drums_on - span and t0 < total - 6:
            seq = [notes[0], notes[1], notes[2], notes[3], notes[2], notes[1]]
            step = beat / 2
            for j in range(int(span / step)):
                f = _midi(seq[j % len(seq)] + 12)
                tt = np.arange(int(0.6 * SR)) / SR
                s = np.sin(2 * np.pi * f * tt) * np.exp(-tt * 7) + \
                    0.3 * np.sin(4 * np.pi * f * tt) * np.exp(-tt * 11)
                s *= np.minimum(1, tt / 0.004)
                pan = 0.35 if j % 2 else 0.65
                add(s * 0.16, t0 + j * step, 1 - pan, pan)
        t0 += span
        k += 1
    sos = butter(2, 1500, "lowpass", fs=SR, output="sos")
    pad_l, pad_r = sosfilt(sos, pad_l) * 0.05, sosfilt(sos, pad_r) * 0.05
    L += pad_l
    R += pad_r

    # 드럼
    hp = butter(2, 7000, "highpass", fs=SR, output="sos")
    bp = butter(2, [900, 3500], "bandpass", fs=SR, output="sos")
    bt = 0.0
    i = 0
    while bt < total:
        if drums_on <= bt < drums_off:
            if i % 2 == 0:
                tt = np.arange(int(0.45 * SR)) / SR
                ph = 2 * np.pi * np.cumsum(48 + 110 * np.exp(-tt * 28)) / SR
                add(np.sin(ph) * np.exp(-tt * 6.5) * 0.75, bt, 1, 1)
            elif bt >= clap_on:
                tt = np.arange(int(0.3 * SR)) / SR
                s = sosfilt(bp, rng.standard_normal(len(tt))) * np.exp(-tt * 16)
                add(s * 0.22, bt, 0.9, 1)
            tt = np.arange(int(0.08 * SR)) / SR
            h = sosfilt(hp, rng.standard_normal(len(tt))) * np.exp(-tt * 55)
            add(h * 0.12, bt + beat / 2, 0.7, 1)
        bt += beat
        i += 1

    # 잔향 · 마스터
    tt = np.arange(int(2.2 * SR)) / SR
    ir = rng.standard_normal(len(tt)) * np.exp(-tt / 0.45)
    ir /= np.sqrt(np.sum(ir ** 2))
    L += fftconvolve(L, ir)[:n] * 0.18
    ir_r = rng.standard_normal(len(tt)) * np.exp(-tt / 0.45)
    R += fftconvolve(R, ir_r / np.sqrt(np.sum(ir_r ** 2)))[:n] * 0.18
    st = np.stack([L, R], 1)[: int(total * SR)]
    st = np.tanh(st * 1.1)
    st /= np.max(np.abs(st)) + 1e-9
    m = len(st)
    fade = np.ones(m)
    fi, fo = int(2 * SR), int(4.5 * SR)
    fade[:fi] = np.linspace(0, 1, fi)
    fade[-fo:] = np.linspace(1, 0, fo) ** 1.5
    st *= fade[:, None] * 0.89
    wavfile.write(path, SR, (st * 32767).astype(np.int16))


# =============================================================== 그림 도구
def cover(img: Image.Image, scale: float = 1.0) -> Image.Image:
    """16:9 로 꽉 채우기(스크롤바 등 오른쪽 · 아래 가장자리 약간 자름) 후 (W*scale, H*scale)."""
    w, h = img.size
    tw, th = int(W * scale), int(H * scale)
    r = max(tw / w, th / h)
    img = img.convert("RGB").resize((round(w * r), round(h * r)), Image.Resampling.LANCZOS)
    return img.crop((0, 0, tw, th))


def strip_scrollbar(img: Image.Image) -> Image.Image:
    w, h = img.size
    if (w, h) == (W, H):  # DSF 1 캡처: 오른쪽 스크롤바 16px
        return img.crop((0, 0, w - 16, h - 9))
    return img


def ken_burns(base: Image.Image, u: float, z0: float, z1: float, fx: float, fy: float) -> Image.Image:
    """base 는 (W*S, H*S). z = 확대(1 = 전체가 보임, S = 1:1)."""
    bw, bh = base.size
    z = z0 + (z1 - z0) * (3 * u * u - 2 * u * u * u)
    vw, vh = bw / z, bh / z
    x0, y0 = (bw - vw) * fx, (bh - vh) * fy
    return base.transform((W, H), Image.Transform.AFFINE, (vw / W, 0, x0, 0, vh / H, y0),
                          Image.Resampling.BICUBIC)


def wrap(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, maxw: int) -> list[str]:
    lines: list[str] = []
    cur = ""
    for word in text.split(" "):
        cand = (cur + " " + word).strip()
        if draw.textlength(cand, font=f) <= maxw or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = word
    lines.append(cur)
    return lines


def caption_layer(text: str, chapter: str | None) -> Image.Image:
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    if text:
        f = font(42)
        lines = wrap(d, text, f, 1500)
        lh = 60
        tw = max(d.textlength(s, font=f) for s in lines)
        bw, bh = tw + 96, lh * len(lines) + 44
        x0, y0 = (W - bw) / 2, H - 70 - bh
        d.rounded_rectangle((x0, y0, x0 + bw, y0 + bh), 22, fill=(8, 15, 28, 205))
        for i, s in enumerate(lines):
            sw = d.textlength(s, font=f)
            d.text(((W - sw) / 2, y0 + 20 + i * lh), s, font=f, fill=(255, 255, 255, 255))
    if chapter:
        f = font(28)
        tw = d.textlength(chapter, font=f)
        d.rounded_rectangle((56, 48, 56 + tw + 56, 48 + 52), 26, fill=(*ACCENT, 235))
        d.ellipse((76, 68, 88, 80), fill=(255, 255, 255, 255))
        d.text((100, 55), chapter, font=f, fill=(255, 255, 255, 255))
    return lay


def title_layer(title: str, sub: str, small: str = "", center: bool = False,
                kicker: str = "") -> Image.Image:
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    if center:
        d.rectangle((0, 0, W, H), fill=(*NAVY, 150))
    else:
        u = np.linspace(0, 1, 1400)
        g = (238 * np.clip(1 - np.maximum(0, u - 0.45) / 0.55, 0, 1) ** 1.6).astype(np.uint8)
        grad = Image.fromarray(np.tile(g, (H, 1)), "L")
        dark = Image.new("RGBA", (1400, H), (*NAVY, 255))
        dark.putalpha(grad)
        lay.alpha_composite(dark)
    ft, fs, fk = font(84), font(38, False), font(30)
    x = 120
    lines = title.split("\n")
    block = len(lines) * 108 + 80 + (60 if kicker else 0)
    y = (H - block) / 2 - 20
    if kicker:
        kw = d.textlength(kicker, font=fk)
        kx = (W - kw) / 2 if center else x
        d.text((kx, y), kicker, font=fk, fill=(147, 197, 253, 255))
        y += 64
    for s in lines:
        sw = d.textlength(s, font=ft)
        d.text(((W - sw) / 2 if center else x, y), s, font=ft, fill=(255, 255, 255, 255))
        y += 108
    bar_x = (W - 120) / 2 if center else x
    d.rounded_rectangle((bar_x, y + 8, bar_x + 120, y + 16), 4, fill=(*ACCENT, 255))
    y += 44
    sw = d.textlength(sub, font=fs)
    d.text(((W - sw) / 2 if center else x, y), sub, font=fs, fill=(226, 232, 240, 255))
    if small:
        f2 = font(26, False)
        y += 80
        for s in small.split("\n"):
            sw = d.textlength(s, font=f2)
            d.text(((W - sw) / 2 if center else x, y), s, font=f2, fill=(186, 198, 214, 255))
            y += 40
    return lay


# =============================================================== 타임라인
@dataclass
class Seg:
    dur: float
    frame: Callable[[float], Image.Image]  # 구간 안 시각(초) → RGB 프레임
    overlay: Image.Image | None = None
    srt: str = ""
    ov_in: float = 0.45
    extra: dict[str, object] = field(default_factory=dict)


def still_seg(img: Image.Image, dur: float, z: tuple[float, float] = (1.0, 1.1),
              f: tuple[float, float] = (0.5, 0.3)) -> Callable[[float], Image.Image]:
    base = cover(strip_scrollbar(img), 1.12)

    def fr(t: float) -> Image.Image:
        return ken_burns(base, t / dur, z[0], z[1], f[0], f[1])

    return fr


def blur_seg(img: Image.Image, dur: float) -> Callable[[float], Image.Image]:
    base = cover(strip_scrollbar(img), 1.12).filter(ImageFilter.GaussianBlur(16))

    def fr(t: float) -> Image.Image:
        return ken_burns(base, t / dur, 1.0, 1.06, 0.5, 0.5)

    return fr


def clip_seg(frames_txt: Path, tmp: Path, start: float, dur: float) -> Callable[[float], Image.Image]:
    out = tmp / frames_txt.parent.name
    out.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(frames_txt),
                    "-ss", f"{start}", "-t", f"{dur + 0.2}",
                    "-vf", f"crop=1904:1071:0:0,scale={W}:{H}:flags=lanczos", "-fps_mode", "cfr",
                    "-r", str(FPS), "-q:v", "2", str(out / "c_%05d.jpg")], check=True)
    files = sorted(out.glob("c_*.jpg"))

    def fr(t: float) -> Image.Image:
        return Image.open(files[min(len(files) - 1, int(t * FPS))]).convert("RGB")

    return fr


def cad_canvas(path: Path) -> Image.Image:
    img = Image.open(path).convert("RGB")
    can = Image.new("RGB", (2880, 1620), (255, 255, 255))
    r = min(2760 / img.width, 1540 / img.height)
    img = img.resize((round(img.width * r), round(img.height * r)), Image.Resampling.LANCZOS)
    can.paste(img, ((2880 - img.width) // 2, (1620 - img.height) // 2))
    return can


def srt_time(s: float) -> str:
    ms = int(round(s * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", default=str(ROOT / "build/promo/shots"))
    ap.add_argument("--twin", default=str(ROOT / "build/promo5"))
    ap.add_argument("--twin-cell", default=str(ROOT / "build/promo4"))
    ap.add_argument("--out", default=str(ROOT / "docs/promo"))
    ap.add_argument("--preview", action="store_true", help="저해상도 · 빠른 확인용")
    args = ap.parse_args()
    shots, twin, cell, out = Path(args.shots), Path(args.twin), Path(args.twin_cell), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="promo_"))

    def shot(name: str) -> Image.Image:
        return Image.open(shots / f"{name}.png")

    segs: list[Seg] = []

    def add_clip(src: Path, name: str, dur: float, text: str, chap: str | None,
                 start: float = 0.6) -> None:
        segs.append(Seg(dur, clip_seg(src / "clips" / name / "frames.txt", tmp, start, dur),
                        caption_layer(text, chap), text))

    def add_still(img: Image.Image, dur: float, text: str, chap: str | None,
                  z: tuple[float, float] = (1.0, 1.1), f: tuple[float, float] = (0.5, 0.3)) -> None:
        segs.append(Seg(dur, still_seg(img, dur, z, f), caption_layer(text, chap), text))

    def add_card(img: Image.Image, kicker: str, title: str, sub: str, dur: float = 3.6) -> None:
        segs.append(Seg(dur, blur_seg(img, dur), title_layer(title, sub, center=True, kicker=kicker),
                        f"{title} — {sub}", ov_in=0.25))

    # 1. 3D 디지털트윈
    intro = "스마트 미니팩토리\n통합 플랫폼"
    segs.append(Seg(9.0, clip_seg(twin / "clips/twin_factory/frames.txt", tmp, 0.4, 9.0),
                    title_layer(intro, "ERP · MES · 3D 디지털트윈 · 예지보전을 하나의 웹에서",
                                kicker="교육 · 실습용 스마트팩토리"),
                    "스마트 미니팩토리 통합 플랫폼 — ERP · MES · 3D 디지털트윈 · 예지보전을 하나의 웹에서",
                    ov_in=0.8))
    add_clip(cell, "twin_cell", 8.0,
             "설비 1대 = 컨베이어 · 델타 로봇 · UR3 · 박스 라인 · 적재함 · 카메라 2대",
             "3D 디지털트윈")
    add_clip(cell, "twin_delta", 8.0,
             "카메라가 공작물의 위치와 각도를 찾고, "
             "델타 로봇이 컨베이어를 따라가며 집어 박스에 4개씩 담습니다",
             "3D 디지털트윈")
    add_clip(cell, "twin_ur", 8.0, "가득 찬 박스는 UR3 가 적재함에 쌓고, 적재함이 차면 출고합니다",
             "3D 디지털트윈")
    add_still(shot("line_page"), 7.0,
              "PLC 상태 · 카메라 · 센서를 실시간으로 — 명령은 확인 단계와 감사 로그를 거칩니다",
              "공장 라인", (1.0, 1.08), (0.5, 0.2))
    # 2. ERP → MES
    add_card(shot("erp_plans"), "02", "ERP → MES", "실제 기업의 계층 구조 그대로 계획하고 실행합니다")
    add_still(shot("erp_import"), 7.0,
              "예시 파일로 품목 · BOM · 거래처 · 재고 · 수주를 검증한 뒤 불러옵니다",
              "ERP", (1.0, 1.1), (0.3, 0.2))
    add_still(shot("erp_plans"), 7.0, "생산계획서 — 설비 배정 → 확정 → 생산 시작", "ERP",
              (1.1, 1.0), (0.4, 0.25))
    add_still(shot("erp_pro"), 7.0,
              "생산오더마다 자재 가용성을 확인하고, 부족하면 구매 · 입고 후 릴리스합니다",
              "ERP", (1.0, 1.1), (0.4, 0.2))
    add_still(shot("mes_pro"), 7.0, "MES 작업지시 — 공정 5단계 진행과 적재함마다 검사 LOT", "MES",
              (1.0, 1.1), (0.45, 0.25))
    add_still(shot("mes_dispatch"), 7.0,
              "디스패치 보드에서 끌어 놓아 설비 · 순서를 바꾸면, 계획대로 설비가 움직입니다",
              "MES", (1.1, 1.0), (0.5, 0.3))
    add_still(shot("erp_graph"), 6.0, "ERP ↔ MES 문서 흐름을 그래프로 한눈에", "연동",
              (1.0, 1.08), (0.5, 0.4))
    # 3. 대시보드
    add_card(shot("dashboard"), "03", "현장 대시보드", "생산 · 설비 · 품질을 실시간으로")
    add_still(shot("dashboard"), 7.0, "공장 · 설비별 OEE, 계획 진행률, 설비 가동 간트", "대시보드",
              (1.0, 1.1), (0.5, 0.2))
    add_still(shot("site_split"), 6.0, "현장 2분할 — 대시보드와 3D 라인을 한 화면에", "대시보드",
              (1.08, 1.0), (0.5, 0.4))
    # 4. 예지보전 · AI
    add_card(shot("pdm_overview"), "04", "예지보전 · AI", "데이터에서 정비 오더까지")
    add_still(shot("pdm_overview"), 7.0,
              "센서 · 비전 데이터 → 특징 → 모델 → 이상 점수 → 정비 오더", "예지보전",
              (1.0, 1.1), (0.5, 0.25))
    add_still(shot("fault_sim"), 7.0, "가상 고장을 블라인드로 주입해 진단을 실습합니다", "예지보전",
              (1.1, 1.0), (0.4, 0.3))
    add_still(shot("pdm_ai"), 7.0,
              "AI 로 분석하기 — 고장 라벨 없이 데이터만 보고 원인을 추정합니다", "AI",
              (1.0, 1.1), (0.5, 0.3))
    add_still(shot("ai_plan"), 7.0, "대화로 생산계획 초안을 만들고, 확정과 시작은 사람이 합니다", "AI",
              (1.0, 1.1), (0.5, 0.35))
    add_still(cad_canvas(ROOT / "docs/promo/img/cad_drawing.jpg"), 6.0,
              "3D 트윈 형상 그대로 STEP · DXF 도면으로 내보내기", "도면", (1.0, 1.12), (0.45, 0.4))
    # 5. 마무리
    bg = Image.open(twin / "shots/twin_factory.png")
    segs.append(Seg(8.5, blur_seg(bg, 8.5),
                    title_layer("하드웨어 없이도\n공장 전체가 돌아갑니다",
                                "시뮬레이션으로 계획부터 출고 · 정비까지 그대로 실습합니다",
                                "실장비(PLC · UR3 · 델타 · 카메라) 연동은 코드 · 문서까지 준비되어 있으며, "
                                "현장 시운전 전입니다.",
                                center=True, kicker="스마트 미니팩토리 통합 플랫폼"),
                    "하드웨어 없이도 공장 전체가 돌아갑니다 — "
                    "시뮬레이션으로 계획부터 출고 · 정비까지 그대로 실습합니다",
                    ov_in=0.4))

    # 시작 시각
    starts, t = [], 0.0
    for s in segs:
        starts.append(t)
        t += s.dur - XFADE
    total = t + XFADE
    print(f"구간 {len(segs)}개, 길이 {total:.1f}초")

    # 자막(SRT)
    srt = []
    for i, (s, st) in enumerate(zip(segs, starts, strict=True), 1):
        a = st + (s.ov_in if i == 1 else max(s.ov_in, XFADE * 0.6))
        b = st + s.dur - (XFADE if i < len(segs) else 0.6)
        srt.append(f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{s.srt}\n")
    (out / "promo.srt").write_text("\n".join(srt), encoding="utf-8")

    wav = ROOT / "build/promo/music.wav"
    wav.parent.mkdir(parents=True, exist_ok=True)
    music(total, wav)
    print("음악", wav)

    def render(k: int, local: float) -> Image.Image:
        s = segs[k]
        img = s.frame(local).convert("RGBA")
        if s.overlay is not None:
            a = min(1.0, max(0.0, (local - s.ov_in) / 0.35))
            a = min(a, max(0.0, (s.dur - 0.15 - local) / 0.35)) if k < len(segs) - 1 else a
            if a > 0:
                ov = s.overlay
                if a < 1:
                    ov = ov.copy()
                    ov.putalpha(ov.getchannel("A").point(lambda v: int(v * a)))
                img.alpha_composite(ov)
        return img.convert("RGB")

    size = "960x540" if args.preview else f"{W}x{H}"
    mp4 = out / ("promo_preview.mp4" if args.preview else "promo.mp4")
    enc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", size, "-r", str(FPS),
         "-i", "-", "-i", str(wav),
         "-filter_complex", "[1:a]loudnorm=I=-16:TP=-1.5:LRA=9[a]", "-map", "0:v", "-map", "[a]",
         "-c:v", "libx264", "-preset", "veryfast" if args.preview else "slow", "-crf", "20",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
         "-shortest", str(mp4)],
        stdin=subprocess.PIPE)
    assert enc.stdin is not None
    nframes = int(round(total * FPS))
    for fi in range(nframes):
        t = fi / FPS
        act = [k for k, st in enumerate(starts) if st <= t < st + segs[k].dur]
        if not act:
            act = [len(segs) - 1]
        frame = render(act[-1], t - starts[act[-1]])
        if len(act) > 1:
            prev = render(act[0], t - starts[act[0]])
            frame = Image.blend(prev, frame, (t - starts[act[-1]]) / XFADE)
        if fi < 12:  # 검은 화면에서 시작
            frame = Image.blend(Image.new("RGB", frame.size), frame, fi / 12)
        if fi >= nframes - 24:
            frame = Image.blend(frame, Image.new("RGB", frame.size), (fi - (nframes - 24)) / 24)
        if args.preview:
            frame = frame.resize((960, 540), Image.Resampling.BILINEAR)
        enc.stdin.write(frame.tobytes())
        if fi % 300 == 0:
            print(f"  {fi}/{nframes}")
    enc.stdin.close()
    enc.wait()
    print("동영상", mp4)


if __name__ == "__main__":
    main()
