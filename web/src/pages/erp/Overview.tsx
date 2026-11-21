// ERP 개요: 수주 잔량 · 납기 · 재고 금액 · 자재 부족 · 오늘 계획 · 색상별 잔량.
import { useQuery } from '@tanstack/react-query';
import { Badge, Card, QueryState } from '../../components/ui';
import { errorMessage, get } from '../../lib/api';
import { fmtNum } from '../../lib/format';
import { COLORS } from '../../twin/cells';

interface ErpSummary {
  open_orders: number;
  backlog_boxes: number;
  due_soon: number;
  late: number;
  stock_value: number;
  shortage_items: number;
  shortages: { item_code: string; item_name: string; shortage: number; suggested_qty: number }[];
  schedules_today: { id: number; schedule_no: string; name: string; status: string }[];
  shipped_today_boxes: number;
  backlog_by_color: Record<string, number>;
  open_purchase_orders: number;
}

export function Kpi(props: { label: string; value: string; sub?: string; tone?: string }) {
  return (
    <div className={`kpi ${props.tone ? `tone-${props.tone}` : ''}`}>
      <span className="kpi-label">{props.label}</span>
      <strong className="kpi-value">{props.value}</strong>
      {props.sub && <span className="kpi-sub">{props.sub}</span>}
    </div>
  );
}

export function ErpOverview({ go }: { go: (m: string) => void }) {
  const q = useQuery({
    queryKey: ['erp-summary'],
    queryFn: () => get<ErpSummary>('/api/erp/summary'),
    refetchInterval: 5000,
  });
  const s = q.data;
  const maxColor = Math.max(1, ...Object.values(s?.backlog_by_color ?? {}));
  return (
    <QueryState loading={q.isLoading} error={q.isError && !q.data ? errorMessage(q.error) : null}>
      {s && (
        <div className="stack">
          <div className="kpi-row">
            <Kpi label="진행 중 수주" value={`${fmtNum(s.open_orders)}건`} />
            <Kpi label="수주 잔량" value={`${fmtNum(s.backlog_boxes)}박스`} />
            <Kpi
              label="납기 임박(2일)"
              value={`${s.due_soon}건`}
              sub={s.late ? `지연 ${s.late}건` : '지연 없음'}
              tone={s.late ? 'bad' : s.due_soon ? 'warn' : undefined}
            />
            <Kpi label="재고 금액" value={`${fmtNum(s.stock_value)}원`} />
            <Kpi
              label="자재 부족 품목"
              value={`${s.shortage_items}개`}
              sub={`구매 진행 ${s.open_purchase_orders}건`}
              tone={s.shortage_items ? 'warn' : undefined}
            />
            <Kpi label="오늘 출고" value={`${fmtNum(s.shipped_today_boxes)}박스`} />
          </div>
          <div className="grid cols-2">
            <Card
              title="색상별 수주 잔량"
              actions={
                <button type="button" className="btn-sm" onClick={() => go('orders')}>
                  수주 보기 →
                </button>
              }
            >
              {Object.keys(s.backlog_by_color).length === 0 ? (
                <p className="state">잔량 없음</p>
              ) : (
                <div className="hbars">
                  {Object.entries(s.backlog_by_color).map(([c, n]) => (
                    <div key={c} className="hbar">
                      <span>{COLORS[c]?.name ?? c}</span>
                      <div>
                        <i
                          style={{ width: `${(n / maxColor) * 100}%`, background: COLORS[c]?.hex }}
                        />
                      </div>
                      <strong>{fmtNum(n)}</strong>
                    </div>
                  ))}
                </div>
              )}
            </Card>
            <Card
              title="오늘의 생산계획서"
              actions={
                <button type="button" className="btn-sm" onClick={() => go('plans')}>
                  계획 관리 →
                </button>
              }
            >
              {s.schedules_today.length === 0 ? (
                <p className="state">오늘 계획서가 없습니다. 「생산계획」에서 만드세요.</p>
              ) : (
                <ul className="list">
                  {s.schedules_today.map((x) => (
                    <li key={x.id}>
                      <Badge code={x.status} />
                      <span className="grow">
                        {x.schedule_no} · {x.name}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>
          <Card
            title="자재 부족(MRP)"
            actions={
              <button type="button" className="btn-sm" onClick={() => go('materials')}>
                자재 · 구매 →
              </button>
            }
          >
            {s.shortages.length === 0 ? (
              <p className="state">✔ 부족한 자재가 없습니다.</p>
            ) : (
              <ul className="list">
                {s.shortages.map((r) => (
                  <li key={r.item_code}>
                    <span className="badge tone-warn">▲ 부족 {fmtNum(r.shortage)}</span>
                    <span className="grow">
                      {r.item_code} {r.item_name}
                    </span>
                    <span className="muted small">발주 제안 {fmtNum(r.suggested_qty)}</span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}
    </QueryState>
  );
}
