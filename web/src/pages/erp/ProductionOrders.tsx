// ERP 생산오더: 계획 → 생산오더 → 자재 가용성(ATP) · 예약 → 릴리스(MES) → 실적 확인(GI · GR) → TECO · 마감.
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Badge, Card, ErrorNote, QueryState, ToneBadge } from '../../components/ui';
import { ApiError, errorMessage, get, post } from '../../lib/api';
import { fmtNum, fmtTime } from '../../lib/format';
import { useAction } from '../../lib/hooks';
import { colorHex } from '../../twin/cells';

export interface AtpRow {
  item_code: string;
  item_name: string;
  required: number;
  on_hand: number;
  reserved_other: number;
  available: number;
  on_order: number;
  shortage: number;
}
export interface Atp {
  ok: boolean;
  rows: AtpRow[];
  checked_at: string;
}
interface Pro {
  pro_no: string;
  status: string;
  item_code: string;
  item_name: string;
  color: string | null;
  qty: number;
  confirmed_qty: number;
  scrap_qty: number;
  progress: number;
  due_date: string | null;
  priority: number;
  plan_no: string | null;
  order_no: string | null;
  components: { item_code: string; qty_per: number; required: number; issued: number }[];
  atp: Atp | null;
  work_order_nos: string[];
  released_at: string | null;
  teco_at: string | null;
  confirmations?: {
    conf_no: string;
    wo_no: string;
    lot_no: string;
    yield_qty: number;
    scrap_qty: number;
    inspection: string | null;
    movements: { item_code: string; movement: string; qty: number }[];
    created_at: string;
  }[];
}

/** 자재 부족(409 MATERIAL_SHORTAGE) 응답이면 ATP 를 꺼냅니다. */
export function shortageOf(err: unknown): Atp | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  const body = err.body as { detail?: { code?: string; atp?: Atp } } | null;
  return body?.detail?.code === 'MATERIAL_SHORTAGE' ? (body.detail.atp ?? null) : null;
}

