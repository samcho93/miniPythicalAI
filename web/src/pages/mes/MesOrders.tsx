// MES 생산오더 수신함: ERP 가 릴리스한 생산오더 → 작업지시(설비 · 순서) → 공정 진행 → 검사 LOT · 실적 확인.
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Badge, Card, QueryState } from '../../components/ui';
import { errorMessage, get } from '../../lib/api';
import { fmtTime } from '../../lib/format';
import { colorHex } from '../../twin/cells';

interface Op {
  op_no: number;
  name: string;
  work_center: string | null;
  std_time_s: number;
  status: string;
  qty_done: number;
  planned_s: number;
}
interface Insp {
  insp_no: string;
  lot_no: string;
  plan_code: string | null;
  decision: string;
  results: { code: string; name: string; value: number | null; ok: boolean; unit?: string }[];
  created_at: string;
  wo_no?: string;
}
interface Wo {
  wo_no: string;
  status: string;
  cell_no: number | null;
  seq: number;
  target_qty: number;
  good_qty: number;
  routing_code: string | null;
  components: { item_code: string; qty_per: number }[];
  planned_start: string | null;
  planned_end: string | null;
  operations: Op[];
  inspections: Insp[];
}
interface MesPro {
  pro_no: string;
  item_code: string;
  color: string | null;
  status: string;
  qty: number;
  good_qty: number;
  work_orders: Wo[];
}

function OpBar({ op, target }: { op: Op; target: number }) {
  const pct = target ? Math.min(100, (op.qty_done / target) * 100) : 0;
  return (
    <div className={`op-step op-${op.status.toLowerCase()}`}>
      <div className="op-head">
        <strong>{op.op_no}</strong> {op.name}
      </div>
      <div className="mini-bar">
        <i style={{ width: `${pct}%` }} />
      </div>
      <div className="muted small">
        {op.work_center ?? '-'} · {op.qty_done}/{target} · 표준 {Math.round(op.planned_s / 60)}분
      </div>
    </div>
  );
}

export function MesOrdersModule() {
  const q = useQuery({
    queryKey: ['mes-pros'],
    queryFn: () => get<MesPro[]>('/api/mes/production-orders'),
    refetchInterval: 4000,
  });
  const insp = useQuery({
    queryKey: ['mes-insp'],
    queryFn: () => get<Insp[]>('/api/mes/production-orders/inspection-lots?limit=30'),
    refetchInterval: 5000,
  });
  const [open, setOpen] = useState<string | null>(null);
  const rows = q.data ?? [];
  return (
    <>
      <Card title="ERP 생산오더 수신 · 작업지시 · 공정 진행">
        <p className="muted small">
          ERP 가 릴리스한 생산오더를 받아(다운로드) 설비 배정안대로 작업지시를 만들고, 라우팅
          공정(투입 → 비전 → 픽 · 포장 → 적재 → 출하 검사)을 전개합니다. 적재함이 출고될 때마다 공정
          수량이 늘고, 검사 LOT 판정과 함께 실적(자재 출고 · 완제품 입고)을 ERP 로 확인합니다.
        </p>
        <QueryState
          loading={q.isLoading}
          error={q.isError ? errorMessage(q.error) : null}
          empty={rows.length === 0}
          emptyText="받은 생산오더가 없습니다. ERP 생산계획서에서 「생산 시작」을 하세요."
        >
          <div className="stack">
            {rows.map((p) => (
              <div key={p.pro_no} className="pro-card">
                <button
                  type="button"
                  className="pro-card-head"
                  aria-expanded={open === p.pro_no}
                  onClick={() => setOpen(open === p.pro_no ? null : p.pro_no)}
                >
                  <span className="swatch" style={{ background: colorHex(p.color) }} />
                  <strong>{p.pro_no}</strong> {p.item_code} <Badge code={p.status} />
                  <span className="grow" />
                  {p.good_qty}/{p.qty}박스 · 작업지시 {p.work_orders.length}건{' '}
                  {open === p.pro_no ? '▲' : '▼'}
                </button>
                {open === p.pro_no &&
                  p.work_orders.map((w) => (
                    <div key={w.wo_no} className="wo-block">
                      <p className="small">
                        <strong>{w.wo_no}</strong> <Badge code={w.status} /> · 설비 #
                        {w.cell_no ?? '-'} · 순서 {w.seq} · {w.good_qty}/{w.target_qty}박스 · 라우팅{' '}
                        {w.routing_code ?? '-'} · 계획{' '}
                        {w.planned_start ? fmtTime(w.planned_start) : '-'}~
                        {w.planned_end ? fmtTime(w.planned_end) : '-'}
                      </p>
                      <div className="op-row">
                        {w.operations.map((o) => (
                          <OpBar key={o.op_no} op={o} target={w.target_qty} />
                        ))}
                      </div>
                      <p className="small muted">
                        자재 소요(박스당):{' '}
                        {w.components.map((c) => `${c.item_code} ×${c.qty_per}`).join(', ') || '-'}{' '}
                        · 검사 LOT {w.inspections.length}건 (불합격{' '}
                        {w.inspections.filter((i) => i.decision === 'REJECT').length})
                      </p>
                    </div>
                  ))}
              </div>
            ))}
          </div>
        </QueryState>
      </Card>
      <Card title="검사 LOT(적재함 출하 검사)">
        <QueryState
          loading={insp.isLoading}
          error={insp.isError ? errorMessage(insp.error) : null}
          empty={(insp.data?.length ?? 0) === 0}
          emptyText="검사 LOT 이 아직 없습니다."
        >
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>검사 번호</th>
                  <th>시각</th>
                  <th>작업지시</th>
                  <th>적재함 LOT</th>
                  <th>판정</th>
                  <th>측정</th>
                </tr>
              </thead>
              <tbody>
                {(insp.data ?? []).map((i) => (
                  <tr key={i.insp_no}>
                    <td>{i.insp_no}</td>
                    <td>{fmtTime(i.created_at)}</td>
                    <td>{i.wo_no}</td>
                    <td className="small">{i.lot_no}</td>
                    <td>
                      <Badge code={i.decision} />
                    </td>
                    <td className="small">
                      {i.results
                        .map(
                          (r) =>
                            `${r.ok ? '✔' : '✖'} ${r.name} ${r.value ?? '-'}${r.unit === 'ratio' ? '' : ''}`,
                        )
                        .join(' · ')}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </QueryState>
      </Card>
    </>
  );
}
