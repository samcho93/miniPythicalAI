// 2분할 화면: 현장(대시보드 + 공장 라인) · 운영(ERP + MES). 각 칸은 독립 iframe(?embed=1).
// 경계선을 끌어 크기 조절, 좌우/위아래 전환, 자리 바꾸기, 한쪽 크게 보기. 설정은 이 브라우저에 저장.
import { useCallback, useEffect, useRef, useState, type CSSProperties } from 'react';
import { appUrl, DEMO } from '../lib/demo';

interface Pane {
  title: string;
  src: string;
}
export const SPLITS = {
  site: {
    title: '현장',
    panes: [
      { title: '대시보드', src: '/dashboard?embed=1' },
      { title: '공장 라인 (3D)', src: '/line?embed=1&quality=low' },
    ],
  },
  ops: {
    title: '운영',
    panes: [
      { title: 'ERP', src: '/erp?embed=1' },
      { title: 'MES', src: '/mes?embed=1' },
    ],
  },
} as const satisfies Record<string, { title: string; panes: readonly [Pane, Pane] }>;
export type SplitId = keyof typeof SPLITS;

interface Layout {
  dir: 'row' | 'col';
  ratio: number; // 첫 칸 비율 0.2~0.8
  swapped: boolean;
}
const DEFAULT: Layout = { dir: 'row', ratio: 0.5, swapped: false };
const clamp = (v: number) => Math.min(0.8, Math.max(0.2, v));

function load(key: string): Layout {
  try {
    const v = JSON.parse(window.localStorage.getItem(key) ?? 'null') as Partial<Layout> | null;
    if (!v) return DEFAULT;
    return {
      dir: v.dir === 'col' ? 'col' : 'row',
      ratio: typeof v.ratio === 'number' ? clamp(v.ratio) : 0.5,
      swapped: !!v.swapped,
    };
  } catch {
    return DEFAULT;
  }
}

export function SplitPage({ id }: { id: SplitId }) {
  const split = SPLITS[id];
  const key = `factory.split.${id}.v1`;
  const [lay, setLay] = useState<Layout>(() => load(key));
  const [max, setMax] = useState<0 | 1 | null>(null);
  const [drag, setDrag] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const mock = DEMO || new URLSearchParams(window.location.search).get('mock') === '1';

  useEffect(() => {
    try {
      window.localStorage.setItem(key, JSON.stringify(lay));
    } catch {
      /* 저장 불가 — 이번 화면에서만 유지 */
    }
  }, [key, lay]);

  const move = useCallback(
    (e: PointerEvent) => {
      const r = box.current?.getBoundingClientRect();
      if (!r) return;
      const v = lay.dir === 'row' ? (e.clientX - r.left) / r.width : (e.clientY - r.top) / r.height;
      setLay((l) => ({ ...l, ratio: clamp(v) }));
    },
    [lay.dir],
  );
  useEffect(() => {
    if (!drag) return;
    const up = () => setDrag(false);
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
    return () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
    };
  }, [drag, move]);

  const order: [0 | 1, 0 | 1] = lay.swapped ? [1, 0] : [0, 1];
  const a = `${lay.ratio}fr ${1 - lay.ratio}fr`;
  const grid: CSSProperties =
    max !== null
      ? {}
      : lay.dir === 'row'
        ? { gridTemplateColumns: a, gridTemplateRows: '1fr' }
        : { gridTemplateRows: a, gridTemplateColumns: '1fr' };

  return (
    <div className="split-page">
      <div className="all-toolbar" role="toolbar" aria-label={`${split.title} 2분할 배치`}>
        <strong>{split.title} 2분할</strong>
        <button
          type="button"
          aria-pressed={lay.dir === 'row'}
          onClick={() => setLay({ ...lay, dir: 'row' })}
        >
          좌우
        </button>
        <button
          type="button"
          aria-pressed={lay.dir === 'col'}
          onClick={() => setLay({ ...lay, dir: 'col' })}
        >
          위아래
        </button>
        <button type="button" onClick={() => setLay({ ...lay, swapped: !lay.swapped })}>
          ⇄ 자리 바꾸기
        </button>
        <span className="muted small all-hint">
          경계선을 끌어 크기 조절 · 제목을 눌러 크게 보기
        </span>
        <button
          type="button"
          onClick={() => {
            setLay(DEFAULT);
            setMax(null);
          }}
        >
          초기화
        </button>
      </div>
      <div
        ref={box}
        className={['split-grid', lay.dir, drag ? 'resizing' : '', max !== null ? 'zoomed' : '']
          .filter(Boolean)
          .join(' ')}
        style={grid}
      >
        {/* DOM 순서는 고정(옮기면 iframe 이 다시 로드됨) — 자리는 order 로만 */}
        {([0, 1] as const).map((i) => {
          const p = split.panes[i];
          const place = order.indexOf(i);
          return (
            <section
              key={p.src}
              className={max !== null && max !== i ? 'all-cell hidden' : 'all-cell'}
              style={{ order: place }}
            >
              <div className="all-title">
                <button
                  type="button"
                  className="all-zoom"
                  aria-pressed={max === i}
                  onClick={() => setMax(max === i ? null : i)}
                >
                  <span>{p.title}</span>
                  <span aria-hidden="true">{max === i ? '⤡ 2분할로' : '⤢ 크게'}</span>
                </button>
              </div>
              <iframe
                title={p.title}
                src={appUrl(mock && p.src.startsWith('/line') ? `${p.src}&mock=1` : p.src)}
              />
            </section>
          );
        })}
        {max === null && (
          <div
            className={`split-bar ${lay.dir}`}
            role="separator"
            aria-orientation={lay.dir === 'row' ? 'vertical' : 'horizontal'}
            aria-label="두 화면 크기"
            aria-valuenow={Math.round(lay.ratio * 100)}
            aria-valuemin={20}
            aria-valuemax={80}
            tabIndex={0}
            style={
              lay.dir === 'row'
                ? { left: `calc(${lay.ratio * 100}% - 5px)` }
                : { top: `calc(${lay.ratio * 100}% - 5px)` }
            }
            onPointerDown={(e) => {
              e.preventDefault();
              setDrag(true);
            }}
            onDoubleClick={() => setLay({ ...lay, ratio: 0.5 })}
            onKeyDown={(e) => {
              const d =
                e.key === 'ArrowLeft' || e.key === 'ArrowUp'
                  ? -0.05
                  : e.key === 'ArrowRight' || e.key === 'ArrowDown'
                    ? 0.05
                    : 0;
              if (!d) return;
              e.preventDefault();
              setLay({ ...lay, ratio: clamp(lay.ratio + d) });
            }}
          />
        )}
      </div>
    </div>
  );
}
