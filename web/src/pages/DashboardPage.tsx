import { useQuery } from '@tanstack/react-query';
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
import { Badge, Card, QueryState } from '../components/ui';
import { errorMessage, get } from '../lib/api';
import { fmtNum, fmtPct, fmtTime, parseTs, type Tone } from '../lib/format';

interface Summary {
  ts: string;
  line: { state: string; hw_mode: string; error_text: string };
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
  hourly: { bucket: string; good: number; defect: number }[];
  work_orders: { waiting: number; running: number; completed: number; aborted: number };
  logistics: {
    box_count: number;
    box_capacity: number;
    crate_count: number;
    crate_capacity: number;
    crates_shipped: number;
    shipments_pending: number;
    shipments_confirmed: number;
  };
  equipment: { code: string; name: string; state: string; health: number; pdm_level: string }[];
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

function Fill(props: { label: string; count: number; capacity: number }) {
  const ratio = props.capacity > 0 ? props.count / props.capacity : 0;
  return (
    <div>
      <div className="kv">
        <dt>{props.label}</dt>
        <dd>
          {props.count} / {props.capacity}
        </dd>
      </div>
      <div className={`meter tone-${ratio >= 1 ? 'warn' : 'ok'}`} aria-hidden="true">
        <span style={{ width: `${Math.min(1, ratio) * 100}%` }} />
      </div>
    </div>
  );
}

export function DashboardPage() {
  const q = useQuery({
    queryKey: ['dashboard'],
    queryFn: () => get<Summary>('/api/dashboard/summary'),
    refetchInterval: 2500,
  });
  const d = q.data;
  const hourly = (d?.hourly ?? []).map((h) => ({
    ...h,
    label: parseTs(h.bucket).toLocaleTimeString('ko-KR', {
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }),
  }));

  return (
    <div className="stack">
      <div className="page-head">
        <h1>대시보드</h1>
        {d && <Badge code={d.line.state} />}
        {d?.line.error_text && <span className="state-error">{d.line.error_text}</span>}
        {d && (
          <span className="muted small">
            모드: {d.line.hw_mode === 'sim' ? '시뮬레이션' : '실장비'}
          </span>
        )}
        {d && <span className="muted small">갱신 {fmtTime(d.ts)}</span>}
        {q.isError && d && (
          <span className="conn state-error" role="status">
            ⚠ 연결 끊김 (마지막 값 표시 중)
          </span>
        )}
      </div>

      <QueryState loading={q.isLoading} error={!d && q.isError ? errorMessage(q.error) : null}>
        {d && (
          <>
            <div className="grid kpis">
              <Kpi
                label="OEE (종합설비효율)"
                value={fmtPct(d.kpi.oee)}
                ratio={d.kpi.oee}
                tone={ratioTone(d.kpi.oee, 0.75, 0.5)}
                sub={`최근 ${d.kpi.window_hours}시간`}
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
                label="품질"
                value={fmtPct(d.kpi.quality)}
                ratio={d.kpi.quality}
                tone={ratioTone(d.kpi.quality, 0.97, 0.9)}
              />
              <Kpi
                label="생산량 / 계획 (박스)"
                value={`${fmtNum(d.kpi.produced_boxes)} / ${fmtNum(d.kpi.planned_boxes)}`}
                ratio={d.kpi.planned_boxes > 0 ? d.kpi.produced_boxes / d.kpi.planned_boxes : 0}
              />
              <Kpi
                label="불량률"
                value={fmtPct(d.kpi.defect_rate)}
                ratio={d.kpi.defect_rate}
                tone={d.kpi.defect_rate <= 0.03 ? 'ok' : d.kpi.defect_rate <= 0.1 ? 'warn' : 'bad'}
              />
            </div>

            <div className="grid cols-2">
              <Card title="구간별 생산량">
                {hourly.length === 0 ? (
                  <p className="state">데이터 없음</p>
                ) : (
                  <div style={{ height: 240 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={hourly}>
                        <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                        <XAxis dataKey="label" stroke="var(--muted)" fontSize={12} />
                        <YAxis stroke="var(--muted)" fontSize={12} allowDecimals={false} />
                        <Tooltip
                          contentStyle={{
                            background: 'var(--panel)',
                            border: '1px solid var(--border)',
                          }}
                        />
                        <Legend />
                        <Bar dataKey="good" name="양품(박스)" fill="#2f9e5b" />
                        <Bar dataKey="defect" name="불량(공작물)" fill="#e5484d" />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </Card>

              <Card title="박스 · 적재함 · 출고">
                <div className="stack">
                  <Fill
                    label="포장박스 내 공작물"
                    count={d.logistics.box_count}
                    capacity={d.logistics.box_capacity}
                  />
                  <Fill
                    label="적재함 내 박스"
                    count={d.logistics.crate_count}
                    capacity={d.logistics.crate_capacity}
                  />
                  <dl className="kv">
                    <dt>출고된 적재함</dt>
                    <dd>{fmtNum(d.logistics.crates_shipped)}</dd>
                    <dt>출고 확정</dt>
                    <dd>{fmtNum(d.logistics.shipments_confirmed)}</dd>
                    <dt>출고 대기</dt>
                    <dd>{fmtNum(d.logistics.shipments_pending)}</dd>
                    <dt>작업오더 (대기 / 진행 / 완료 / 중단)</dt>
                    <dd>
                      {d.work_orders.waiting} / {d.work_orders.running} / {d.work_orders.completed}{' '}
                      / {d.work_orders.aborted}
                    </dd>
                  </dl>
                </div>
              </Card>

              <Card title="설비 건강도">
                {d.equipment.length === 0 ? (
                  <p className="state">데이터 없음</p>
                ) : (
                  <ul className="list">
                    {d.equipment.map((e) => (
                      <li key={e.code}>
                        <div className="grow">
                          <strong>{e.name}</strong> <span className="muted small">{e.code}</span>
                          <div
                            className={`meter tone-${ratioTone(e.health, 0.8, 0.5)}`}
                            aria-hidden="true"
                          >
                            <span
                              style={{ width: `${Math.max(0, Math.min(1, e.health)) * 100}%` }}
                            />
                          </div>
                        </div>
                        <span className="num">{fmtPct(e.health, 0)}</span>
                        <Badge code={e.state} />
                        <Badge code={e.pdm_level} />
                      </li>
                    ))}
                  </ul>
                )}
              </Card>

              <Card title="예지보전 알람">
                {d.alerts.length === 0 ? (
                  <p className="state">열린 알람 없음</p>
                ) : (
                  <ul className="list">
                    {d.alerts.map((a) => (
                      <li key={a.id}>
                        <Badge code={a.level} />
                        <span className="grow">
                          <strong>{a.equipment_code}</strong> {a.message}
                        </span>
                        {a.maintenance_order_no && (
                          <span className="muted small">정비 {a.maintenance_order_no}</span>
                        )}
                        <span className="muted small">{fmtTime(a.created_at)}</span>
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
