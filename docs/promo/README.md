# 홍보 자료

| 파일 | 내용 |
|---|---|
| `brochure.pdf` | 홍보 브로셔 A4 9쪽(원본 `brochure.html`, 그림 `img/`) |
| `promo.mp4` | 홍보 동영상 1080p · 약 2분 15초 · 음성 없음 · 배경 음악(자작 합성) · 화면 자막 |
| `promo.srt` | 같은 자막(SRT, UTF-8) — 유튜브 등에 별도 자막으로 올릴 때 |

배포 전 브로셔 마지막 쪽의 **문의처 칸**(기관명 · 담당자 · 연락처)을 채우세요.
화면은 모두 시뮬레이션으로 실행한 실제 앱이며, 실장비 연동은 현장 시운전 전(미검증)입니다.

## 다시 만들기

앱 실행(백엔드 + `npm run dev`, 설비 4대 · 생산계획 진행 중) 후:

```
cd web
# 화면 스틸(UI) — 1920x1080 @1.5x
node scripts/promo-capture.mjs http://localhost:5173 ../build/promo
# 3D 클립 — 실제 GPU 로 그려야 끊기지 않음(HEADED). 목 데이터 설비 4대 / 설비 1대
HEADED=1 DSF=1 ONLY=line SCQ=72 STEP_MS=150 LINE_PATH="/line?mock=1&cells=4" node scripts/promo-capture.mjs http://localhost:5173 ../build/promo5
HEADED=1 DSF=1 ONLY=line SCQ=72 STEP_MS=150 LINE_PATH="/line?mock=1" node scripts/promo-capture.mjs http://localhost:5173 ../build/promo4
# 브로셔 PDF (브로셔용 UI 그림은 VIEW=1366x860 DSF=2 로 찍어 img/ 에 JPEG 로)
node scripts/promo-pdf.mjs ../docs/promo/brochure.html ../docs/promo/brochure.pdf ../build/promo/pages
cd ..
# 동영상(음악 합성 · 자막 · 인코딩, 약 15분). --preview 는 저해상도 확인용
python scripts/promo_video.py
```

필요: ffmpeg, Python(numpy · scipy · Pillow), 맑은 고딕 글꼴(Windows).
