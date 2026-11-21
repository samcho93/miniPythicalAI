import { useCallback, useEffect, useRef, useState, type CSSProperties } from 'react';
import { appUrl, DEMO } from '../lib/demo';

// 각 셀은 독립 iframe(?embed=1). 개별 페이지에 만든 기능이 그대로 반영됩니다.
// 사용자 조정: 배치 프리셋 · 경계선 드래그(크기) · 제목 끌어 놓기(자리 바꾸기) · 확대. 설정은 이 브라우저에 저장.
const CELLS = {
  dashboard: { title: '대시보드', src: '/dashboard?embed=1' },
  line: { title: '미니공장 라인 (3D)', src: '/line?embed=1&quality=low' },
  erp: { title: 'ERP', src: '/erp?embed=1' },
  mes: { title: 'MES', src: '/mes?embed=1' },
} as const;
type CellId = keyof typeof CELLS;

type Layout = '2x2' | 'big-left' | 'big-top';
const LAYOUTS: { id: Layout; label: string; hint: string }[] = [
  { id: '2x2', label: '2×2', hint: '네 화면을 같은 격자로' },
  { id: 'big-left', label: '왼쪽 크게', hint: '첫 화면을 왼쪽에 크게, 나머지 세 개를 오른쪽에' },
  { id: 'big-top', label: '위 크게', hint: '첫 화면을 위에 크게, 나머지 세 개를 아래에' },
];

interface Arrangement {
  layout: Layout;
  order: CellId[];
  col: number; // 세로 경계선 위치(왼쪽 비율 0.15~0.85)
  row: number; // 가로 경계선 위치(위 비율)
}
const DEFAULT: Arrangement = {
  layout: '2x2',
  order: ['dashboard', 'line', 'erp', 'mes'],
  col: 0.5,
  row: 0.5,
};
const KEY = 'factory.all.layout.v1';
const clamp = (v: number) => Math.min(0.85, Math.max(0.15, v));

function load(): Arrangement {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (!raw) return DEFAULT;
    const v = JSON.parse(raw) as Partial<Arrangement>;
    const order = Array.isArray(v.order) ? v.order.filter((c): c is CellId => c in CELLS) : [];
    return {
      layout: LAYOUTS.some((l) => l.id === v.layout) ? (v.layout as Layout) : DEFAULT.layout,
      order: order.length === 4 && new Set(order).size === 4 ? order : DEFAULT.order,
      col: typeof v.col === 'number' ? clamp(v.col) : DEFAULT.col,
      row: typeof v.row === 'number' ? clamp(v.row) : DEFAULT.row,
    };
  } catch {
    return DEFAULT;
  }
}

function save(a: Arrangement): void {
  try {
    window.localStorage.setItem(KEY, JSON.stringify(a));
  } catch {
    /* 저장 불가(사생활 보호 모드 등) — 이번 화면에서만 유지 */
  }
}

/** 배치별 격자 템플릿과 i 번째 자리의 위치 */
function gridOf(a: Arrangement): { grid: CSSProperties; place: (i: number) => CSSProperties } {
  const c = `${a.col}fr ${1 - a.col}fr`;
  const r = `${a.row}fr ${1 - a.row}fr`;
  if (a.layout === 'big-left') {
    return {
      grid: { gridTemplateColumns: c, gridTemplateRows: '1fr 1fr 1fr' },
      place: (i) => (i === 0 ? { gridColumn: 1, gridRow: '1 / 4' } : { gridColumn: 2, gridRow: i }),
    };
  }
  if (a.layout === 'big-top') {
    return {
      grid: { gridTemplateColumns: '1fr 1fr 1fr', gridTemplateRows: r },
      place: (i) => (i === 0 ? { gridColumn: '1 / 4', gridRow: 1 } : { gridColumn: i, gridRow: 2 }),
    };
  }
  return {
    grid: { gridTemplateColumns: c, gridTemplateRows: r },
    place: (i) => ({ gridColumn: (i % 2) + 1, gridRow: Math.floor(i / 2) + 1 }),
  };
}

