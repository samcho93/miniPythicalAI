// 설비 배정 간트: 설비(행)마다 작업을 시간축에 막대로(제품 색), 품목 전환은 빗금, 가용 시간 한계선.
import { colorHex, COLORS } from '../twin/cells';

export interface AllocJob {
  item_code: string;
  color: string;
  qty: number;
  minutes: number;
  priority: number;
  due_date: string | null;
  ref: string | null;
  part: number;
  parts: number;
  seq: number;
  start_min: number;
  end_min: number;
  changeover_min: number;
  work_order_no?: string;
}
export interface Allocation {
  cells_used: number;
  max_cells: number;
  shift_min: number;
  box_cycle_s: number;
  boxes_per_hour: number;
  total_min: number;
  makespan_min: number;
  feasible: boolean;
  warnings: string[];
  cells: { cell: number; load_min: number; utilization: number; jobs: AllocJob[] }[];
  cell_count?: number | null;
  changeover_min?: number;
  start_at?: string;
}

const fmtMin = (m: number) =>
  m >= 60 ? `${Math.floor(m / 60)}시간 ${Math.round(m % 60)}분` : `${Math.round(m * 10) / 10}분`;

export function AllocationChart({ alloc, compact }: { alloc: Allocation; compact?: boolean }) {
  // 시간축: 작업 길이에 맞춤(가용 시간이 훨씬 길면 한계선은 오른쪽 끝 화살표로만 표시)
  const work = Math.max(alloc.makespan_min, 1);
  const span =
    alloc.shift_min <= work * 1.6
      ? Math.max(alloc.shift_min, work) * 1.04
      : Math.max(work * 1.25, 5);
  const shiftInView = alloc.shift_min <= span;
  const pct = (m: number) => `${(m / span) * 100}%`;
  const ticks = niceTicks(span);
  return (
    <div className={compact ? 'alloc compact' : 'alloc'}>
      <div className="alloc-axis" aria-hidden="true">
        <span className="alloc-label" />
        <div className="alloc-track">
          {ticks.map((t) => (
            <span key={t} style={{ left: pct(t) }}>
              {fmtMin(t)}
            </span>
          ))}
        </div>
      </div>
      {alloc.cells.map((c) => (
        <div key={c.cell} className="alloc-row">
          <span className="alloc-label">
            설비 #{c.cell}
            <small>{c.jobs.length ? `가동 ${Math.round(c.utilization * 100)}%` : '대기'}</small>
          </span>
          <div className="alloc-track">
            {shiftInView ? (
              <i className="alloc-shift" style={{ left: pct(alloc.shift_min) }} title="가용 시간" />
            ) : (
              <span className="alloc-more" title={`가용 시간 ${fmtMin(alloc.shift_min)}`}>
                가용 {fmtMin(alloc.shift_min)} →
              </span>
            )}
            {c.jobs.map((j) => (
              <span key={`${j.seq}-${j.ref}-${j.part}`}>
                {j.changeover_min > 0 && (
                  <span
                    className="alloc-co"
                    style={{
                      left: pct(j.start_min - j.changeover_min),
                      width: pct(j.changeover_min),
                    }}
                    title={`품목 전환 ${j.changeover_min}분`}
                  />
                )}
                <span
                  className="alloc-job"
                  style={{
                    left: pct(j.start_min),
                    width: pct(Math.max(j.end_min - j.start_min, span * 0.004)),
                    background: colorHex(j.color),
                    color: j.color === 'YEL' || j.color === 'WHT' ? '#1b2430' : '#fff',
                  }}
                  title={`${j.seq}. ${j.item_code} ${j.qty}박스 · ${fmtMin(j.start_min)} ~ ${fmtMin(j.end_min)}${
                    j.work_order_no ? ` · ${j.work_order_no}` : ''
                  }${j.parts > 1 ? ` · 분할 ${j.part}/${j.parts}` : ''}`}
                >
                  {COLORS[j.color]?.name ?? j.color} {j.qty}
                  {j.parts > 1 ? ` (${j.part}/${j.parts})` : ''}
                </span>
              </span>
            ))}
          </div>
        </div>
      ))}
      {!compact && (
        <p className="muted small" style={{ margin: '6px 0 0' }}>
          박스 1개 {alloc.box_cycle_s}초(시간당 {alloc.boxes_per_hour}박스) · 총 소요{' '}
          {fmtMin(alloc.total_min)} · 완료 예상 {fmtMin(alloc.makespan_min)} · 가용{' '}
          {fmtMin(alloc.shift_min)} {alloc.feasible ? '✔ 가능' : '⚠ 초과'}
        </p>
      )}
    </div>
  );
}

function niceTicks(span: number): number[] {
  const steps = [1, 2, 5, 10, 15, 30, 60, 120, 240];
  const step = steps.find((s) => span / s <= 8) ?? 480;
  const out: number[] = [];
  for (let t = 0; t <= span; t += step) out.push(t);
  return out;
}