export function AtpTable({ atp }: { atp: Atp }) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>자재</th>
            <th className="num">소요</th>
            <th className="num">현재고</th>
            <th className="num">다른 오더 예약</th>
            <th className="num">가용</th>
            <th className="num">발주잔</th>
            <th className="num">부족</th>
          </tr>
        </thead>
        <tbody>
          {atp.rows.map((r) => (
            <tr key={r.item_code} className={r.shortage > 0 ? 'row-bad' : undefined}>
              <td>
                {r.item_code} <span className="muted small">{r.item_name}</span>
              </td>
              <td className="num">{fmtNum(r.required)}</td>
              <td className="num">{fmtNum(r.on_hand)}</td>
              <td className="num">{fmtNum(r.reserved_other)}</td>
              <td className="num">{fmtNum(r.available)}</td>
              <td className="num">{fmtNum(r.on_order)}</td>
              <td className="num">
                {r.shortage > 0 ? (
                  <ToneBadge tone="bad" icon="✖">
                    {fmtNum(r.shortage)}
                  </ToneBadge>
                ) : (
                  '✔'
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** 부족분 구매 발주(로트 100 단위 올림) — 입고는 자재 · 구매에서. */
export function ShortagePanel(props: { atp: Atp; onForce: () => void; busy?: boolean }) {
  const [msg, setMsg] = useState<string | null>(null);
  const buy = useAction(
    async () => {
      const short = props.atp.rows.filter((r) => r.shortage > r.on_order);
      for (const r of short)
        await post('/api/erp/purchase-orders', {
          item_code: r.item_code,
          qty: Math.ceil((r.shortage - r.on_order) / 100) * 100,
        });
      return short.length;
    },
    ['erp-purchase-orders', 'erp-mrp'],
    (n) =>
      setMsg(
        `구매 발주 ${n}건을 만들었습니다. 「자재(MRP) · 구매」에서 입고 처리한 뒤 다시 릴리스하세요.`,
      ),
  );
  return (
    <Card
      title={
        <ToneBadge tone="bad" icon="✖">
          자재 가용성 부족 — 릴리스 보류
        </ToneBadge>
      }
      className="card-alert"
    >
      <AtpTable atp={props.atp} />
      <div className="cmd-row" style={{ marginTop: 8 }}>
        <button
          type="button"
          className="btn-primary"
          disabled={buy.pending}
          onClick={() => buy.run(undefined)}
        >
          부족분 구매 발주
        </button>
        <button
          type="button"
          className="btn-danger"
          disabled={props.busy}
          onClick={() => {
            if (
              window.confirm('자재가 부족한 채로 릴리스할까요? (감사 기록, 생산 중 자재 부족 위험)')
            )
              props.onForce();
          }}
        >
          부족해도 릴리스
        </button>
      </div>
      {msg && <p className="small">{msg}</p>}
      <ErrorNote message={buy.error} />
    </Card>
  );
}

function ProDetail({ pro_no }: { pro_no: string }) {
  const q = useQuery({
    queryKey: ['erp-pro', pro_no],
    queryFn: () => get<Pro>(`/api/erp/production-orders/${pro_no}`),
    refetchInterval: 4000,
  });
  const [atp, setAtp] = useState<Atp | null>(null);
  const [short, setShort] = useState<Atp | null>(null);
  const check = useAction(() => get<Atp>(`/api/erp/production-orders/${pro_no}/atp`), [], setAtp);
  const release = useAction(
    (allow: boolean) =>
      post(`/api/erp/production-orders/${pro_no}/release`, { allow_shortage: allow }),
    ['erp-pros', 'erp-pro', 'mes-work-orders'],
    () => setShort(null),
  );
  const act = useAction(
    (what: 'teco' | 'close') => post(`/api/erp/production-orders/${pro_no}/${what}`),
    ['erp-pros', 'erp-pro'],
  );
  const p = q.data;
  const shortage = short ?? null;
  return (
    <QueryState loading={q.isLoading} error={q.isError ? errorMessage(q.error) : null}>
      {p && (
        <>
          <Card
            title={
              <>
                {p.pro_no} <Badge code={p.status} />
              </>
            }
            actions={
              <div className="cmd-row">
                <button type="button" className="btn-sm" onClick={() => check.run(undefined)}>
                  자재 가용성 확인
                </button>
                {p.status === 'CREATED' && (
                  <button
                    type="button"
                    className="btn-primary"
                    disabled={release.pending}
                    onClick={async () => {
                      try {
                        await post(`/api/erp/production-orders/${pro_no}/release`, {
                          allow_shortage: false,
                        });
                        void q.refetch();
                      } catch (e) {
                        const s = shortageOf(e);
                        if (s) setShort(s);
                        else window.alert(errorMessage(e));
                      }
                    }}
                  >
                    릴리스(MES 로)
                  </button>
                )}
                {(p.status === 'RELEASED' || p.status === 'IN_PROCESS') && (
                  <button type="button" className="btn-sm" onClick={() => act.run('teco')}>
                    TECO(기술적 완료)
                  </button>
                )}
                {p.status === 'TECO' && (
                  <button type="button" className="btn-sm" onClick={() => act.run('close')}>
                    마감
                  </button>
                )}
              </div>
            }
          >
            <p className="small">
              <span className="swatch" style={{ background: colorHex(p.color) }} />{' '}
              <strong>{p.item_code}</strong> {p.item_name} · 목표 {p.qty}박스 · 확인{' '}
              {p.confirmed_qty} · 불합격 {p.scrap_qty} · 납기 {p.due_date ?? '-'} · 수주{' '}
              {p.order_no ?? '-'} · 계획 {p.plan_no ?? '-'}
            </p>
            <p className="small muted">
              MES 작업지시: {p.work_order_nos.join(', ') || '-'} · 릴리스{' '}
              {p.released_at ? fmtTime(p.released_at) : '-'} · TECO{' '}
              {p.teco_at ? fmtTime(p.teco_at) : '-'}
            </p>
            <h3 className="small">자재(BOM 스냅샷 · 예약 · 출고)</h3>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>자재</th>
                    <th className="num">단위당</th>
                    <th className="num">소요</th>
                    <th className="num">출고(GI)</th>
                    <th className="num">남은 예약</th>
                  </tr>
                </thead>
                <tbody>
                  {p.components.map((c) => (
                    <tr key={c.item_code}>
                      <td>{c.item_code}</td>
                      <td className="num">{c.qty_per}</td>
                      <td className="num">{fmtNum(c.required)}</td>
                      <td className="num">{fmtNum(c.issued)}</td>
                      <td className="num">
                        {['RELEASED', 'IN_PROCESS'].includes(p.status)
                          ? fmtNum(Math.max(0, c.required - c.issued))
                          : '-'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <ErrorNote message={check.error ?? release.error ?? act.error} />
          </Card>
          {shortage && <ShortagePanel atp={shortage} onForce={() => release.run(true)} />}
          {atp && !shortage && (
            <Card title={`자재 가용성(ATP) · ${fmtTime(atp.checked_at)}`}>
              <AtpTable atp={atp} />
            </Card>
          )}
          <Card title="실적 확인(MES → ERP) · 자재 이동">
            {(p.confirmations ?? []).length === 0 ? (
              <p className="state small">아직 실적 확인이 없습니다.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>확인 번호</th>
                      <th>시각</th>
                      <th>작업지시</th>
                      <th>적재함 LOT</th>
                      <th>검사</th>
                      <th className="num">입고(GR)</th>
                      <th>자재 출고(GI)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {p.confirmations!.map((c) => (
                      <tr key={c.conf_no}>
                        <td>{c.conf_no}</td>
                        <td>{fmtTime(c.created_at)}</td>
                        <td>{c.wo_no}</td>
                        <td className="small">{c.lot_no}</td>
                        <td>{c.inspection ? <Badge code={c.inspection} /> : '-'}</td>
                        <td className="num">{c.yield_qty}</td>
                        <td className="small">
                          {c.movements
                            .filter((m) => m.movement !== 'GR')
                            .map((m) => `${m.item_code} ${fmtNum(m.qty)}`)
                            .join(', ')}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </>
      )}
    </QueryState>
  );
}

export function ProductionOrdersModule() {
  const q = useQuery({
    queryKey: ['erp-pros'],
    queryFn: () => get<Pro[]>('/api/erp/production-orders'),
    refetchInterval: 4000,
  });
  const res = useQuery({
    queryKey: ['erp-reservations'],
    queryFn: () =>
      get<{ item_code: string; on_hand: number; reserved: number; available: number }[]>(
        '/api/erp/production-orders/reservations',
      ),
    refetchInterval: 5000,
  });
  const [sel, setSel] = useState<string | null>(null);
  const rows = q.data ?? [];
  const current = sel ?? rows[0]?.pro_no ?? null;
  return (
    <div className="pro-layout">
      <div>
        <Card title="생산오더">
          <p className="muted small">
            생산계획서를 「생산 시작」하면 계획 줄마다 생산오더가 생기고, 자재 가용성을 확인 ·
            예약한 뒤 MES 로 내려갑니다. MES 가 적재함마다 실적을 확인하면 자재 출고 · 완제품 입고가
            이 오더로 기록되고, 목표를 채우면 TECO 가 됩니다.
          </p>
          <QueryState
            loading={q.isLoading}
            error={q.isError ? errorMessage(q.error) : null}
            empty={rows.length === 0}
            emptyText="생산오더가 없습니다. 생산계획서에서 「생산 시작」을 하면 만들어집니다."
          >
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>오더</th>
                    <th>상태</th>
                    <th>품목</th>
                    <th className="num">진척</th>
                    <th>납기</th>
                    <th>수주</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((p) => (
                    <tr
                      key={p.pro_no}
                      className={p.pro_no === current ? 'row-selected' : undefined}
                      onClick={() => setSel(p.pro_no)}
                      style={{ cursor: 'pointer' }}
                    >
                      <td>{p.pro_no}</td>
                      <td>
                        <Badge code={p.status} />
                      </td>
                      <td>
                        <span className="swatch" style={{ background: colorHex(p.color) }} />{' '}
                        {p.item_code}
                      </td>
                      <td className="num">
                        {p.confirmed_qty}/{p.qty}
                        <span className="mini-bar">
                          <i style={{ width: `${Math.min(100, p.progress * 100)}%` }} />
                        </span>
                      </td>
                      <td>{p.due_date ?? '-'}</td>
                      <td className="small">{p.order_no ?? '-'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </QueryState>
        </Card>
        <Card title="자재 예약(릴리스된 오더의 남은 소요)">
          {(res.data ?? []).length === 0 ? (
            <p className="state small">예약 없음</p>
          ) : (
            <ul className="list">
              {res.data!.map((r) => (
                <li key={r.item_code}>
                  <span className="grow small">
                    {r.item_code} · 현재고 {fmtNum(r.on_hand)} · 예약 {fmtNum(r.reserved)} · 가용{' '}
                    {r.available < 0 ? (
                      <ToneBadge tone="bad" icon="✖">
                        {fmtNum(r.available)}
                      </ToneBadge>
                    ) : (
                      fmtNum(r.available)
                    )}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
      <div>{current && <ProDetail key={current} pro_no={current} />}</div>
    </div>
  );
}
