// ERP 생산계획서: 불러오기(예제 · 수주 · 파일) → 편집 · 저장 → 설비 배정 → 계획 확정 → 생산 시작(MES 작업지시).
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { AllocationChart, type Allocation } from '../../components/AllocationChart';
import { Badge, Card, ConfirmDialog, ErrorNote, Field, ToneBadge } from '../../components/ui';
import { del, errorMessage, get, post, put } from '../../lib/api';
import { fmtNum, fmtTime } from '../../lib/format';
import { useAction } from '../../lib/hooks';
import { COLOR_KEYS, COLORS, colorOfItem, MAX_CELLS, productCode } from '../../twin/cells';
import { shortageOf, ShortagePanel, type Atp } from './ProductionOrders';
import type { CellBrief } from '../../twin/types';

export interface ScheduleLine {
  plan_id?: number;
  plan_no?: string;
  item_code: string;
  item_name?: string;
  color?: string | null;
  qty: number;
  produced_qty?: number;
  priority: number;
  due_date: string | null;
  sales_order_line_id: number | null;
  order_no?: string | null;
  status?: string;
  work_order_nos?: string[];
}
export interface Schedule {
  id: number;
  schedule_no: string;
  name: string;
  plan_date: string;
  status: string;
  shift_hours: number;
  source: string;
  note: string | null;
  created_by: string;
  created_at: string;
  released_at: string | null;
  allocation: Allocation | null;
  lines: ScheduleLine[];
  total_qty: number;
  produced_qty: number;
}
interface Example {
  key: string;
  name: string;
  description: string;
  shift_hours: number;
  lines: { color: string; qty: number }[];
}

const SOURCE_KO: Record<string, string> = {
  MANUAL: '직접 작성',
  EXAMPLE: '예제',
  AI: 'AI 계획',
  IMPORT: '파일',
  ORDERS: '수주 기준',
};
const editable = (s: Schedule) => s.status === 'DRAFT' || s.status === 'CONFIRMED';

