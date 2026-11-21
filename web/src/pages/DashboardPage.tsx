// 대시보드: 결과(KPI)뿐 아니라 ERP · MES 요구사항, 설비별 가동 상태, 시간축 간트, 다양한 그래프.
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { GanttChart, stateShares, STATE_COLOR, type Timeline } from '../components/GanttChart';
import { Badge, Card, QueryState, ToneBadge } from '../components/ui';
import { errorMessage, get } from '../lib/api';
import { fmtNum, fmtPct, fmtTime, label, parseTs, statusMeta, type Tone } from '../lib/format';
import { COLORS } from '../twin/cells';
import type { ProductInfo } from '../twin/types';

interface CellRow {
  cell_no: number;
  active: boolean;
  state: string;
  error_text: string;
  product: ProductInfo | null;
  counters: { crates_shipped: number; box_count: number; crate_count: number } | null;
  work_order: {
    wo_no: string;
    item_code: string | null;
    target_qty: number;
    good_qty: number;
    progress: number;
  } | null;
  queue: number;
  pdm_level: string;
  oee: { oee: number; availability: number; performance: number; quality: number } | null;
}
interface Summary {
  ts: string;
  cell_count: number;
  line: { state: string; running_cells: number; hw_mode: string; error_text: string };
  kpi: {
    oee: number;
    availability: number;
    performance: number;
    quality: number;
    produced_boxes: number;
    planned_boxes: number;
    defect_rate: number;
    window_hours: number;
  };
  cells: CellRow[];
  hourly: { bucket: string; good: number; defect: number; by_line: Record<string, number> }[];
  work_orders: { waiting: number; running: number; completed: number; aborted: number };
  logistics: {
    crates_shipped: number;
    shipments_pending: number;
    shipments_confirmed: number;
  };
  requirements: {
    open_orders: number;
    backlog_boxes: number;
    due_soon: number;
    late: number;
    shortage_items: number;
    backlog_by_color: Record<string, number>;
    maintenance_open: number;
    waiting_work_orders: number;
    unassigned_work_orders: number;
  };
  schedules: {
    id: number;
    schedule_no: string;
    name: string;
    status: string;
    total: number;
    produced: number;
    progress: number;
    colors: string[];
    cells_used: number | null;
  }[];
  quality_pareto: { code: string; qty: number }[];
  equipment: {
    code: string;
    name: string;
    cell_no: number;
    state: string;
    health: number | null;
    pdm_level: string;
  }[];
  alerts: {
    id: number;
    equipment_code: string;
    level: string;
    message: string;
    created_at: string;
    maintenance_order_no: string | null;
    status: string;
  }[];
}

const ratioTone = (v: number, good: number, warn: number): Tone =>
  v >= good ? 'ok' : v >= warn ? 'warn' : 'bad';
const CELL_HUE = ['#2f6fd6', '#7a4fd1', '#0f8a8a', '#d9822b'];
const DEFECT_KO: Record<string, string> = {
  MISSED_PICK: '미픽 · 통과',
  COLOR_MISMATCH: '색상 불일치',
};

function Kpi(props: { label: string; value: string; sub?: string; ratio?: number; tone?: Tone }) {
  return (
    <Card className="kpi">
      <span className="kpi-label">{props.label}</span>
      <span className="kpi-value">{props.value}</span>
      {props.ratio !== undefined && (
        <div className={`meter tone-${props.tone ?? 'info'}`} aria-hidden="true">
          <span style={{ width: `${Math.max(0, Math.min(1, props.ratio)) * 100}%` }} />
        </div>
      )}
      {props.sub && <span className="kpi-sub">{props.sub}</span>}
    </Card>
  );
}

function Req(props: { label: string; value: string; tone?: Tone; hint?: string }) {
  return (
    <div className={`req ${props.tone ? `tone-${props.tone}` : ''}`} title={props.hint}>
      <span>{props.label}</span>
      <strong>{props.value}</strong>
    </div>
  );
}

/** 이전 형식(정적 데모 백엔드 등)의 응답에도 화면이 깨지지 않도록 빠진 항목을 채웁니다. */
function normalize(raw: Summary): Summary {
  const r = raw as Partial<Summary> & Summary;
  const line = r.line as Summary['line'] & { state?: string };
  return {
    ...r,
    cell_count: r.cell_count ?? 1,
    line: { ...line, running_cells: line.running_cells ?? (line.state === 'RUNNING' ? 1 : 0) },
    cells: r.cells ?? [],
    hourly: (r.hourly ?? []).map((h) => ({ ...h, by_line: h.by_line ?? { line1: h.good } })),
    requirements: r.requirements ?? {
      open_orders: 0,
      backlog_boxes: 0,
      due_soon: 0,
      late: 0,
      shortage_items: 0,
      backlog_by_color: {},
      maintenance_open: 0,
      waiting_work_orders: r.work_orders?.waiting ?? 0,
      unassigned_work_orders: 0,
    },
    schedules: r.schedules ?? [],
    quality_pareto: r.quality_pareto ?? [],
    equipment: (r.equipment ?? []).map((e) => ({ ...e, cell_no: e.cell_no ?? 1 })),
    alerts: r.alerts ?? [],
  };
}

