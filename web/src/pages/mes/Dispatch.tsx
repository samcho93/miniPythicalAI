// MES 디스패치 보드: 설비(셀)별 작업지시 대기열. 끌어다 놓아 설비 · 순서를 바꾸고(대기 작업지시만),
// 배정을 파일로 저장 · 불러오기. 설비는 대기열 순서대로 작업지시를 시작합니다.
import { useQuery } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import { Badge, Card, ErrorNote, ToneBadge } from '../../components/ui';
import { errorMessage, get, post } from '../../lib/api';
import { fmtNum, fmtTime } from '../../lib/format';
import { useAction } from '../../lib/hooks';
import { COLORS } from '../../twin/cells';
import type { CellBrief } from '../../twin/types';

export interface DispatchWo {
  id: number;
  wo_no: string;
  plan_no: string | null;
  item_code: string | null;
  color: string | null;
  hex: string | null;
  target_qty: number;
  good_qty: number;
  progress: number;
  remaining_min: number;
  status: string;
  cell_no: number | null;
  seq: number;
  priority: number;
  planned_start: string | null;
  planned_end: string | null;
  started_at: string | null;
}
interface Board {
  cells: { cell_no: number; equipment_code: string; queue: DispatchWo[]; load_min: number }[];
  unassigned: DispatchWo[];
  box_cycle_s: number;
}

const DRAG = 'text/x-wo';

