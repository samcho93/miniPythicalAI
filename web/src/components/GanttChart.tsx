// 설비 간트 차트(시간축): 설비마다 ① 상태 띠(가동 · 대기 · 일시정지 · 이상 · 사용 안 함)
// ② 작업지시 막대(계획 = 점선 테두리, 실제 = 제품 색 채움) ③ 생산 완료(적재함 실적) 표시.
import { useMemo, useState } from 'react';
import { fmtTime, parseTs, statusMeta } from '../lib/format';

export interface TimelineCell {
  cell_no: number;
  states: { state: string; start: string; end: string }[];
  jobs: {
    wo_no: string;
    item_code: string | null;
    color: string | null;
    hex: string | null;
    status: string;
    target_qty: number;
    good_qty: number;
    planned_start: string | null;
    planned_end: string | null;
    started_at: string | null;
    completed_at: string | null;
  }[];
  results: { ts: string; qty: number }[];
}
export interface Timeline {
  since: string;
  now: string;
  cells: TimelineCell[];
}

export const STATE_COLOR: Record<string, string> = {
  RUNNING: '#2fae5b',
  IDLE: '#a9b4c0',
  PAUSED: '#f0a020',
  ERROR: '#e5484d',
  MAINTENANCE: '#d9822b',
  CHANGEOVER: '#c9a227',
  OFF: '#5d6b7c',
};
const STATE_KEYS = ['RUNNING', 'IDLE', 'PAUSED', 'ERROR', 'MAINTENANCE', 'OFF'];

export function GanttChart(props: { data: Timeline; activeCells?: number[] }) {
  const { data } = props;
  const t0 = parseTs(data.since).getTime();
  const t1 = parseTs(data.now).getTime();
  const span = Math.max(1, t1 - t0);
  const [hover, setHover] = useState<string | null>(null);
  const pos = (iso: string | null) =>
    iso === null ? null : Math.min(100, Math.max(0, ((parseTs(iso).getTime() - t0) / span) * 100));
  const ticks = useMemo(() => {
    const step = niceStep(span);
    const first = Math.ceil(t0 / step) * step;
    const out: number[] = [];
    for (let t = first; t <= t1; t += step) out.push(t);
    return out;
  }, [t0, t1, span]);
  const rows = data.cells.filter(
    (c) => !props.activeCells || props.activeCells.includes(c.cell_no) || c.states.length > 0,
  );

  return (
    <div className="gantt">
      <div className="gantt-legend" aria-label="범례">
        {STATE_KEYS.map((k) => (
          <span key={k}>
            <i style={{ background: STATE_COLOR[k] }} aria-hidden="true" />
            {statusMeta(k).label}
          </span>
        ))}
        <span>
          <i className="gantt-plan-key" aria-hidden="true" /> 작업 계획
        </span>
        <span>
          <i className="gantt-done-key" aria-hidden="true" /> 생산 완료(적재함)
        </span>
      </div>
      <div className="gantt-axis" aria-hidden="true">
        <span />
        <div>
          {ticks.map((t) => (
            <span key={t} style={{ left: `${((t - t0) / span) * 100}%` }}>
              {new Date(t).toLocaleTimeString('ko-KR', {
                hour: '2-digit',
                minute: '2-digit',
                hour12: false,
              })}
            </span>
          ))}
        </div>
      </div>
      {rows.map((c) => (
        <div key={c.cell_no} className="gantt-row">
          <span className="gantt-label">설비 #{c.cell_no}</span>
          <div className="gantt-track" role="img" aria-label={`설비 #${c.cell_no} 가동 이력`}>
            <div className="gantt-states">
              {c.states.map((s, i) => {
                const a = pos(s.start)!;
                const b = pos(s.end)!;
                return (
                  <i
                    key={i}
                    style={{
                      left: `${a}%`,
                      width: `${Math.max(0.2, b - a)}%`,
                      background: STATE_COLOR[s.state] ?? '#888',
                    }}
                    title={`${statusMeta(s.state).label} · ${fmtTime(s.start)} ~ ${fmtTime(s.end)}`}
                  />
                );
              })}
            </div>
            <div className="gantt-jobs">
              {c.jobs.map((j) => {
                const ps = pos(j.planned_start);
                const pe = pos(j.planned_end);
                const as = pos(j.started_at);
                const ae = j.completed_at ? pos(j.completed_at) : j.started_at ? 100 : null;
                const key = `${c.cell_no}-${j.wo_no}`;
                const label = `${j.wo_no} ${j.item_code ?? ''} ${j.good_qty}/${j.target_qty}`;
                return (
                  <span key={key}>
                    {ps !== null && pe !== null && pe > 0 && (
                      <i
                        className="gantt-plan"
                        style={{ left: `${ps}%`, width: `${Math.max(0.4, pe - ps)}%` }}
                        title={`계획 ${label} · ${fmtTime(j.planned_start)} ~ ${fmtTime(j.planned_end)}`}
                      />
                    )}
                    {as !== null && ae !== null && (
                      <i
                        className={hover === key ? 'gantt-actual hover' : 'gantt-actual'}
                        style={{
                          left: `${as}%`,
                          width: `${Math.max(0.4, ae - as)}%`,
                          background: j.hex ?? '#2f6fd6',
                        }}
                        onMouseEnter={() => setHover(key)}
                        onMouseLeave={() => setHover(null)}
                        title={`실제 ${label} · ${fmtTime(j.started_at)} ~ ${
                          j.completed_at ? fmtTime(j.completed_at) : '진행 중'
                        }`}
                      >
                        <b>{j.wo_no}</b>
                      </i>
                    )}
                  </span>
                );
              })}
              {c.results.map((r, i) => (
                <i
                  key={i}
                  className="gantt-done"
                  style={{ left: `${pos(r.ts)}%` }}
                  title={`생산 완료 ${r.qty}박스 · ${fmtTime(r.ts)}`}
                />
              ))}
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

function niceStep(spanMs: number): number {
  const min = 60_000;
  const steps = [1, 2, 5, 10, 15, 30, 60, 120, 240].map((m) => m * min);
  return steps.find((s) => spanMs / s <= 8) ?? 480 * min;
}

/** 상태 띠로 설비별 가동률(가동 / 전체 표시 구간) */
export function stateShares(c: TimelineCell, since: string, now: string): Record<string, number> {
  const t0 = parseTs(since).getTime();
  const total = Math.max(1, parseTs(now).getTime() - t0);
  const out: Record<string, number> = {};
  for (const s of c.states) {
    const d = parseTs(s.end).getTime() - Math.max(t0, parseTs(s.start).getTime());
    out[s.state] = (out[s.state] ?? 0) + Math.max(0, d) / total;
  }
  return out;
}
