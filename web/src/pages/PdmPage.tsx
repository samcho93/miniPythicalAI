// 예지보전: 날짜별 · 설비별 보전 데이터 대시보드, DB 탐색(원시 → 특징 → 라벨 → 모델 → 추론 → 알람),
// 학습용 CSV 내보내기, 'AI 로 분석하기'(진단 기록 · 메모). AI 는 진단 · 권고만 합니다.
import { useQuery } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { AiBadge, AiKeyPanel, useAiStatus } from '../components/Ai';
import { Card, ErrorNote, Field, QueryState, ToneBadge } from '../components/ui';
import { errorMessage, get, patch, post } from '../lib/api';
import { fmtNum, fmtTime, type Tone } from '../lib/format';
import { useAction } from '../lib/hooks';
import { equipmentName } from '../twin/cells';
import { ModuleNav } from './ErpPage';

interface DayRow {
  date: string;
  equipment_code: string;
  label: string;
  cell_no: number | null;
  windows: number;
  scored: number;
  score_mean: number | null;
  score_max: number;
  over: number;
  alerts: number;
  faults: number;
  maintenance: number;
  labels: Record<string, number>;
}
interface Overview {
  from: string;
  to: string;
  days: DayRow[];
  equipment: string[];
  trend: Record<string, { ts: string; score: number }[]>;
}
interface TableInfo {
  table: string;
  stage: string;
  description: string;
  rows: number;
  from: string | null;
  to: string | null;
}
interface TableRows {
  table: string;
  columns: string[];
  rows: Record<string, unknown>[];
}
type Level = 'NORMAL' | 'WATCH' | 'WARNING' | 'CRITICAL';
interface Finding {
  equipment_code: string;
  severity: Level;
  problem: string;
  evidence: string[];
  likely_causes: string[];
  recommended_actions: string[];
}
interface Analysis {
  id: number;
  created_at: string;
  scope: { hours: number; cell: number | null; equipment_code: string | null };
  provider: string;
  model: string;
  status: string;
  error: string | null;
  note: string | null;
  latency_ms: number | null;
  requested_by: string;
  result: {
    summary: string;
    overall: Level;
    findings: Finding[];
    healthy: string[];
    data_notes: string;
    next_steps: string[];
  } | null;
}

const LEVEL: Record<Level, { tone: Tone; icon: string; text: string }> = {
  NORMAL: { tone: 'ok', icon: '●', text: '정상' },
  WATCH: { tone: 'info', icon: '◆', text: '관찰' },
  WARNING: { tone: 'warn', icon: '▲', text: '주의' },
  CRITICAL: { tone: 'bad', icon: '✖', text: '위험' },
};
const LINE_COLORS = [
  '#1f6feb',
  '#d93a3a',
  '#2fae5b',
  '#b7791f',
  '#7c3aed',
  '#0e9aa7',
  '#c2410c',
  '#64748b',
];

const MODULES = [
  { id: 'overview', label: '보전 현황', icon: '📊' },
  { id: 'db', label: 'DB 탐색 · 내보내기', icon: '🗄' },
  { id: 'ai', label: 'AI 로 분석하기', icon: '✦' },
] as const;
type ModuleId = (typeof MODULES)[number]['id'];

function scoreTone(v: number | null): Tone {
  if (v === null) return 'idle';
  return v >= 1.5 ? 'bad' : v >= 1 ? 'warn' : v >= 0.7 ? 'info' : 'ok';
}

function Filters(props: {
  days: number;
  setDays: (d: number) => void;
  cell: number | null;
  setCell: (c: number | null) => void;
}) {
  return (
    <div className="form-row">
      <Field label="기간">
        <select value={props.days} onChange={(e) => props.setDays(Number(e.target.value))}>
          {[1, 3, 7, 30, 90].map((d) => (
            <option key={d} value={d}>
              최근 {d}일
            </option>
          ))}
        </select>
      </Field>
      <Field label="설비">
        <select
          value={props.cell ?? ''}
          onChange={(e) => props.setCell(e.target.value ? Number(e.target.value) : null)}
        >
          <option value="">전체</option>
          {[1, 2, 3, 4].map((c) => (
            <option key={c} value={c}>
              설비 #{c}
            </option>
          ))}
        </select>
      </Field>
    </div>
  );
}