export function DispatchBoard() {
  const board = useQuery({
    queryKey: ['mes-dispatch'],
    queryFn: () => get<Board>('/api/mes/dispatch'),
    refetchInterval: 3000,
  });
  const cells = useQuery({
    queryKey: ['line-cells'],
    queryFn: () => get<CellBrief[]>('/api/line/cells'),
    refetchInterval: 5000,
  });
  const reorder = useAction(
    (a: { cell_no: number | null; ids: number[] }) =>
      post('/api/mes/dispatch/reorder', { cell_no: a.cell_no, work_order_ids: a.ids }),
    ['mes-dispatch', 'mes-work-orders'],
  );
  const importFile = useAction(
    async (f: File) => post('/api/mes/dispatch/import', JSON.parse(await f.text())),
    ['mes-dispatch'],
  );
  const exportFile = useAction(async () => {
    const data = await get<unknown>('/api/mes/dispatch/export');
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `dispatch_${new Date().toISOString().slice(0, 16).replace(/[:T]/g, '')}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }, []);
  const fileRef = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState<string | null>(null);

  const b = board.data;
  const briefs = new Map((cells.data ?? []).map((c) => [c.cell_no, c]));
  const columns: { key: string; cell: number | null; title: string; queue: DispatchWo[] }[] = b
    ? [
        ...b.cells.map((c) => ({
          key: `c${c.cell_no}`,
          cell: c.cell_no as number | null,
          title: `설비 #${c.cell_no}`,
          queue: c.queue,
        })),
        { key: 'u', cell: null, title: '미배정', queue: b.unassigned },
      ]
    : [];

  /** colKey 의 index 위치에 woId 를 넣은 새 순서로 저장 */
  const drop = (col: (typeof columns)[number], woId: number, index: number) => {
    const ids = col.queue.map((w) => w.id).filter((id) => id !== woId);
    ids.splice(Math.min(index, ids.length), 0, woId);
    reorder.run({ cell_no: col.cell, ids });
  };

  return (
    <Card
      title="디스패치 보드 · 설비별 작업 대기열"
      actions={
        <div className="cmd-row">
          <button type="button" className="btn-sm" onClick={() => exportFile.run(undefined)}>
            배정 저장(파일)
          </button>
          <button type="button" className="btn-sm" onClick={() => fileRef.current?.click()}>
            배정 불러오기…
          </button>
          <input
            ref={fileRef}
            type="file"
            accept="application/json,.json"
            hidden
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) importFile.run(f);
              e.target.value = '';
            }}
          />
        </div>
      }
    >
      <p className="muted small">
        대기 중인 작업지시 카드를 끌어 다른 설비나 순서로 옮기면 바로 저장되고, 설비는 맨 위부터
        생산합니다. 진행 중(▶)인 작업은 옮길 수 없습니다. 박스 1개 {b ? `${b.box_cycle_s}초` : '-'}{' '}
        기준.
      </p>
      <ErrorNote message={reorder.error ?? importFile.error ?? exportFile.error} />
      {board.isError && !b ? (
        <p className="state state-error">⚠ 연결 끊김 — {errorMessage(board.error)}</p>
      ) : !b ? (
        <p className="state">불러오는 중…</p>
      ) : (
        <div className="dispatch">
          {columns.map((col) => {
            const brief = col.cell ? briefs.get(col.cell) : undefined;
            const off = col.cell !== null && brief !== undefined && !brief.active;
            const load = col.queue.reduce((s, w) => s + w.remaining_min, 0);
            return (
              <section
                key={col.key}
                className={[
                  'dispatch-col',
                  off ? 'off' : '',
                  over === col.key ? 'drop-target' : '',
                ].join(' ')}
                aria-label={col.title}
                onDragOver={(e) => {
                  if (!e.dataTransfer.types.includes(DRAG)) return;
                  e.preventDefault();
                  setOver(col.key);
                }}
                onDragLeave={() => setOver((o) => (o === col.key ? null : o))}
                onDrop={(e) => {
                  setOver(null);
                  const id = Number(e.dataTransfer.getData(DRAG));
                  if (id) drop(col, id, col.queue.length);
                }}
              >
                <header>
                  <strong>{col.title}</strong>
                  {col.cell !== null &&
                    (off ? (
                      <ToneBadge tone="idle" icon="⏻">
                        사용 안 함
                      </ToneBadge>
                    ) : brief ? (
                      <Badge code={brief.state} />
                    ) : null)}
                  {brief?.product && (
                    <span className="small muted">
                      <i className="swatch" style={{ background: brief.product.hex }} />{' '}
                      {brief.product.color_name}
                    </span>
                  )}
                  <span className="muted small grow-right">
                    {col.queue.length}건 · {fmtNum(load, 1)}분
                  </span>
                </header>
                {col.queue.length === 0 && <p className="state small">비어 있음</p>}
                {col.queue.map((w, i) => (
                  <article
                    key={w.id}
                    className={w.status === 'RUNNING' ? 'wo-card running' : 'wo-card'}
                    draggable={w.status === 'WAITING'}
                    onDragStart={(e) => {
                      e.dataTransfer.setData(DRAG, String(w.id));
                      e.dataTransfer.effectAllowed = 'move';
                    }}
                    onDragOver={(e) => {
                      if (!e.dataTransfer.types.includes(DRAG)) return;
                      e.preventDefault();
                      e.stopPropagation();
                      setOver(col.key);
                    }}
                    onDrop={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      setOver(null);
                      const id = Number(e.dataTransfer.getData(DRAG));
                      if (id && id !== w.id) drop(col, id, i);
                    }}
                    title={w.status === 'WAITING' ? '끌어서 옮기기' : '진행 중'}
                  >
                    <div className="wo-card-head">
                      <i className="swatch" style={{ background: w.hex ?? COLORS.WHT!.hex }} />
                      <strong>{w.wo_no}</strong>
                      <span className="muted small">
                        {w.status === 'RUNNING' ? '▶ 진행' : `#${i + 1}`}
                      </span>
                    </div>
                    <div className="small">
                      {w.item_code} · {fmtNum(w.good_qty)}/{fmtNum(w.target_qty)}박스 · 우선{' '}
                      {w.priority}
                    </div>
                    <div className="meter tone-ok" aria-hidden="true">
                      <span style={{ width: `${Math.min(1, w.progress) * 100}%` }} />
                    </div>
                    <div className="muted small">
                      남은 {fmtNum(w.remaining_min, 1)}분
                      {w.planned_start ? ` · 계획 ${fmtTime(w.planned_start)}` : ''}
                    </div>
                  </article>
                ))}
              </section>
            );
          })}
        </div>
      )}
    </Card>
  );
}
