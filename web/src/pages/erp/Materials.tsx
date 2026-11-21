// 자재 소요(MRP) · 구매 발주 · 입고.
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Badge, Card, DataTable, ErrorNote, Field, QueryState } from '../../components/ui';
import { errorMessage, get, post } from '../../lib/api';
import { fmtNum, fmtTime, label } from '../../lib/format';
import { useAction } from '../../lib/hooks';
import { COLORS } from '../../twin/cells';
import type { Schedule } from './Schedules';

interface MrpRow {
  item_code: string;
  item_name: string;
  item_type: string;
  color: string | null;
  required: number;
  on_hand: number;
  on_order: number;
  safety_stock: number;
  projected: number;
  shortage: number;
  suggested_qty: number;
  lead_time_days: number;
  unit_cost: number;
}
interface Po {
  id: number;
  po_no: string;
  item_code: string;
  item_name: string;
  supplier_code: string;
  supplier_name: string;
  qty: number;
  received_qty: number;
  status: string;
  due_date: string | null;
  source: string;
  amount: number;
  created_at: string;
}

export function MaterialsModule() {
  const [sid, setSid] = useState<string>('');
  const schedules = useQuery({
    queryKey: ['erp-schedules'],
    queryFn: () => get<Schedule[]>('/api/erp/schedules'),
  });
  const mrp = useQuery({
    queryKey: ['erp-mrp', sid],
    queryFn: () =>
      get<{ rows: MrpRow[]; shortage_items: number; lot_size: number }>(
        `/api/erp/mrp${sid ? `?schedule_id=${sid}` : ''}`,
      ),
    refetchInterval: 5000,
  });
  const pos = useQuery({
    queryKey: ['erp-pos'],
    queryFn: () => get<Po[]>('/api/erp/purchase-orders'),
    refetchInterval: 5000,
  });
  const fromMrp = useAction(
    () => post('/api/erp/purchase-orders/from-mrp', { schedule_id: sid ? Number(sid) : null }),
    ['erp-pos', 'erp-mrp', 'erp-summary'],
  );
  const receive = useAction(
    (id: number) => post(`/api/erp/purchase-orders/${id}/receive`, {}),
    ['erp-pos', 'erp-mrp', 'erp-inventory', 'erp-summary'],
  );
  const cancel = useAction(
    (id: number) => post(`/api/erp/purchase-orders/${id}/cancel`),
    ['erp-pos', 'erp-mrp'],
  );
  const [manual, setManual] = useState({ item_code: '', qty: 100 });
  const create = useAction(
    (m: typeof manual) => post('/api/erp/purchase-orders', m),
    ['erp-pos', 'erp-mrp'],
  );
  const rows = mrp.data?.rows ?? [];

  return (
    <div className="stack">
      <Card
        title="자재 소요 계획(MRP)"
        actions={
          <div className="form-row" style={{ margin: 0 }}>
            <Field label="기준">
              <select value={sid} onChange={(e) => setSid(e.target.value)}>
                <option value="">진행 중인 모든 계획</option>
                {(schedules.data ?? []).map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.schedule_no} · {s.name}
                  </option>
                ))}
              </select>
            </Field>
            <button
              type="button"
              className="btn-primary btn-sm"
              disabled={fromMrp.pending || !mrp.data?.shortage_items}
              onClick={() => fromMrp.run(undefined)}
            >
              부족분 구매 발주
            </button>
          </div>
        }
      >
        <p className="muted small">
          BOM 전개 총소요 − (현재고 + 발주잔) + 안전재고 = 부족분 · 발주 단위{' '}
          {mrp.data?.lot_size ?? 100}개로 올림
        </p>
        <ErrorNote message={fromMrp.error} />
        <QueryState
          loading={mrp.isLoading}
          error={mrp.isError && !mrp.data ? errorMessage(mrp.error) : null}
          empty={rows.length === 0}
        >
          <DataTable
            rows={rows}
            rowKey={(r) => r.item_code}
            columns={[
              {
                head: '자재',
                cell: (r) => (
                  <>
                    {r.color && (
                      <i className="swatch" style={{ background: COLORS[r.color]?.hex }} />
                    )}{' '}
                    {r.item_code}
                  </>
                ),
              },
              { head: '구분', cell: (r) => label(r.item_type) },
              { head: '총소요', cell: (r) => fmtNum(r.required), num: true },
              { head: '현재고', cell: (r) => fmtNum(r.on_hand), num: true },
              { head: '발주잔', cell: (r) => fmtNum(r.on_order), num: true },
              { head: '안전재고', cell: (r) => fmtNum(r.safety_stock), num: true },
              {
                head: '예상 잔량',
                num: true,
                cell: (r) =>
                  r.projected < 0 ? (
                    <span className="state-error">{fmtNum(r.projected)}</span>
                  ) : (
                    fmtNum(r.projected)
                  ),
              },
              {
                head: '부족',
                num: true,
                cell: (r) =>
                  r.shortage ? (
                    <span className="badge tone-warn">▲ {fmtNum(r.shortage)}</span>
                  ) : (
                    '✔'
                  ),
              },
              { head: '발주 제안', cell: (r) => fmtNum(r.suggested_qty), num: true },
              { head: '리드타임', cell: (r) => `${r.lead_time_days}일` },
            ]}
          />
        </QueryState>
      </Card>

      <Card title="구매 발주">
        <form
          className="form-row"
          onSubmit={(e) => {
            e.preventDefault();
            create.run(manual);
          }}
        >
          <Field label="자재">
            <select
              required
              value={manual.item_code}
              onChange={(e) => setManual({ ...manual, item_code: e.target.value })}
            >
              <option value="">선택</option>
              {rows.map((r) => (
                <option key={r.item_code} value={r.item_code}>
                  {r.item_code} {r.item_name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="수량">
            <input
              type="number"
              min={1}
              style={{ width: 90 }}
              value={manual.qty}
              onChange={(e) => setManual({ ...manual, qty: Number(e.target.value) })}
            />
          </Field>
          <button className="btn-sm" disabled={create.pending}>
            수동 발주
          </button>
        </form>
        <ErrorNote message={create.error ?? receive.error ?? cancel.error} />
        <QueryState
          loading={pos.isLoading}
          error={pos.isError && !pos.data ? errorMessage(pos.error) : null}
          empty={(pos.data ?? []).length === 0}
          emptyText="발주가 없습니다."
        >
          <DataTable
            rows={pos.data ?? []}
            rowKey={(r) => r.id}
            columns={[
              { head: '발주번호', cell: (r) => r.po_no },
              { head: '자재', cell: (r) => r.item_code },
              { head: '공급처', cell: (r) => r.supplier_name },
              { head: '수량', cell: (r) => fmtNum(r.qty), num: true },
              { head: '입고', cell: (r) => fmtNum(r.received_qty), num: true },
              { head: '금액(원)', cell: (r) => fmtNum(r.amount), num: true },
              { head: '납기', cell: (r) => r.due_date ?? '-' },
              { head: '구분', cell: (r) => (r.source === 'MRP' ? 'MRP' : '수동') },
              { head: '상태', cell: (r) => <Badge code={r.status} /> },
              { head: '등록', cell: (r) => fmtTime(r.created_at) },
              {
                head: '',
                cell: (r) =>
                  r.status === 'OPEN' || r.status === 'PARTIAL' ? (
                    <span className="cmd-row">
                      <button
                        type="button"
                        className="btn-sm btn-primary"
                        disabled={receive.pending}
                        onClick={() => receive.run(r.id)}
                      >
                        입고
                      </button>
                      {r.status === 'OPEN' && (
                        <button
                          type="button"
                          className="btn-sm"
                          disabled={cancel.pending}
                          onClick={() => cancel.run(r.id)}
                        >
                          취소
                        </button>
                      )}
                    </span>
                  ) : null,
              },
            ]}
          />
        </QueryState>
      </Card>
    </div>
  );
}