function OverviewModule() {
  const [days, setDays] = useState(7);
  const [cell, setCell] = useState<number | null>(null);
  const [eq, setEq] = useState<string>('');
  const q = useQuery({
    queryKey: ['pdm-overview', days, cell],
    queryFn: () => get<Overview>(`/api/pdm/overview?days=${days}${cell ? `&cell=${cell}` : ''}`),
    refetchInterval: 15000,
  });
  const data = q.data;
  const dates = useMemo(() => [...new Set((data?.days ?? []).map((d) => d.date))].sort(), [data]);
  const byKey = useMemo(() => {
    const m = new Map<string, DayRow>();
    for (const d of data?.days ?? []) m.set(`${d.date}|${d.equipment_code}`, d);
    return m;
  }, [data]);
  const totals = useMemo(() => {
    const t = { windows: 0, scored: 0, over: 0, alerts: 0, faults: 0, maintenance: 0 };
    for (const d of data?.days ?? []) {
      t.windows += d.windows;
      t.scored += d.scored;
      t.over += d.over;
      t.alerts += d.alerts;
      t.faults += d.faults;
      t.maintenance += d.maintenance;
    }
    return t;
  }, [data]);
  const shown = useMemo(() => (eq ? [eq] : (data?.equipment ?? [])), [eq, data]);
  const chart = useMemo(() => {
    if (!data) return [];
    // 설비별 점수를 시각(분 단위)으로 합쳐 한 표로
    const rows = new Map<string, Record<string, number | string>>();
    for (const code of shown) {
      for (const p of data.trend[code] ?? []) {
        const key = p.ts.slice(0, 16);
        const r = rows.get(key) ?? { t: key };
        r[code] = Math.max(Number(r[code] ?? 0), p.score);
        rows.set(key, r);
      }
    }
    return [...rows.values()].sort((a, b) => String(a.t).localeCompare(String(b.t)));
  }, [data, shown]);

  return (
    <>
      <Filters days={days} setDays={setDays} cell={cell} setCell={setCell} />
      <QueryState loading={q.isLoading} error={q.isError ? errorMessage(q.error) : null}>
        <div className="kpi-row">
          <div className="kpi">
            <span className="kpi-label">특징 윈도우(저장)</span>
            <span className="kpi-value">{fmtNum(totals.windows)}</span>
          </div>
          <div className="kpi">
            <span className="kpi-label">추론(이상 점수)</span>
            <span className="kpi-value">{fmtNum(totals.scored)}</span>
            <span className="kpi-sub">1.0 이상 {fmtNum(totals.over)}회</span>
          </div>
          <div className={`kpi ${totals.alerts ? 'tone-warn' : ''}`}>
            <span className="kpi-label">예지보전 알람</span>
            <span className="kpi-value">{fmtNum(totals.alerts)}</span>
          </div>
          <div className="kpi">
            <span className="kpi-label">고장 · 열화 이력(라벨)</span>
            <span className="kpi-value">{fmtNum(totals.faults)}</span>
          </div>
          <div className="kpi">
            <span className="kpi-label">정비 오더</span>
            <span className="kpi-value">{fmtNum(totals.maintenance)}</span>
          </div>
        </div>
        <Card title="날짜별 · 설비별 보전 데이터 (칸: 최대 이상 점수 · 윈도우 수 · 알람)">
          {dates.length === 0 ? (
            <p className="state">기간 안에 저장된 데이터가 없습니다. 라인을 운전하면 쌓입니다.</p>
          ) : (
            <div className="table-wrap">
              <table className="pdm-heat">
                <thead>
                  <tr>
                    <th>설비</th>
                    {dates.map((d) => (
                      <th key={d}>{d.slice(5)}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {(data?.equipment ?? []).map((code) => (
                    <tr key={code}>
                      <th>
                        <button
                          type="button"
                          className="linklike"
                          onClick={() => setEq(eq === code ? '' : code)}
                        >
                          {equipmentName(code)}
                        </button>
                      </th>
                      {dates.map((d) => {
                        const r = byKey.get(`${d}|${code}`);
                        if (!r)
                          return (
                            <td key={d} className="muted">
                              -
                            </td>
                          );
                        const tone = scoreTone(r.scored ? r.score_max : null);
                        return (
                          <td key={d} className={`heat tone-${tone}`}>
                            <strong>{r.scored ? r.score_max.toFixed(2) : '-'}</strong>
                            <span className="small">
                              {' '}
                              {fmtNum(r.windows)}창{r.alerts ? ` · ▲${r.alerts}` : ''}
                              {r.maintenance ? ` · 🔧${r.maintenance}` : ''}
                            </span>
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="small muted">
            점수 1.0 이상이 이상(▲ 알람 · 🔧 정비 오더). 설비 이름을 누르면 아래 추이를 그 설비만
            봅니다.
          </p>
        </Card>
        <Card
          title={`이상 점수 추이 ${eq ? `· ${equipmentName(eq)}` : '(설비별 최근 200점)'}`}
          actions={
            eq && (
              <button type="button" className="btn-sm" onClick={() => setEq('')}>
                전체 보기
              </button>
            )
          }
        >
          {chart.length === 0 ? (
            <p className="state">
              추론 결과가 아직 없습니다(정상 데이터가 모이면 모델이 자동 학습됩니다).
            </p>
          ) : (
            <ResponsiveContainer width="100%" height={260}>
              <LineChart data={chart} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" opacity={0.3} />
                <XAxis dataKey="t" tickFormatter={(v: string) => v.slice(11)} minTickGap={40} />
                <YAxis domain={[0, 'auto']} width={36} />
                <Tooltip />
                <Legend formatter={(v: string) => equipmentName(v)} />
                <ReferenceLine y={1} stroke="var(--warn)" strokeDasharray="4 4" />
                {shown.map((code, i) => (
                  <Line
                    key={code}
                    dataKey={code}
                    dot={false}
                    stroke={LINE_COLORS[i % LINE_COLORS.length]}
                    connectNulls
                    isAnimationActive={false}
                  />
                ))}
              </LineChart>
            </ResponsiveContainer>
          )}
        </Card>
      </QueryState>
    </>
  );
}

function cellText(v: unknown): string {
  if (v === null || v === undefined) return '';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

function DbModule() {
  const tables = useQuery({
    queryKey: ['pdm-tables'],
    queryFn: () => get<TableInfo[]>('/api/pdm/db/tables'),
    refetchInterval: 10000,
  });
  const [table, setTable] = useState('feature_window');
  const [eq, setEq] = useState('');
  const [limit, setLimit] = useState(50);
  const rows = useQuery({
    queryKey: ['pdm-table', table, eq, limit],
    queryFn: () =>
      get<TableRows>(
        `/api/pdm/db/${table}?limit=${limit}${eq ? `&equipment_code=${encodeURIComponent(eq)}` : ''}`,
      ),
  });
  const codes = ['CONV', 'DELTA'].flatMap((r) =>
    [1, 2, 3, 4].map((n) => `${r}-${String(n).padStart(2, '0')}`),
  );
  const csvUrl = `/api/pdm/export/features.csv${eq ? `?equipment_code=${encodeURIComponent(eq)}` : ''}`;
  return (
    <>
      <Card title="데이터 경로 (AI 학습용: 원시 → 특징 → 라벨 → 데이터셋 → 모델 → 추론 → 알람 → 조치)">
        <QueryState
          loading={tables.isLoading}
          error={tables.isError ? errorMessage(tables.error) : null}
        >
          <div className="pdm-pipeline">
            {(tables.data ?? []).map((t) => (
              <button
                key={t.table}
                type="button"
                className={t.table === table ? 'pdm-node active' : 'pdm-node'}
                onClick={() => setTable(t.table)}
                title={t.description}
              >
                <small>{t.stage}</small>
                <strong>{t.table}</strong>
                <span>{fmtNum(t.rows)}행</span>
                <span className="small muted">{t.to ? `~${fmtTime(t.to)}` : '비어 있음'}</span>
              </button>
            ))}
          </div>
        </QueryState>
      </Card>
      <Card
        title={`${table} 보기`}
        actions={
          <a className="btn-sm" href={csvUrl} download>
            ⬇ 학습용 CSV(특징 + 라벨)
          </a>
        }
      >
        <div className="form-row">
          <Field label="설비">
            <select value={eq} onChange={(e) => setEq(e.target.value)}>
              <option value="">전체</option>
              {codes.map((c) => (
                <option key={c} value={c}>
                  {equipmentName(c)}
                </option>
              ))}
            </select>
          </Field>
          <Field label="행 수">
            <select value={limit} onChange={(e) => setLimit(Number(e.target.value))}>
              {[20, 50, 200, 500].map((n) => (
                <option key={n} value={n}>
                  최근 {n}
                </option>
              ))}
            </select>
          </Field>
        </div>
        <QueryState
          loading={rows.isLoading}
          error={rows.isError ? errorMessage(rows.error) : null}
          empty={(rows.data?.rows.length ?? 0) === 0}
          emptyText="행이 없습니다."
        >
          <div className="table-wrap pdm-rows">
            <table>
              <thead>
                <tr>
                  {(rows.data?.columns ?? []).map((c) => (
                    <th key={c}>{c}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {(rows.data?.rows ?? []).map((r, i) => (
                  <tr key={i}>
                    {(rows.data?.columns ?? []).map((c) => {
                      const t =
                        c === 'equipment_id' && r.equipment_code
                          ? String(r.equipment_code)
                          : cellText(r[c]);
                      return (
                        <td key={c} title={t.length > 60 ? t : undefined}>
                          {t.length > 60 ? `${t.slice(0, 60)}…` : t}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </QueryState>
        <p className="small muted">
          모든 행에 설비 · 시각 · 운전조건이 함께 저장되며, 라벨은 고장 · 열화
          이력(fault_injection_event)에서 옵니다. CSV 는 엑셀에서 바로 열립니다(UTF-8 BOM).
        </p>
      </Card>
    </>
  );
}

function AnalysisView({ a }: { a: Analysis }) {
  const [note, setNote] = useState(a.note ?? '');
  const save = useAction(
    () => patch<Analysis>(`/api/pdm/analysis/${a.id}`, { note }),
    ['pdm-analysis'],
  );
  const r = a.result;
  return (
    <Card
      title={
        <>
          분석 #{a.id} · {fmtTime(a.created_at)}{' '}
          {r && (
            <ToneBadge tone={LEVEL[r.overall].tone} icon={LEVEL[r.overall].icon}>
              {LEVEL[r.overall].text}
            </ToneBadge>
          )}
        </>
      }
      actions={
        <span className="small muted">
          {a.provider === 'anthropic' ? `Claude · ${a.model}` : '규칙 기반'} · 최근 {a.scope.hours}
          시간 · {a.scope.equipment_code ?? (a.scope.cell ? `설비 #${a.scope.cell}` : '전체')}
          {' · '}
          {a.requested_by}
        </span>
      }
    >
      {a.status === 'FALLBACK' && (
        <p className="small state-error">⚠ Claude 호출 실패로 규칙 기반 결과입니다: {a.error}</p>
      )}
      {r && (
        <>
          <p>{r.summary}</p>
          {r.findings.map((f) => (
            <div key={f.equipment_code} className={`finding tone-${LEVEL[f.severity].tone}`}>
              <h3>
                <ToneBadge tone={LEVEL[f.severity].tone} icon={LEVEL[f.severity].icon}>
                  {LEVEL[f.severity].text}
                </ToneBadge>{' '}
                {f.problem}
              </h3>
              <div className="grid cols-3">
                <div>
                  <strong className="small">근거</strong>
                  <ul className="small">
                    {f.evidence.map((x) => (
                      <li key={x}>{x}</li>
                    ))}
                  </ul>
                </div>
                <div>
                  <strong className="small">가능한 원인</strong>
                  <ul className="small">
                    {f.likely_causes.map((x) => (
                      <li key={x}>{x}</li>
                    ))}
                  </ul>
                </div>
                <div>
                  <strong className="small">권고 조치</strong>
                  <ol className="small">
                    {f.recommended_actions.map((x) => (
                      <li key={x}>{x}</li>
                    ))}
                  </ol>
                </div>
              </div>
            </div>
          ))}
          {r.healthy.length > 0 && (
            <p className="small">
              <ToneBadge tone="ok" icon="●">
                이상 근거 없음
              </ToneBadge>{' '}
              {r.healthy.map(equipmentName).join(', ')}
            </p>
          )}
          <p className="small muted">데이터 메모: {r.data_notes}</p>
          {r.next_steps.length > 0 && (
            <p className="small">다음 단계: {r.next_steps.join(' → ')}</p>
          )}
        </>
      )}
      <div className="form-row">
        <Field label="기록(메모)">
          <input
            value={note}
            maxLength={2000}
            style={{ minWidth: 320 }}
            placeholder="점검 결과 · 조치 내용"
            onChange={(e) => setNote(e.target.value)}
          />
        </Field>
        <button
          type="button"
          className="btn-sm"
          disabled={save.pending || note === (a.note ?? '')}
          onClick={() => save.run(undefined)}
        >
          기록 저장
        </button>
      </div>
      <ErrorNote message={save.error} />
      <p className="small muted">
        AI 는 진단 · 권고만 합니다. 정지 · 감속은 PLC 와 사람이 판단합니다.
      </p>
    </Card>
  );
}

function AiModule() {
  const status = useAiStatus();
  const [hours, setHours] = useState(24);
  const [scope, setScope] = useState('');
  const [sel, setSel] = useState<number | null>(null);
  const list = useQuery({
    queryKey: ['pdm-analysis'],
    queryFn: () => get<Analysis[]>('/api/pdm/analysis'),
  });
  const run = useAction(
    () =>
      post<Analysis>('/api/pdm/analysis', {
        hours,
        cell: scope.startsWith('cell:') ? Number(scope.slice(5)) : null,
        equipment_code: scope && !scope.startsWith('cell:') ? scope : null,
      }),
    ['pdm-analysis'],
    (a) => setSel(a.id),
  );
  const shown = (list.data ?? []).find((a) => a.id === sel) ?? list.data?.[0];
  const codes = ['CONV', 'DELTA'].flatMap((r) =>
    [1, 2, 3, 4].map((n) => `${r}-${String(n).padStart(2, '0')}`),
  );
  return (
    <div className="pdm-ai">
      <div>
        <Card title="AI 로 분석하기">
          <p className="small muted">
            예지보전 DB(특징 · 이상 점수 · 알람 · 정비 이력)를 설비별로 요약해 문제점을 진단하고
            기록을 남깁니다. 고장 정답 라벨은 AI 에 주지 않습니다.
          </p>
          <AiKeyPanel compact />
          <div className="form-row">
            <Field label="대상">
              <select value={scope} onChange={(e) => setScope(e.target.value)}>
                <option value="">전체 설비</option>
                {[1, 2, 3, 4].map((c) => (
                  <option key={c} value={`cell:${c}`}>
                    설비 #{c} 전체
                  </option>
                ))}
                {codes.map((c) => (
                  <option key={c} value={c}>
                    {equipmentName(c)}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="기간">
              <select value={hours} onChange={(e) => setHours(Number(e.target.value))}>
                {[1, 6, 24, 72, 168].map((h) => (
                  <option key={h} value={h}>
                    최근 {h < 24 ? `${h}시간` : `${h / 24}일`}
                  </option>
                ))}
              </select>
            </Field>
            <button
              type="button"
              className="btn-primary"
              disabled={run.pending}
              onClick={() => run.run(undefined)}
            >
              {run.pending ? '분석 중…' : '✦ 분석하기'}
            </button>
            <AiBadge status={status.data} />
          </div>
          <ErrorNote message={run.error} />
        </Card>
        <Card title="분석 기록">
          <QueryState
            loading={list.isLoading}
            error={list.isError ? errorMessage(list.error) : null}
            empty={(list.data?.length ?? 0) === 0}
            emptyText="아직 분석 기록이 없습니다."
          >
            <ul className="list">
              {(list.data ?? []).map((a) => (
                <li key={a.id}>
                  {a.result && (
                    <ToneBadge
                      tone={LEVEL[a.result.overall].tone}
                      icon={LEVEL[a.result.overall].icon}
                    >
                      {LEVEL[a.result.overall].text}
                    </ToneBadge>
                  )}
                  <button
                    type="button"
                    className="linklike grow small"
                    aria-current={shown?.id === a.id}
                    onClick={() => setSel(a.id)}
                  >
                    #{a.id} {fmtTime(a.created_at)} ·{' '}
                    {a.scope.equipment_code ?? (a.scope.cell ? `설비 #${a.scope.cell}` : '전체')} ·{' '}
                    {a.provider === 'anthropic' ? 'Claude' : '규칙'}
                    {a.note ? ' · 📝' : ''}
                  </button>
                </li>
              ))}
            </ul>
          </QueryState>
        </Card>
      </div>
      <div>{shown ? <AnalysisView key={shown.id} a={shown} /> : null}</div>
    </div>
  );
}

export function PdmPage() {
  const [params, setParams] = useSearchParams();
  const raw = params.get('m');
  const m: ModuleId = MODULES.some((x) => x.id === raw) ? (raw as ModuleId) : 'overview';
  const go = (id: string) =>
    setParams(
      (p) => {
        p.set('m', id);
        return p;
      },
      { replace: true },
    );
  return (
    <div className="module-layout">
      <ModuleNav title="예지보전" modules={MODULES} value={m} onChange={go} />
      <div className="module-body">
        <div className="page-head">
          <h1>예지보전 · {MODULES.find((x) => x.id === m)!.label}</h1>
        </div>
        {m === 'overview' && <OverviewModule />}
        {m === 'db' && <DbModule />}
        {m === 'ai' && <AiModule />}
      </div>
    </div>
  );
}
