// MES 기준정보: 작업장 · 라우팅(공정) · 근무 달력 · 검사 계획 + 파일 가져오기.
import { useQuery } from '@tanstack/react-query';
import { Card, QueryState, ToneBadge } from '../../components/ui';
import { errorMessage, get } from '../../lib/api';
import { DataImport } from '../shared/DataImport';

interface Master {
  work_centers: {
    code: string;
    name: string;
    cell_no: number | null;
    role: string;
    capacity_per_hour: number;
  }[];
  routings: {
    code: string;
    name: string;
    items: string[];
    operations: { op_no: number; name: string; role: string; std_time_s: number }[];
  }[];
  shift_calendar: {
    code: string;
    name: string;
    workdays: number[];
    shifts: {
      code: string;
      name: string;
      start: string;
      end: string;
      breaks?: { start: string; end: string }[];
    }[];
    net_hours: number;
  } | null;
  inspection_plans: {
    code: string;
    name: string;
    items: string[];
    scope: string;
    characteristics: {
      code: string;
      name: string;
      kind: string;
      lower?: number;
      upper?: number;
      unit?: string;
    }[];
  }[];
  shift_now: { working: boolean; shift: string | null; on_break?: boolean; note?: string };
}

const DAY = ['', '월', '화', '수', '목', '금', '토', '일'];
export const ROLE_KO: Record<string, string> = {
  FEED: '투입',
  VISION: '비전',
  PICK: '픽 · 포장',
  LOAD: '적재',
  SHIP: '출하 · 검사',
};

export function MesMasterModule() {
  const q = useQuery({
    queryKey: ['mes-master'],
    queryFn: () => get<Master>('/api/mes/master'),
    refetchInterval: 30000,
  });
  const m = q.data;
  const cells = [...new Set((m?.work_centers ?? []).map((w) => w.cell_no ?? 0))].sort();
  const roles = [...new Set((m?.work_centers ?? []).map((w) => w.role))];
  return (
    <>
      <QueryState loading={q.isLoading} error={q.isError ? errorMessage(q.error) : null}>
        {m && (
          <div className="grid cols-2">
            <Card title="라우팅(공정 순서)">
              {m.routings.map((r) => (
                <div key={r.code}>
                  <p className="small">
                    <strong>{r.code}</strong> {r.name} · 대상 {r.items.join(', ')}
                  </p>
                  <ol className="op-flow">
                    {r.operations.map((o) => (
                      <li key={o.op_no}>
                        <strong>{o.op_no}</strong> {o.name}
                        <span className="muted small">
                          {' '}
                          {ROLE_KO[o.role] ?? o.role} · {o.std_time_s}초/박스
                        </span>
                      </li>
                    ))}
                  </ol>
                </div>
              ))}
            </Card>
            <Card title="근무 달력 · 검사 계획">
              {m.shift_calendar ? (
                <>
                  <p className="small">
                    <strong>{m.shift_calendar.code}</strong> {m.shift_calendar.name} · 근무일{' '}
                    {m.shift_calendar.workdays.map((d) => DAY[d]).join('')} · 가용{' '}
                    {m.shift_calendar.net_hours}시간/일{' '}
                    {m.shift_now.working ? (
                      <ToneBadge tone="ok" icon="▶">
                        지금 근무 중({m.shift_now.shift})
                      </ToneBadge>
                    ) : (
                      <ToneBadge tone="idle" icon="○">
                        {m.shift_now.on_break ? '휴식' : '근무 외'}
                      </ToneBadge>
                    )}
                  </p>
                  <ul className="small">
                    {m.shift_calendar.shifts.map((s) => (
                      <li key={s.code}>
                        {s.name} {s.start}~{s.end}
                        {s.breaks?.length
                          ? ` (휴식 ${s.breaks.map((b) => `${b.start}~${b.end}`).join(', ')})`
                          : ''}
                      </li>
                    ))}
                  </ul>
                </>
              ) : (
                <p className="state small">근무 달력 없음</p>
              )}
              {m.inspection_plans.map((p) => (
                <div key={p.code}>
                  <p className="small">
                    <strong>{p.code}</strong> {p.name} · 단위{' '}
                    {p.scope === 'CRATE' ? '적재함' : p.scope}
                  </p>
                  <ul className="small">
                    {p.characteristics.map((c) => (
                      <li key={c.code}>
                        {c.name}:{' '}
                        {c.lower !== undefined && c.upper !== undefined && c.lower === c.upper
                          ? `= ${c.lower}`
                          : `${c.lower !== undefined ? `≥ ${c.lower} ` : ''}${c.upper !== undefined ? `≤ ${c.upper}` : ''}`}{' '}
                        {c.unit === 'ratio' ? '(비율)' : c.unit}
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </Card>
            <Card title="작업장(설비 × 공정 역할) · 능력(박스/시간)" className="span-2">
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>설비</th>
                      {roles.map((r) => (
                        <th key={r}>{ROLE_KO[r] ?? r}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {cells.map((c) => (
                      <tr key={c}>
                        <td>#{c}</td>
                        {roles.map((r) => {
                          const w = m.work_centers.find((x) => x.cell_no === c && x.role === r);
                          return (
                            <td key={r} className="small">
                              {w ? (
                                <>
                                  {w.code} <span className="muted">{w.capacity_per_hour}</span>
                                </>
                              ) : (
                                '-'
                              )}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          </div>
        )}
      </QueryState>
      <DataImport
        base="/api/mes/master"
        domain="MES"
        exportName="mes_master.export.json"
        invalidate={['mes-master']}
        intro="작업장 · 라우팅(공정) · 근무 달력 · 검사 계획을 파일로 가져옵니다(minifactory.mes-master.v1). ERP 생산오더를 받으면 라우팅대로 작업지시 공정이 생기고, 적재함마다 검사 계획으로 검사 LOT 을 만듭니다."
      />
    </>
  );
}