/** 계획서 JSON 을 파일로 내려받기 */
async function download(s: Schedule) {
  const data = await get<unknown>(`/api/erp/schedules/${s.id}/export`);
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `${s.schedule_no}_${s.plan_date}.json`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export function SchedulesModule() {
  const qc = useQueryClient();
  const list = useQuery({
    queryKey: ['erp-schedules'],
    queryFn: () => get<Schedule[]>('/api/erp/schedules'),
    refetchInterval: 5000,
  });
  const examples = useQuery({
    queryKey: ['erp-schedule-examples'],
    queryFn: () => get<Example[]>('/api/erp/schedules/examples'),
    staleTime: Infinity,
  });
  const [sel, setSel] = useState<number | null>(null);
  const rows = list.data ?? [];
  const current = rows.find((s) => s.id === sel) ?? rows[0] ?? null;
  const pick = (s: Schedule) => {
    setSel(s.id);
    void qc.invalidateQueries({ queryKey: ['erp-schedules'] });
  };
  const fromExample = useAction(
    (key: string) => post<Schedule>(`/api/erp/schedules/examples/${key}`),
    ['erp-schedules'],
    pick,
  );
  const fromOrders = useAction(
    () => post<Schedule>('/api/erp/schedules/from-orders', {}),
    ['erp-schedules'],
    pick,
  );
  const create = useAction(
    () =>
      post<Schedule>('/api/erp/schedules', {
        name: `새 생산계획 ${new Date().toLocaleDateString()}`,
        lines: [{ item_code: productCode('WHT'), qty: 10, priority: 3 }],
      }),
    ['erp-schedules'],
    pick,
  );
  const importFile = useAction(
    async (file: File) =>
      post<Schedule>('/api/erp/schedules/import', JSON.parse(await file.text())),
    ['erp-schedules'],
    pick,
  );
  const fileRef = useRef<HTMLInputElement>(null);
  const [exKey, setExKey] = useState('');

  return (
    <div className="sched">
      <Card
        title="생산계획서"
        actions={
          <button
            type="button"
            className="btn-sm btn-primary"
            onClick={() => create.run(undefined)}
          >
            + 새 계획서
          </button>
        }
        className="sched-list"
      >
        <div className="form-row" style={{ marginBottom: 8 }}>
          <Field label="예제 불러오기">
            <select value={exKey} onChange={(e) => setExKey(e.target.value)}>
              <option value="">선택</option>
              {(examples.data ?? []).map((e) => (
                <option key={e.key} value={e.key} title={e.description}>
                  {e.name}
                </option>
              ))}
            </select>
          </Field>
          <button
            type="button"
            className="btn-sm"
            disabled={!exKey || fromExample.pending}
            onClick={() => fromExample.run(exKey)}
          >
            불러오기
          </button>
        </div>
        <div className="cmd-row">
          <button
            type="button"
            className="btn-sm"
            disabled={fromOrders.pending}
            onClick={() => fromOrders.run(undefined)}
          >
            미출고 수주로 작성
          </button>
          <button type="button" className="btn-sm" onClick={() => fileRef.current?.click()}>
            파일 불러오기…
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
        <ErrorNote
          message={fromExample.error ?? fromOrders.error ?? create.error ?? importFile.error}
        />
        {list.isError && !list.data ? (
          <p className="state state-error">⚠ 연결 끊김 — {errorMessage(list.error)}</p>
        ) : rows.length === 0 ? (
          <p className="state">계획서가 없습니다. 예제를 불러오거나 새로 만드세요.</p>
        ) : (
          <ul className="sched-items">
            {rows.map((s) => (
              <li key={s.id}>
                <button
                  type="button"
                  className={current?.id === s.id ? 'active' : undefined}
                  onClick={() => setSel(s.id)}
                >
                  <span className="sched-title">
                    {s.name}
                    <Badge code={s.status} />
                  </span>
                  <span className="muted small">
                    {s.schedule_no} · {s.plan_date} · {SOURCE_KO[s.source] ?? s.source} ·{' '}
                    {fmtNum(s.total_qty)}박스
                    {s.allocation ? ` · 설비 ${s.allocation.cells_used}대` : ''}
                  </span>
                  <span className="sched-swatches" aria-hidden="true">
                    {s.lines.map((l, i) => (
                      <i
                        key={i}
                        className="swatch"
                        style={{ background: COLORS[l.color ?? 'WHT']?.hex }}
                      />
                    ))}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </Card>
      {current ? (
        <ScheduleEditor key={current.id} schedule={current} onDeleted={() => setSel(null)} />
      ) : (
        <Card title="계획서 내용">
          <p className="state">왼쪽에서 계획서를 고르세요.</p>
        </Card>
      )}
    </div>
  );
}

export function ScheduleEditor({
  schedule,
  onDeleted,
}: {
  schedule: Schedule;
  onDeleted: () => void;
}) {
  const qc = useQueryClient();
  const s = schedule;
  const canEdit = editable(s);
  const [draft, setDraft] = useState({
    name: s.name,
    plan_date: s.plan_date,
    shift_hours: s.shift_hours,
    note: s.note ?? '',
    lines: s.lines.map((l) => ({ ...l })),
  });
  const [dirty, setDirty] = useState(false);
  useEffect(() => {
    if (!dirty)
      setDraft({
        name: s.name,
        plan_date: s.plan_date,
        shift_hours: s.shift_hours,
        note: s.note ?? '',
        lines: s.lines.map((l) => ({ ...l })),
      });
  }, [s, dirty]);
  const [cells, setCells] = useState<string>(
    s.allocation?.cell_count ? String(s.allocation.cell_count) : 'auto',
  );
  const [co, setCo] = useState(s.allocation?.changeover_min ?? 5);
  const [ask, setAsk] = useState<null | 'release' | 'delete' | 'confirm'>(null);
  const [matchCells, setMatchCells] = useState(true);
  const lineCells = useQuery({
    queryKey: ['line-cells'],
    queryFn: () => get<CellBrief[]>('/api/line/cells'),
    refetchInterval: 5000,
  });
  const activeCells = (lineCells.data ?? []).filter((c) => c.active).length;
  const need = s.allocation?.cells_used ?? 0;

  const body = () => ({
    name: draft.name,
    plan_date: draft.plan_date,
    shift_hours: draft.shift_hours,
    note: draft.note || null,
    cell_count: cells === 'auto' ? null : Number(cells),
    changeover_min: co,
    source: s.source,
    lines: draft.lines.map((l) => ({
      item_code: l.item_code,
      qty: l.qty,
      priority: l.priority,
      due_date: l.due_date || null,
      sales_order_line_id: l.sales_order_line_id,
    })),
  });
  const save = useAction(
    () => put<Schedule>(`/api/erp/schedules/${s.id}`, body()),
    ['erp-schedules'],
    () => setDirty(false),
  );
  const realloc = useAction(
    () =>
      post<Schedule>(`/api/erp/schedules/${s.id}/allocate`, {
        cell_count: cells === 'auto' ? null : Number(cells),
        changeover_min: co,
        shift_hours: draft.shift_hours,
      }),
    ['erp-schedules'],
  );
  const confirm = useAction(() => post(`/api/erp/schedules/${s.id}/confirm`), ['erp-schedules']);
  const [shortage, setShortage] = useState<Atp | null>(null);
  const release = useAction(
    async (allowShortage: boolean) => {
      if (matchCells && need > activeCells)
        await put('/api/line/cells', { count: need, confirm: true });
      try {
        return await post<Schedule>(`/api/erp/schedules/${s.id}/release`, {
          allow_shortage: allowShortage,
        });
      } catch (e) {
        const atp = shortageOf(e);
        if (atp) {
          setShortage(atp); // 자재 부족: 표로 보여 주고 구매 · 강제 릴리스를 고르게 함
          return null;
        }
        throw e;
      }
    },
    ['erp-schedules', 'erp-orders', 'erp-pros', 'mes-work-orders', 'mes-dispatch', 'line-cells'],
    (r) => {
      if (r) setShortage(null);
    },
  );
  const remove = useAction(() => del(`/api/erp/schedules/${s.id}`), ['erp-schedules'], onDeleted);
  const exportFile = useAction(() => download(s), []);

  const setLine = (i: number, patch: Partial<ScheduleLine>) => {
    setDirty(true);
    setDraft((d) => ({ ...d, lines: d.lines.map((l, j) => (j === i ? { ...l, ...patch } : l)) }));
  };
  const err =
    save.error ??
    realloc.error ??
    confirm.error ??
    release.error ??
    remove.error ??
    exportFile.error;
  const a = s.allocation;

  return (
    <div className="stack">
      <Card
        title={
          <>
            {s.schedule_no} <Badge code={s.status} />{' '}
            <span className="muted small">
              {SOURCE_KO[s.source] ?? s.source} · 작성 {s.created_by} · {fmtTime(s.created_at)}
            </span>
          </>
        }
        actions={
          <div className="cmd-row">
            <button type="button" className="btn-sm" onClick={() => exportFile.run(undefined)}>
              내보내기(파일)
            </button>
            {canEdit && (
              <button type="button" className="btn-sm btn-danger" onClick={() => setAsk('delete')}>
                삭제
              </button>
            )}
          </div>
        }
      >
        <div className="form-row">
          <Field label="계획서 이름">
            <input
              value={draft.name}
              disabled={!canEdit}
              onChange={(e) => {
                setDirty(true);
                setDraft({ ...draft, name: e.target.value });
              }}
              style={{ minWidth: 240 }}
            />
          </Field>
          <Field label="계획일">
            <input
              type="date"
              value={draft.plan_date}
              disabled={!canEdit}
              onChange={(e) => {
                setDirty(true);
                setDraft({ ...draft, plan_date: e.target.value });
              }}
            />
          </Field>
          <Field label="가용 시간(설비 1대, 시간)">
            <input
              type="number"
              min={0.05}
              step={0.05}
              style={{ width: 90 }}
              value={draft.shift_hours}
              disabled={!canEdit}
              onChange={(e) => {
                setDirty(true);
                setDraft({ ...draft, shift_hours: Number(e.target.value) });
              }}
            />
          </Field>
        </div>
        <div className="table-wrap">
          <table className="sched-lines">
            <thead>
              <tr>
                <th>제품(색)</th>
                <th className="num">수량(박스)</th>
                <th>우선순위</th>
                <th>납기</th>
                <th>수주</th>
                <th className="num">생산</th>
                <th>작업지시</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {draft.lines.map((l, i) => {
                const color = colorOfItem(l.item_code) ?? 'WHT';
                return (
                  <tr key={i}>
                    <td>
                      <i className="swatch" style={{ background: COLORS[color]?.hex }} />{' '}
                      <select
                        value={color}
                        disabled={!canEdit || l.sales_order_line_id !== null}
                        onChange={(e) => setLine(i, { item_code: productCode(e.target.value) })}
                        aria-label="제품 색"
                      >
                        {COLOR_KEYS.map((k) => (
                          <option key={k} value={k}>
                            {COLORS[k]!.name} ({productCode(k)})
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="num">
                      <input
                        type="number"
                        min={1}
                        style={{ width: 80 }}
                        value={l.qty}
                        disabled={!canEdit}
                        onChange={(e) => setLine(i, { qty: Number(e.target.value) })}
                        aria-label="수량"
                      />
                    </td>
                    <td>
                      <select
                        value={l.priority}
                        disabled={!canEdit}
                        onChange={(e) => setLine(i, { priority: Number(e.target.value) })}
                        aria-label="우선순위"
                      >
                        {[1, 2, 3, 4, 5].map((p) => (
                          <option key={p} value={p}>
                            {p}
                            {p === 1 ? ' 긴급' : p === 5 ? ' 낮음' : ''}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <input
                        type="date"
                        value={l.due_date ?? ''}
                        disabled={!canEdit}
                        onChange={(e) => setLine(i, { due_date: e.target.value || null })}
                        aria-label="납기"
                      />
                    </td>
                    <td className="small">{l.order_no ?? '-'}</td>
                    <td className="num">{fmtNum(l.produced_qty ?? 0)}</td>
                    <td className="small">{(l.work_order_nos ?? []).join(', ') || '-'}</td>
                    <td>
                      {canEdit && draft.lines.length > 1 && (
                        <button
                          type="button"
                          className="btn-sm"
                          aria-label="줄 삭제"
                          onClick={() => {
                            setDirty(true);
                            setDraft((d) => ({ ...d, lines: d.lines.filter((_, j) => j !== i) }));
                          }}
                        >
                          ✕
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {canEdit && (
          <div className="cmd-row" style={{ marginTop: 8 }}>
            <button
              type="button"
              className="btn-sm"
              onClick={() => {
                setDirty(true);
                setDraft((d) => ({
                  ...d,
                  lines: [
                    ...d.lines,
                    {
                      item_code: productCode('RED'),
                      qty: 10,
                      priority: 3,
                      due_date: null,
                      sales_order_line_id: null,
                    },
                  ],
                }));
              }}
            >
              + 품목 추가
            </button>
            <button
              type="button"
              className="btn-primary btn-sm"
              disabled={!dirty || save.pending}
              onClick={() => save.run(undefined)}
            >
              편집 저장
            </button>
            {dirty && <span className="muted small">저장하지 않은 변경이 있습니다.</span>}
          </div>
        )}
        <ErrorNote message={err} />
      </Card>

      <Card
        title="설비 배정"
        actions={
          canEdit ? (
            <div className="form-row" style={{ margin: 0 }}>
              <Field label="설비 수">
                <select value={cells} onChange={(e) => setCells(e.target.value)}>
                  <option value="auto">자동</option>
                  {Array.from({ length: MAX_CELLS }, (_, i) => i + 1).map((n) => (
                    <option key={n} value={n}>
                      {n}대 고정
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="품목 전환(분)">
                <input
                  type="number"
                  min={0}
                  style={{ width: 64 }}
                  value={co}
                  onChange={(e) => setCo(Number(e.target.value))}
                />
              </Field>
              <button
                type="button"
                className="btn-sm"
                disabled={realloc.pending || dirty}
                title={dirty ? '먼저 편집 저장하세요' : undefined}
                onClick={() => realloc.run(undefined)}
              >
                다시 배정
              </button>
            </div>
          ) : null
        }
      >
        {!a ? (
          <p className="state">배정 결과 없음</p>
        ) : (
          <>
            <div className="lamps" style={{ marginBottom: 8 }}>
              <ToneBadge tone="info" icon="▦">
                필요 설비 {a.cells_used}대
              </ToneBadge>
              <span className="muted small">현재 사용 중 {activeCells || '-'}대</span>
              {a.feasible ? (
                <ToneBadge tone="ok" icon="✔">
                  가용 시간 안
                </ToneBadge>
              ) : (
                <ToneBadge tone="bad" icon="✖">
                  가용 시간 초과
                </ToneBadge>
              )}
            </div>
            <AllocationChart alloc={a} />
            {a.warnings.length > 0 && (
              <ul className="list small" style={{ marginTop: 8 }}>
                {a.warnings.map((w) => (
                  <li key={w}>⚠ {w}</li>
                ))}
              </ul>
            )}
          </>
        )}
        <div className="cmd-row" style={{ marginTop: 10 }}>
          {s.status === 'DRAFT' && (
            <button
              type="button"
              disabled={dirty || confirm.pending}
              onClick={() => setAsk('confirm')}
            >
              생산 계획 완료(확정)
            </button>
          )}
          {canEdit && (
            <button
              type="button"
              className="btn-primary"
              disabled={dirty || release.pending}
              onClick={() => setAsk('release')}
            >
              ▶ 생산 시작
            </button>
          )}
          {s.status === 'RELEASED' && (
            <span className="state small">
              ✔ {fmtTime(s.released_at)} 생산 시작 — 「생산오더」와 MES 디스패치 보드에서 진행을 볼
              수 있습니다.
            </span>
          )}
        </div>
      </Card>
      {shortage && (
        <ShortagePanel atp={shortage} busy={release.pending} onForce={() => release.run(true)} />
      )}

      <ConfirmDialog
        open={ask === 'confirm'}
        title="생산 계획을 확정할까요?"
        confirmLabel="확정"
        onCancel={() => setAsk(null)}
        onConfirm={() => {
          confirm.run(undefined);
          setAsk(null);
        }}
      >
        <p>검토를 마친 계획으로 표시합니다. 확정 후에도 편집하면 다시 작성 중으로 돌아갑니다.</p>
      </ConfirmDialog>
      <ConfirmDialog
        open={ask === 'release'}
        title="생산을 시작할까요?"
        confirmLabel="생산 시작"
        onCancel={() => setAsk(null)}
        onConfirm={() => {
          release.run(false);
          setAsk(null);
        }}
      >
        <p>
          계획 줄마다 <strong>생산오더</strong>를 만들고 BOM 자재 가용성(ATP)을 확인 · 예약한 뒤 MES
          로 내려보냅니다. MES 는 배정에 따라 작업지시{' '}
          {a?.cells.reduce((n, c) => n + c.jobs.length, 0) ?? 0}건과 공정을 만들고, 설비가 대기열
          순서로 생산합니다. 자재가 부족하면 릴리스하지 않고 부족 내역을 보여 줍니다.
        </p>
        {need > activeCells && (
          <label className="small" style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
            <input
              type="checkbox"
              checked={matchCells}
              onChange={(e) => setMatchCells(e.target.checked)}
            />
            사용 설비를 {activeCells}대 → {need}대로 늘리기(필요 설비 수)
          </label>
        )}
      </ConfirmDialog>
      <ConfirmDialog
        open={ask === 'delete'}
        title="계획서를 삭제할까요?"
        confirmLabel="삭제"
        danger
        onCancel={() => setAsk(null)}
        onConfirm={() => {
          remove.run(undefined);
          setAsk(null);
          void qc.invalidateQueries({ queryKey: ['erp-schedules'] });
        }}
      >
        <p>{s.name} 을(를) 지웁니다. 되돌릴 수 없습니다.</p>
      </ConfirmDialog>
    </div>
  );
}