export function DashboardPage() {
  const [hours, setHours] = useState(1);
  const q = useQuery({
    queryKey: ['dashboard'],
    queryFn: () => get<Summary>('/api/dashboard/summary?bucket_min=10'),
    refetchInterval: 2500,
  });
  const tl = useQuery({
    queryKey: ['dashboard-timeline', hours],
    queryFn: () => get<Timeline>(`/api/mes/dispatch/timeline?hours=${hours}`),
    refetchInterval: 5000,
  });
  const d = q.data ? normalize(q.data) : undefined;
  const active = (d?.cells ?? []).filter((c) => c.active);
  const hourly = (d?.hourly ?? []).map((h) => {
    const row: Record<string, number | string> = {
      label: parseTs(h.bucket).toLocaleTimeString('ko-KR', {
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }),
      불량: h.defect,
    };
    for (const c of active) row[`설비 #${c.cell_no}`] = h.by_line[`line${c.cell_no}`] ?? 0;
    return row;
  });
  const oeeRows = active.map((c) => ({
    name: `#${c.cell_no}`,
    가동률: Math.round((c.oee?.availability ?? 0) * 100),
    성능: Math.round((c.oee?.performance ?? 0) * 100),
    품질: Math.round((c.oee?.quality ?? 0) * 100),
    OEE: Math.round((c.oee?.oee ?? 0) * 100),
  }));
  const req = d?.requirements;

  return (
    <div className="stack">
      <div className="page-head">
        <h1>대시보드</h1>
        {d && (
          <ToneBadge tone={d.line.running_cells ? 'ok' : 'idle'} icon="▶">
            가동 {d.line.running_cells}/{d.cell_count}대
          </ToneBadge>
        )}
        {d?.line.error_text && <span className="state-error">⚠ {d.line.error_text}</span>}
        {d && (
          <span className="muted small">
            모드: {d.line.hw_mode === 'sim' ? '시뮬레이션' : '실장비'} · 갱신 {fmtTime(d.ts)}
          </span>
        )}
        {q.isError && d && (
          <span className="conn state-error" role="status">
            ⚠ 연결 끊김 (마지막 값 표시 중)
          </span>
        )}
      </div>
      <QueryState
        loading={q.isLoading}
        error={q.isError && !d ? errorMessage(q.error) : null}
        empty={!d}
      >
        {d && req && (
          <>
            <div className="grid kpis">
              <Kpi
                label="OEE(공장)"
                value={fmtPct(d.kpi.oee)}
                ratio={d.kpi.oee}
                tone={ratioTone(d.kpi.oee, 0.6, 0.4)}
                sub={`최근 ${d.kpi.window_hours}시간 · 설비 ${d.cell_count}대`}
              />
              <Kpi
                label="가동률"
                value={fmtPct(d.kpi.availability)}
                ratio={d.kpi.availability}
                tone={ratioTone(d.kpi.availability, 0.85, 0.6)}
              />
              <Kpi
                label="성능"
                value={fmtPct(d.kpi.performance)}
                ratio={d.kpi.performance}
                tone={ratioTone(d.kpi.performance, 0.8, 0.6)}
              />
              <Kpi
                label="품질(양품률)"
                value={fmtPct(d.kpi.quality)}
                ratio={d.kpi.quality}
                tone={ratioTone(d.kpi.quality, 0.98, 0.95)}
                sub={`불량률 ${fmtPct(d.kpi.defect_rate, 2)}`}
              />
              <Kpi
                label="생산 / 계획(박스)"
                value={`${fmtNum(d.kpi.produced_boxes)} / ${fmtNum(d.kpi.planned_boxes)}`}
                ratio={d.kpi.planned_boxes ? d.kpi.produced_boxes / d.kpi.planned_boxes : 0}
                tone="info"
                sub={`작업지시 대기 ${d.work_orders.waiting} · 진행 ${d.work_orders.running} · 완료 ${d.work_orders.completed}`}
              />
              <Kpi
                label="출고"
                value={`${fmtNum(d.logistics.shipments_confirmed)}건`}
                sub={`적재함 ${fmtNum(d.logistics.crates_shipped)}개 · 대기 ${d.logistics.shipments_pending}`}
              />
            </div>

            <div className="grid cols-2">
              <Card title="ERP · MES 요구사항">
                <div className="req-grid">
                  <Req label="진행 수주" value={`${req.open_orders}건`} />
                  <Req label="수주 잔량" value={`${fmtNum(req.backlog_boxes)}박스`} />
                  <Req
                    label="납기 임박 · 지연"
                    value={`${req.due_soon} · ${req.late}건`}
                    tone={req.late ? 'bad' : req.due_soon ? 'warn' : undefined}
                  />
                  <Req
                    label="자재 부족"
                    value={`${req.shortage_items}품목`}
                    tone={req.shortage_items ? 'warn' : undefined}
                    hint="ERP 자재(MRP)에서 구매 발주"
                  />
                  <Req label="대기 작업지시" value={`${req.waiting_work_orders}건`} />
                  <Req
                    label="미배정 작업지시"
                    value={`${req.unassigned_work_orders}건`}
                    tone={req.unassigned_work_orders ? 'warn' : undefined}
                    hint="MES 디스패치 보드에서 설비 배정"
                  />
                  <Req
                    label="정비 오더(미완료)"
                    value={`${req.maintenance_open}건`}
                    tone={req.maintenance_open ? 'warn' : undefined}
                  />
                </div>
                <h3 style={{ margin: '12px 0 6px' }}>색상별 수주 잔량</h3>
                <div className="hbars">
                  {Object.entries(req.backlog_by_color).map(([c, n]) => (
                    <div key={c} className="hbar">
                      <span>{COLORS[c]?.name ?? c}</span>
                      <div>
                        <i
                          style={{
                            width: `${(n / Math.max(1, ...Object.values(req.backlog_by_color))) * 100}%`,
                            background: COLORS[c]?.hex,
                          }}
                        />
                      </div>
                      <strong>{fmtNum(n)}</strong>
                    </div>
                  ))}
                </div>
              </Card>
              <Card title="생산계획서 진행(최근)">
                {d.schedules.length === 0 ? (
                  <p className="state">계획서가 없습니다 — ERP 「생산계획 · 배정」에서 만드세요.</p>
                ) : (
                  <ul className="list">
                    {d.schedules.map((s) => (
                      <li key={s.id} className="sched-progress">
                        <div>
                          <strong>{s.name}</strong> <Badge code={s.status} />{' '}
                          <span className="muted small">
                            {s.schedule_no} · 설비 {s.cells_used ?? '-'}대
                          </span>
                        </div>
                        <div className="sched-bar">
                          <div className="meter tone-ok">
                            <span style={{ width: `${s.progress * 100}%` }} />
                          </div>
                          <span className="small">
                            {fmtNum(s.produced)} / {fmtNum(s.total)}
                          </span>
                          <span className="sched-swatches">
                            {s.colors.map((h) => (
                              <i key={h} className="swatch" style={{ background: h }} />
                            ))}
                          </span>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </Card>
            </div>

            <Card title="설비별 상태">
              <div className="cell-cards">
                {d.cells.map((c) => (
                  <div key={c.cell_no} className={c.active ? 'cell-card' : 'cell-card off'}>
                    <header>
                      <strong>설비 #{c.cell_no}</strong>
                      {c.active ? (
                        <Badge code={c.state} />
                      ) : (
                        <ToneBadge tone="idle" icon="⏻">
                          사용 안 함
                        </ToneBadge>
                      )}
                      {c.pdm_level !== 'NORMAL' && <Badge code={c.pdm_level} />}
                    </header>
                    {c.active && (
                      <>
                        <div className="small">
                          {c.product ? (
                            <>
                              <i className="swatch" style={{ background: c.product.hex }} />{' '}
                              {c.product.item_code}
                            </>
                          ) : (
                            <span className="muted">품목 없음</span>
                          )}
                        </div>
                        {c.work_order ? (
                          <>
                            <div className="small">
                              {c.work_order.wo_no} · {c.work_order.good_qty}/
                              {c.work_order.target_qty}박스
                            </div>
                            <div className="meter tone-ok" aria-hidden="true">
                              <span style={{ width: `${c.work_order.progress * 100}%` }} />
                            </div>
                          </>
                        ) : (
                          <div className="muted small">진행 중 작업지시 없음</div>
                        )}
                        <div className="muted small">
                          대기 {c.queue}건 · OEE {fmtPct(c.oee?.oee ?? 0)} · 출고 적재함{' '}
                          {c.counters?.crates_shipped ?? 0}
                        </div>
                        {c.error_text && <div className="state-error small">⚠ {c.error_text}</div>}
                      </>
                    )}
                  </div>
                ))}
              </div>
            </Card>

            <Card
              title="설비 가동 간트 차트"
              actions={
                <div className="seg" role="radiogroup" aria-label="기간">
                  {[0.5, 1, 4, 8].map((h) => (
                    <button
                      key={h}
                      type="button"
                      aria-pressed={hours === h}
                      onClick={() => setHours(h)}
                    >
                      {h < 1 ? `${h * 60}분` : `${h}시간`}
                    </button>
                  ))}
                </div>
              }
            >
              {tl.data ? (
                <>
                  <GanttChart data={tl.data} activeCells={active.map((c) => c.cell_no)} />
                  <div className="share-row">
                    {tl.data.cells
                      .filter((c) => active.some((a) => a.cell_no === c.cell_no))
                      .map((c) => {
                        const sh = stateShares(c, tl.data!.since, tl.data!.now);
                        return (
                          <div key={c.cell_no} className="share">
                            <span className="small">#{c.cell_no}</span>
                            <div className="share-bar" aria-label={`설비 #${c.cell_no} 상태 비율`}>
                              {Object.entries(sh).map(([k, v]) => (
                                <i
                                  key={k}
                                  style={{ width: `${v * 100}%`, background: STATE_COLOR[k] }}
                                  title={`${statusMeta(k).label} ${fmtPct(v)}`}
                                />
                              ))}
                            </div>
                            <span className="small muted">가동 {fmtPct(sh.RUNNING ?? 0, 0)}</span>
                          </div>
                        );
                      })}
                  </div>
                </>
              ) : (
                <p className="state">{tl.isError ? '⚠ 연결 끊김' : '불러오는 중…'}</p>
              )}
            </Card>

            <div className="grid cols-2">
              <Card title="시간대별 생산량(10분, 설비별 박스)">
                <div style={{ height: 240 }}>
                  <ResponsiveContainer>
                    <BarChart data={hourly}>
                      <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                      <XAxis dataKey="label" tick={{ fontSize: 11 }} />
                      <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                      <Tooltip />
                      <Legend />
                      {active.map((c, i) => (
                        <Bar
                          key={c.cell_no}
                          dataKey={`설비 #${c.cell_no}`}
                          stackId="good"
                          fill={c.product?.hex ?? CELL_HUE[i % 4]}
                          stroke="rgba(0,0,0,.25)"
                        />
                      ))}
                      <Bar dataKey="불량" fill="var(--bad)" />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </Card>
              <Card title="설비별 OEE (가동률 · 성능 · 품질, %)">
                <div style={{ height: 240 }}>
                  <ResponsiveContainer>
                    <BarChart data={oeeRows}>
                      <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                      <XAxis dataKey="name" />
                      <YAxis domain={[0, 100]} tick={{ fontSize: 11 }} />
                      <Tooltip />
                      <Legend />
                      <Bar dataKey="가동률" fill="#2f6fd6" />
                      <Bar dataKey="성능" fill="#7a4fd1" />
                      <Bar dataKey="품질" fill="#2fae5b" />
                      <Bar dataKey="OEE" fill="#d9822b" />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </Card>
            </div>

            <div className="grid cols-3">
              <Card title="불량 유형(파레토)">
                {d.quality_pareto.length === 0 ? (
                  <p className="state">불량 기록 없음</p>
                ) : (
                  <div className="hbars">
                    {d.quality_pareto.map((p) => (
                      <div key={p.code} className="hbar">
                        <span>{DEFECT_KO[p.code] ?? p.code}</span>
                        <div>
                          <i
                            style={{
                              width: `${(p.qty / d.quality_pareto[0]!.qty) * 100}%`,
                              background: 'var(--bad)',
                            }}
                          />
                        </div>
                        <strong>{fmtNum(p.qty)}</strong>
                      </div>
                    ))}
                  </div>
                )}
              </Card>
              <Card title="설비 건강도(예지보전)">
                <ul className="list">
                  {d.equipment
                    .filter((e) => e.health !== null)
                    .map((e) => (
                      <li key={e.code}>
                        <span className="grow small">{e.name}</span>
                        <div
                          className={`meter tone-${ratioTone(e.health ?? 1, 0.8, 0.6)}`}
                          style={{ width: 90 }}
                          aria-hidden="true"
                        >
                          <span style={{ width: `${(e.health ?? 1) * 100}%` }} />
                        </div>
                        <Badge code={e.pdm_level} />
                      </li>
                    ))}
                </ul>
              </Card>
              <Card title="예지보전 알람">
                {d.alerts.length === 0 ? (
                  <p className="state">✔ 열린 알람 없음</p>
                ) : (
                  <ul className="list">
                    {d.alerts.map((a) => (
                      <li key={a.id}>
                        <Badge code={a.level} />
                        <span className="grow small">{a.message}</span>
                        <span className="muted small">
                          {a.maintenance_order_no ?? label(a.status)}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </Card>
            </div>
          </>
        )}
      </QueryState>
    </div>
  );
}