export function AllPage() {
  const [arr, setArr] = useState<Arrangement>(load);
  const [zoomed, setZoomed] = useState<CellId | null>(null);
  const [dragging, setDragging] = useState<'col' | 'row' | null>(null);
  const [dropOn, setDropOn] = useState<CellId | null>(null);
  const gridRef = useRef<HTMLDivElement>(null);
  // 목(mock) 모드로 열면 라인 셀에도 전달합니다(백엔드 없이 확인할 때).
  const mock = DEMO || new URLSearchParams(window.location.search).get('mock') === '1';

  useEffect(() => save(arr), [arr]);
  const update = (patch: Partial<Arrangement>) => setArr((a) => ({ ...a, ...patch }));

  const onPointerMove = useCallback(
    (e: PointerEvent) => {
      const el = gridRef.current;
      if (!el || !dragging) return;
      const r = el.getBoundingClientRect();
      if (dragging === 'col') update({ col: clamp((e.clientX - r.left) / r.width) });
      else update({ row: clamp((e.clientY - r.top) / r.height) });
    },
    [dragging],
  );
  useEffect(() => {
    if (!dragging) return;
    const up = () => setDragging(null);
    window.addEventListener('pointermove', onPointerMove);
    window.addEventListener('pointerup', up);
    return () => {
      window.removeEventListener('pointermove', onPointerMove);
      window.removeEventListener('pointerup', up);
    };
  }, [dragging, onPointerMove]);

  const swap = (from: CellId, to: CellId) => {
    if (from === to) return;
    setArr((a) => {
      const order = [...a.order];
      const i = order.indexOf(from);
      const j = order.indexOf(to);
      [order[i], order[j]] = [order[j]!, order[i]!];
      return { ...a, order };
    });
  };

  const { grid, place } = gridOf(arr);
  const showCol = !zoomed && arr.layout !== 'big-top';
  const showRow = !zoomed && arr.layout !== 'big-left';
  const keyStep = (axis: 'col' | 'row') => (e: React.KeyboardEvent) => {
    const d =
      (axis === 'col' ? { ArrowLeft: -1, ArrowRight: 1 } : { ArrowUp: -1, ArrowDown: 1 })[
        e.key as 'ArrowLeft'
      ] ?? 0;
    if (!d) return;
    e.preventDefault();
    update({ [axis]: clamp(arr[axis] + d * 0.05) });
  };

  return (
    <div className="all-page">
      <div className="all-toolbar" role="toolbar" aria-label="4분할 배치">
        <span className="muted small">배치</span>
        {LAYOUTS.map((l) => (
          <button
            key={l.id}
            type="button"
            title={l.hint}
            className={arr.layout === l.id ? 'active' : undefined}
            aria-pressed={arr.layout === l.id}
            onClick={() => update({ layout: l.id })}
          >
            {l.label}
          </button>
        ))}
        <span className="muted small all-hint">
          경계선을 끌어 크기 조절 · 제목을 끌어다 놓아 자리 바꾸기
        </span>
        <button
          type="button"
          onClick={() => {
            setArr(DEFAULT);
            setZoomed(null);
          }}
        >
          초기화
        </button>
      </div>
      <div
        ref={gridRef}
        className={['all-grid', zoomed ? 'zoomed' : '', dragging ? 'resizing' : '']
          .filter(Boolean)
          .join(' ')}
        style={zoomed ? undefined : grid}
        data-layout={arr.layout}
      >
        {/* DOM 순서는 고정(옮기면 iframe 이 다시 로드됨) — 자리는 격자 위치로만 바꿉니다. */}
        {DEFAULT.order.map((id) => {
          const c = CELLS[id];
          const i = arr.order.indexOf(id);
          return (
            <section
              key={id}
              className={[
                'all-cell',
                zoomed && zoomed !== id ? 'hidden' : '',
                dropOn === id ? 'drop-target' : '',
              ]
                .filter(Boolean)
                .join(' ')}
              style={zoomed ? undefined : place(i)}
              data-cell={id}
              onDragOver={(e) => {
                if (!e.dataTransfer.types.includes('text/x-cell')) return;
                e.preventDefault();
                setDropOn(id);
              }}
              onDragLeave={() => setDropOn((d) => (d === id ? null : d))}
              onDrop={(e) => {
                const from = e.dataTransfer.getData('text/x-cell') as CellId;
                setDropOn(null);
                if (from in CELLS) swap(from, id);
              }}
            >
              <div className="all-title">
                <span
                  className="all-handle"
                  draggable={!zoomed}
                  title="끌어서 다른 화면과 자리 바꾸기"
                  onDragStart={(e) => {
                    e.dataTransfer.setData('text/x-cell', id);
                    e.dataTransfer.effectAllowed = 'move';
                  }}
                  onDragEnd={() => setDropOn(null)}
                  aria-hidden="true"
                >
                  ⠿
                </span>
                <button
                  type="button"
                  className="all-zoom"
                  aria-pressed={zoomed === id}
                  onClick={() => setZoomed(zoomed === id ? null : id)}
                >
                  <span>{c.title}</span>
                  <span aria-hidden="true">{zoomed === id ? '⤡ 분할로' : '⤢ 확대'}</span>
                </button>
              </div>
              <iframe
                title={c.title}
                src={appUrl(id === 'line' && mock ? `${c.src}&mock=1` : c.src)}
              />
            </section>
          );
        })}
        {showCol && (
          <div
            className="all-split col"
            role="separator"
            aria-orientation="vertical"
            aria-label="왼쪽 · 오른쪽 크기"
            aria-valuenow={Math.round(arr.col * 100)}
            aria-valuemin={15}
            aria-valuemax={85}
            tabIndex={0}
            style={{ left: `calc(${arr.col * 100}% - 5px)` }}
            onPointerDown={(e) => {
              e.preventDefault();
              setDragging('col');
            }}
            onDoubleClick={() => update({ col: 0.5 })}
            onKeyDown={keyStep('col')}
          />
        )}
        {showRow && (
          <div
            className="all-split row"
            role="separator"
            aria-orientation="horizontal"
            aria-label="위 · 아래 크기"
            aria-valuenow={Math.round(arr.row * 100)}
            aria-valuemin={15}
            aria-valuemax={85}
            tabIndex={0}
            style={{ top: `calc(${arr.row * 100}% - 5px)` }}
            onPointerDown={(e) => {
              e.preventDefault();
              setDragging('row');
            }}
            onDoubleClick={() => update({ row: 0.5 })}
            onKeyDown={keyStep('row')}
          />
        )}
      </div>
    </div>
  );
}
