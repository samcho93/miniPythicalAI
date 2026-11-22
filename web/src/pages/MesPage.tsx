import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { AssistantDock } from '../components/Ai';
import { Badge, Card, DataTable, ErrorNote, Field, QueryState } from '../components/ui';
import { errorMessage, get, post } from '../lib/api';
import { fmtNum, fmtTime, label } from '../lib/format';
import { useAction, useEmbed } from '../lib/hooks';
import { COLORS, colorOfItem, equipmentName, parseCode } from '../twin/cells';
import { ModuleNav } from './ErpPage';
import { DispatchBoard } from './mes/Dispatch';
import { MesMasterModule } from './mes/MesMaster';
import { MesOrdersModule } from './mes/MesOrders';
import { IntegrationGraph } from './shared/IntegrationGraph';

interface WorkOrder {
  id: number;
  wo_no: string;
  plan_no: string | null;
  item_id: number;
  item_code?: string | null;
  cell_no?: number | null;
  seq?: number;
  priority?: number;
  planned_start?: string | null;
  planned_end?: string | null;
  target_qty: number;
  good_qty: number;
  defect_qty: number;
  status: string;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}
interface Result {
  id: number;
  work_order_no: string;
  work_order_status: string;
  lot_no: string;
  good_qty: number;
  defect_qty: number;
  erp_synced: boolean;
  created_at: string;
}
interface Lot {
  id: number;
  lot_no: string;
  lot_type: string;
  qty: number;
  created_at: string;
}
interface LotNode {
  lot_no: string;
  lot_type: string;
  qty: number;
  children: LotNode[];
}
interface LotTrace {
  ancestors: LotNode[];
  lot: LotNode;
}
interface Quality {
  id: number;
  work_order_id: number | null;
  lot_id: number | null;
  defect_code: string;
  qty: number;
  ts: string;
}
interface Equipment {
  id: number;
  code: string;
  name: string;
  equipment_type: string;
  line_id: string;
  state: string;
}
interface Alarm {
  id: number;
  equipment_id: number;
  code: string;
  severity: string;
  message: string;
  raised_at: string;
  cleared_at: string | null;
}
interface Maintenance {
  id: number;
  mo_no: string;
  equipment_id: number;
  status: string;
  source: string;
  description: string;
  created_at: string;
  closed_at: string | null;
}
interface PdmAlert {
  id: number;
  equipment_code: string;
  level: string;
  message: string;
  evidence: { feature: string; value: number; z: number }[];
  status: string;
  created_at: string;
  maintenance_order_no: string | null;
}

interface MaintenanceAdvice {
  summary: string;
  urgency: 'LOW' | 'MEDIUM' | 'HIGH';
  likely_causes: string[];
  recommended_actions: string[];
  checks_before_restart: string[];
  notes: string;
}
interface AdviceRow {
  id: number;
  created_at: string | null;
  alert_id: number | null;
  provider: string;
  model: string;
  status: 'OK' | 'ERROR' | 'REFUSED';
  advice: MaintenanceAdvice | null;
  error: string | null;
  latency_ms: number | null;
}
interface LlmStatus {
  provider: string;
  model: string;
  llm: boolean;
}

const URGENCY: Record<MaintenanceAdvice['urgency'], { text: string; tone: string }> = {
  HIGH: { text: '▲ 긴급', tone: 'bad' },
  MEDIUM: { text: '● 계획 정비', tone: 'warn' },
  LOW: { text: '○ 관찰', tone: 'ok' },
};

/** AI(LLM 또는 규칙) 정비 권고 — 권고만 하며 판단 · 조치는 사람이 합니다(불변 원칙 4). */
function AdviceCard(props: {
  latest: AdviceRow | null;
  onAsk: (code: string) => void;
  pending: boolean;
  error: string | null;
}) {
  const status = useQuery({
    queryKey: ['llm-status'],
    queryFn: () => get<LlmStatus>('/api/pdm/llm/status'),
    staleTime: 60_000,
  });
  const history = useList<AdviceRow>('llm-advice', '/api/pdm/llm/advice?limit=8', 10000);
  const a = props.latest ?? history.rows[0] ?? null;
  const st = status.data;
  return (
    <Card
      title={
        <>
          AI 정비 권고{' '}
          <span className="muted small">
            {st ? (st.llm ? `LLM · ${st.model}` : '규칙 기반(LLM 미연결)') : ''}
          </span>
        </>
      }
    >
      <p className="muted small" style={{ marginTop: 0 }}>
        알람 · 추론 점수 · 최근 특징 · 정비 이력을 묶어 권고를 만듭니다. AI 는 권고만 하고, 라인
        정지 · 감속은 PLC 와 담당자가 판단합니다. LLM 연결은 서버 <code>.env</code> 의{' '}
        <code>LLM_PROVIDER=anthropic</code> 과 API 키로 켭니다.
      </p>
      <div className="form-row">
        {['CONV-01', 'DELTA-01'].map((code) => (
          <button
            key={code}
            type="button"
            disabled={props.pending}
            onClick={() => props.onAsk(code)}
          >
            {props.pending
              ? '생성 중…'
              : `${code === 'CONV-01' ? '컨베이어' : '델타 로봇'} 상태로 권고 받기`}
          </button>
        ))}
      </div>
      <ErrorNote message={props.error} />
      {a ? (
        <div className="advice" data-testid="advice">
          <div className="advice-head">
            {a.advice && (
              <span className={`chip tone-${URGENCY[a.advice.urgency].tone}`}>
                {URGENCY[a.advice.urgency].text}
              </span>
            )}
            <span className="muted small">
              {a.provider}/{a.model} · {a.created_at ? fmtTime(a.created_at) : ''}
              {a.latency_ms !== null ? ` · ${a.latency_ms} ms` : ''}
              {a.alert_id !== null ? ` · 알람 #${a.alert_id}` : ''}
            </span>
          </div>
          {a.status !== 'OK' && (
            <p className="small" role="alert">
              ▲ {a.status === 'REFUSED' ? '모델이 답변을 거절했습니다' : 'LLM 호출 실패'}: {a.error}{' '}
              — 아래는 규칙 기반 대체 권고입니다.
            </p>
          )}
          {a.advice && (
            <>
              <p>
                <strong>{a.advice.summary}</strong>
              </p>
              <div className="advice-cols">
                <div>
                  <h4>가능한 원인</h4>
                  <ul>
                    {a.advice.likely_causes.map((x) => (
                      <li key={x}>{x}</li>
                    ))}
                  </ul>
                </div>
                <div>
                  <h4>권장 조치</h4>
                  <ol>
                    {a.advice.recommended_actions.map((x) => (
                      <li key={x}>{x}</li>
                    ))}
                  </ol>
                </div>
                <div>
                  <h4>재가동 전 확인</h4>
                  <ul>
                    {a.advice.checks_before_restart.map((x) => (
                      <li key={x}>{x}</li>
                    ))}
                  </ul>
                </div>
              </div>
              <p className="muted small">{a.advice.notes}</p>
            </>
          )}
        </div>
      ) : (
        <p className="state">아직 권고가 없습니다. 알람의 「AI 권고」나 위 버튼을 누르세요.</p>
      )}
    </Card>
  );
}

function useList<T>(key: string, path: string, refetchMs = 3000) {
  const q = useQuery({
    queryKey: [key, path],
    queryFn: () => get<T[]>(path),
    refetchInterval: refetchMs,
  });
  return {
    rows: q.data ?? [],
    loading: q.isLoading,
    error: q.isError && !q.data ? errorMessage(q.error) : null,
  };
}

// ---------------------------------------------------------------- 작업오더
function WorkOrdersTab() {
  const wos = useList<WorkOrder>('mes-work-orders', '/api/mes/work-orders');
  const act = useAction(
    (a: { id: number; verb: 'start' | 'complete' | 'abort' }) =>
      post(`/api/mes/work-orders/${a.id}/${a.verb}`),
    ['mes-work-orders'],
  );
  return (
    <Card title="작업지시 진행 현황">
      <ErrorNote message={act.error} />
      <QueryState
        loading={wos.loading}
        error={wos.error}
        empty={wos.rows.length === 0}
        emptyText="작업지시 없음 — ERP 생산계획서에서 “생산 시작”을 누르면 설비별로 생성됩니다."
      >
        <DataTable
          rows={wos.rows}
          rowKey={(r) => r.id}
          columns={[
            { head: '작업지시', cell: (r) => r.wo_no },
            {
              head: '품목',
              cell: (r) => {
                const c = colorOfItem(r.item_code);
                return (
                  <>
                    {c && <i className="swatch" style={{ background: COLORS[c]?.hex }} />}{' '}
                    {r.item_code ?? r.item_id}
                  </>
                );
              },
            },
            {
              head: '설비',
              cell: (r) => (r.cell_no ? `#${r.cell_no} · ${r.seq ?? 0}번` : '미배정'),
            },
            { head: '생산계획', cell: (r) => r.plan_no ?? '-' },
            { head: '계획 시작', cell: (r) => fmtTime(r.planned_start) },
            { head: '목표', cell: (r) => fmtNum(r.target_qty), num: true },
            { head: '양품', cell: (r) => fmtNum(r.good_qty), num: true },
            { head: '불량', cell: (r) => fmtNum(r.defect_qty), num: true },
            {
              head: '진척',
              cell: (r) => (
                <div className="meter tone-ok" style={{ width: 90 }} aria-hidden="true">
                  <span
                    style={{
                      width: `${Math.min(1, r.good_qty / Math.max(1, r.target_qty)) * 100}%`,
                    }}
                  />
                </div>
              ),
            },
            {
              head: '상태',
              cell: (r) => (
                <Badge code={r.status} text={r.status === 'RUNNING' ? '진행' : undefined} />
              ),
            },
            { head: '시작', cell: (r) => fmtTime(r.started_at) },
            { head: '완료', cell: (r) => fmtTime(r.completed_at) },
            {
              head: '',
              cell: (r) => (
                <span className="cmd-row">
                  {r.status === 'WAITING' && (
                    <button
                      type="button"
                      className="btn-sm btn-primary"
                      disabled={act.pending}
                      onClick={() => act.run({ id: r.id, verb: 'start' })}
                    >
                      시작
                    </button>
                  )}
                  {r.status === 'RUNNING' && (
                    <button
                      type="button"
                      className="btn-sm"
                      disabled={act.pending}
                      onClick={() => act.run({ id: r.id, verb: 'complete' })}
                    >
                      완료
                    </button>
                  )}
                  {(r.status === 'WAITING' || r.status === 'RUNNING') && (
                    <button
                      type="button"
                      className="btn-sm"
                      disabled={act.pending}
                      onClick={() => act.run({ id: r.id, verb: 'abort' })}
                    >
                      중단
                    </button>
                  )}
                </span>
              ),
            },
          ]}
        />
      </QueryState>
    </Card>
  );
}

// ---------------------------------------------------------------- 실적
function ResultsTab() {
  const results = useList<Result>('mes-results', '/api/mes/results');
  const wos = useList<WorkOrder>('mes-work-orders', '/api/mes/work-orders');
  const running = wos.rows.filter((w) => w.status === 'RUNNING');
  const [form, setForm] = useState({
    work_order_no: '',
    good_qty: 5,
    defect_qty: 0,
    defect_code: '',
  });
  const add = useAction(
    (f: typeof form) => post('/api/mes/results', { ...f, defect_code: f.defect_code || null }),
    ['mes-results', 'mes-work-orders', 'mes-lots', 'mes-quality'],
  );
  const sync = useAction((id: number) => post(`/api/mes/results/${id}/sync`), ['mes-results']);
  return (
    <div className="stack">
      <Card title="실적 수동 등록">
        <p className="muted small">
          라인이 가동 중이면 적재함 출고 때 실적이 자동 등록됩니다. 아래는 수동 보고용입니다(실적
          1건 = 적재함 1개).
        </p>
        <form
          className="form-row"
          onSubmit={(e) => {
            e.preventDefault();
            add.run(form);
          }}
        >
          <Field label="진행 중 작업오더">
            <select
              required
              value={form.work_order_no}
              onChange={(e) => setForm({ ...form, work_order_no: e.target.value })}
            >
              <option value="">선택</option>
              {running.map((w) => (
                <option key={w.id} value={w.wo_no}>
                  {w.wo_no} ({w.good_qty}/{w.target_qty})
                </option>
              ))}
            </select>
          </Field>
          <Field label="양품(박스)">
            <input
              type="number"
              min={0}
              style={{ width: 90 }}
              value={form.good_qty}
              onChange={(e) => setForm({ ...form, good_qty: Number(e.target.value) })}
            />
          </Field>
          <Field label="불량">
            <input
              type="number"
              min={0}
              style={{ width: 80 }}
              value={form.defect_qty}
              onChange={(e) => setForm({ ...form, defect_qty: Number(e.target.value) })}
            />
          </Field>
          <Field label="불량 코드">
            <input
              style={{ width: 120 }}
              value={form.defect_code}
              onChange={(e) => setForm({ ...form, defect_code: e.target.value })}
            />
          </Field>
          <button className="btn-primary" disabled={add.pending}>
            실적 등록
          </button>
        </form>
        <ErrorNote message={add.error ?? sync.error} />
      </Card>
      <Card title="생산 실적">
        <QueryState
          loading={results.loading}
          error={results.error}
          empty={results.rows.length === 0}
        >
          <DataTable
            rows={results.rows}
            rowKey={(r) => r.id}
            columns={[
              { head: '시각', cell: (r) => fmtTime(r.created_at) },
              { head: '작업오더', cell: (r) => r.work_order_no },
              { head: '적재함 LOT', cell: (r) => r.lot_no },
              { head: '양품', cell: (r) => fmtNum(r.good_qty), num: true },
              { head: '불량', cell: (r) => fmtNum(r.defect_qty), num: true },
              {
                head: 'ERP 반영',
                cell: (r) =>
                  r.erp_synced ? (
                    <Badge code="CONFIRMED" text="반영됨" />
                  ) : (
                    <>
                      <Badge code="WARNING" text="미반영" />{' '}
                      <button
                        type="button"
                        className="btn-sm"
                        disabled={sync.pending}
                        onClick={() => sync.run(r.id)}
                      >
                        재전송
                      </button>
                    </>
                  ),
              },
            ]}
          />
        </QueryState>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------- LOT 추적
function LotTree({ node }: { node: LotNode }) {
  return (
    <li>
      <Badge code="INFO" text={label(node.lot_type)} /> <strong>{node.lot_no}</strong>{' '}
      <span className="muted small">수량 {node.qty}</span>
      {node.children.length > 0 && (
        <ul>
          {node.children.map((c) => (
            <LotTree key={c.lot_no} node={c} />
          ))}
        </ul>
      )}
    </li>
  );
}

function LotsTab() {
  const lots = useList<Lot>('mes-lots', '/api/mes/lots?lot_type=CRATE&limit=30', 5000);
  const [input, setInput] = useState('');
  const [lotNo, setLotNo] = useState('');
  const trace = useQuery({
    queryKey: ['mes-lot-trace', lotNo],
    queryFn: () => get<LotTrace>(`/api/mes/lots/${encodeURIComponent(lotNo)}/trace`),
    enabled: lotNo !== '',
  });
  return (
    <div className="grid cols-2">
      <Card title="LOT 추적 (공작물 → 박스 → 적재함 → 출고)">
        <form
          className="form-row"
          onSubmit={(e) => {
            e.preventDefault();
            setLotNo(input.trim());
          }}
        >
          <Field label="LOT 번호">
            <input required value={input} onChange={(e) => setInput(e.target.value)} />
          </Field>
          <button className="btn-primary">추적</button>
        </form>
        {lotNo === '' ? (
          <p className="state">LOT 번호를 입력하거나 오른쪽 목록에서 고르세요.</p>
        ) : (
          <QueryState
            loading={trace.isLoading}
            error={trace.isError ? errorMessage(trace.error) : null}
          >
            {trace.data && (
              <>
                {trace.data.ancestors.length > 0 && (
                  <p>
                    <span className="muted small">상위(담고 있는) LOT: </span>
                    {trace.data.ancestors.map((a) => (
                      <button
                        key={a.lot_no}
                        type="button"
                        className="btn-sm"
                        onClick={() => {
                          setInput(a.lot_no);
                          setLotNo(a.lot_no);
                        }}
                      >
                        {label(a.lot_type)} {a.lot_no}
                      </button>
                    ))}
                  </p>
                )}
                <ul className="tree">
                  <LotTree node={trace.data.lot} />
                </ul>
                <p className="muted small">
                  출고 연결은 ERP 「출고」 탭의 LOT 열에서 같은 적재함 LOT 번호로 확인합니다.
                </p>
              </>
            )}
          </QueryState>
        )}
      </Card>
      <Card title="최근 적재함 LOT">
        <QueryState loading={lots.loading} error={lots.error} empty={lots.rows.length === 0}>
          <DataTable
            rows={lots.rows}
            rowKey={(r) => r.id}
            columns={[
              {
                head: 'LOT',
                cell: (r) => (
                  <button
                    type="button"
                    className="btn-sm"
                    onClick={() => {
                      setInput(r.lot_no);
                      setLotNo(r.lot_no);
                    }}
                  >
                    {r.lot_no}
                  </button>
                ),
              },
              { head: '수량', cell: (r) => fmtNum(r.qty), num: true },
              { head: '생성', cell: (r) => fmtTime(r.created_at) },
            ]}
          />
        </QueryState>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------- 품질
function QualityTab() {
  const rows = useList<Quality>('mes-quality', '/api/mes/quality');
  const [form, setForm] = useState({ defect_code: '', qty: 1, lot_no: '' });
  const add = useAction(
    (f: typeof form) => post('/api/mes/quality', { ...f, lot_no: f.lot_no || null }),
    ['mes-quality'],
  );
  const byCode = new Map<string, number>();
  for (const r of rows.rows) byCode.set(r.defect_code, (byCode.get(r.defect_code) ?? 0) + r.qty);
  return (
    <div className="grid cols-2">
      <Card title="불량 기록">
        <form
          className="form-row"
          onSubmit={(e) => {
            e.preventDefault();
            add.run(form);
          }}
        >
          <Field label="불량 코드">
            <input
              required
              value={form.defect_code}
              onChange={(e) => setForm({ ...form, defect_code: e.target.value })}
            />
          </Field>
          <Field label="수량">
            <input
              type="number"
              min={1}
              style={{ width: 80 }}
              value={form.qty}
              onChange={(e) => setForm({ ...form, qty: Number(e.target.value) })}
            />
          </Field>
          <Field label="LOT (선택)">
            <input
              value={form.lot_no}
              onChange={(e) => setForm({ ...form, lot_no: e.target.value })}
            />
          </Field>
          <button className="btn-primary" disabled={add.pending}>
            기록
          </button>
        </form>
        <ErrorNote message={add.error} />
        <QueryState loading={rows.loading} error={rows.error} empty={rows.rows.length === 0}>
          <DataTable
            rows={rows.rows}
            rowKey={(r) => r.id}
            columns={[
              { head: '시각', cell: (r) => fmtTime(r.ts) },
              { head: '불량 코드', cell: (r) => r.defect_code },
              { head: '수량', cell: (r) => fmtNum(r.qty), num: true },
            ]}
          />
        </QueryState>
      </Card>
      <Card title="불량 사유별 합계 (최근 기록)">
        {byCode.size === 0 ? (
          <p className="state">데이터 없음</p>
        ) : (
          <DataTable
            rows={[...byCode.entries()].sort((a, b) => b[1] - a[1])}
            rowKey={(r) => r[0]}
            columns={[
              { head: '불량 코드', cell: (r) => r[0] },
              { head: '수량', cell: (r) => fmtNum(r[1]), num: true },
            ]}
          />
        )}
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------- 설비·알람
function EquipmentTab() {
  const eq = useList<Equipment>('mes-equipment', '/api/mes/equipment');
  const alarms = useList<Alarm>('mes-alarms', '/api/mes/alarms?limit=50');
  const clear = useAction((id: number) => post(`/api/mes/alarms/${id}/clear`), ['mes-alarms']);
  const code = (id: number) => eq.rows.find((e) => e.id === id)?.code ?? `#${id}`;
  return (
    <div className="grid cols-2">
      <Card title="설비 상태">
        <QueryState loading={eq.loading} error={eq.error} empty={eq.rows.length === 0}>
          <DataTable
            rows={[...eq.rows]
              .filter((r) => parseCode(r.code))
              .sort(
                (a, b) =>
                  (parseCode(a.code)?.cell ?? 9) - (parseCode(b.code)?.cell ?? 9) || a.id - b.id,
              )}
            rowKey={(r) => r.id}
            columns={[
              { head: '설비', cell: (r) => `#${parseCode(r.code)?.cell ?? '-'}` },
              { head: '코드', cell: (r) => r.code },
              { head: '설비명', cell: (r) => equipmentName(r.code) },
              { head: '유형', cell: (r) => r.equipment_type },
              { head: '상태', cell: (r) => <Badge code={r.state} /> },
            ]}
          />
        </QueryState>
      </Card>
      <Card title="알람">
        <p className="muted small">
          여기서의 해제는 MES 알람 기록의 해제이며, 장비 인터락·비상정지 해제와는 무관합니다.
        </p>
        <ErrorNote message={clear.error} />
        <QueryState
          loading={alarms.loading}
          error={alarms.error}
          empty={alarms.rows.length === 0}
          emptyText="알람 없음"
        >
          <DataTable
            rows={alarms.rows}
            rowKey={(r) => r.id}
            columns={[
              { head: '발생', cell: (r) => fmtTime(r.raised_at) },
              { head: '설비', cell: (r) => code(r.equipment_id) },
              { head: '수준', cell: (r) => <Badge code={r.severity} /> },
              { head: '내용', cell: (r) => `${r.code} ${r.message}` },
              {
                head: '해제',
                cell: (r) =>
                  r.cleared_at ? (
                    fmtTime(r.cleared_at)
                  ) : (
                    <button
                      type="button"
                      className="btn-sm"
                      disabled={clear.pending}
                      onClick={() => clear.run(r.id)}
                    >
                      기록 해제
                    </button>
                  ),
              },
            ]}
          />
        </QueryState>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------- 정비
function MaintenanceTab() {
  const mos = useList<Maintenance>('mes-maintenance', '/api/mes/maintenance');
  const eq = useList<Equipment>('mes-equipment', '/api/mes/equipment', 15000);
  const alerts = useList<PdmAlert>('pdm-alerts', '/api/pdm/alerts');
  const [form, setForm] = useState({ equipment_code: '', description: '' });
  const add = useAction((f: typeof form) => post('/api/mes/maintenance', f), ['mes-maintenance']);
  const close = useAction(
    (id: number) => post(`/api/mes/maintenance/${id}/close`),
    ['mes-maintenance'],
  );
  const ack = useAction((id: number) => post(`/api/pdm/alerts/${id}/ack`), ['pdm-alerts']);
  const [latest, setLatest] = useState<AdviceRow | null>(null);
  const advise = useAction(
    (body: { alert_id?: number; equipment_code?: string }) =>
      post<AdviceRow>('/api/pdm/llm/advice', body),
    ['llm-advice'],
    setLatest,
  );
  const code = (id: number) => eq.rows.find((e) => e.id === id)?.code ?? `#${id}`;
  return (
    <div className="stack">
      <Card title="예지보전 알람">
        <ErrorNote message={ack.error} />
        <QueryState
          loading={alerts.loading}
          error={alerts.error}
          empty={alerts.rows.length === 0}
          emptyText="예지보전 알람 없음"
        >
          <DataTable
            rows={alerts.rows}
            rowKey={(r) => r.id}
            columns={[
              { head: '발생', cell: (r) => fmtTime(r.created_at) },
              { head: '설비', cell: (r) => r.equipment_code },
              { head: '수준', cell: (r) => <Badge code={r.level} /> },
              { head: '내용', cell: (r) => r.message },
              {
                head: '근거 특징',
                cell: (r) =>
                  (r.evidence ?? [])
                    .map((e) => `${label(e.feature)} (z=${e.z.toFixed(1)})`)
                    .join(', ') || '-',
              },
              { head: '정비 오더', cell: (r) => r.maintenance_order_no ?? '-' },
              { head: '상태', cell: (r) => <Badge code={r.status} /> },
              {
                head: '',
                cell: (r) => (
                  <button
                    type="button"
                    className="btn-sm"
                    disabled={advise.pending}
                    onClick={() => advise.run({ alert_id: r.id })}
                  >
                    AI 권고
                  </button>
                ),
              },
              {
                head: '',
                cell: (r) =>
                  r.status === 'OPEN' ? (
                    <button
                      type="button"
                      className="btn-sm"
                      disabled={ack.pending}
                      onClick={() => ack.run(r.id)}
                    >
                      확인
                    </button>
                  ) : null,
              },
            ]}
          />
        </QueryState>
      </Card>
      <AdviceCard
        latest={latest}
        pending={advise.pending}
        error={advise.error}
        onAsk={(c) => advise.run({ equipment_code: c })}
      />
      <Card title="정비 오더">
        <form
          className="form-row"
          onSubmit={(e) => {
            e.preventDefault();
            add.run(form);
          }}
        >
          <Field label="설비">
            <select
              required
              value={form.equipment_code}
              onChange={(e) => setForm({ ...form, equipment_code: e.target.value })}
            >
              <option value="">선택</option>
              {eq.rows.map((e) => (
                <option key={e.id} value={e.code}>
                  {e.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="내용">
            <input
              required
              style={{ width: 280 }}
              value={form.description}
              onChange={(e) => setForm({ ...form, description: e.target.value })}
            />
          </Field>
          <button className="btn-primary" disabled={add.pending}>
            정비 오더 등록
          </button>
        </form>
        <ErrorNote message={add.error ?? close.error} />
        <QueryState loading={mos.loading} error={mos.error} empty={mos.rows.length === 0}>
          <DataTable
            rows={mos.rows}
            rowKey={(r) => r.id}
            columns={[
              { head: '정비번호', cell: (r) => r.mo_no },
              { head: '설비', cell: (r) => code(r.equipment_id) },
              { head: '출처', cell: (r) => (r.source === 'PDM_ALERT' ? '예지보전' : '수동') },
              { head: '내용', cell: (r) => r.description },
              { head: '상태', cell: (r) => <Badge code={r.status} /> },
              { head: '등록', cell: (r) => fmtTime(r.created_at) },
              {
                head: '',
                cell: (r) =>
                  r.status !== 'CLOSED' ? (
                    <button
                      type="button"
                      className="btn-sm"
                      disabled={close.pending}
                      onClick={() => close.run(r.id)}
                    >
                      종료
                    </button>
                  ) : (
                    fmtTime(r.closed_at)
                  ),
              },
            ]}
          />
        </QueryState>
      </Card>
    </div>
  );
}

const MODULES = [
  { id: 'pro', label: '생산오더 · 공정', icon: '⚑' },
  { id: 'dispatch', label: '디스패치 보드', icon: '▦' },
  { id: 'wo', label: '작업지시', icon: '▤' },
  { id: 'results', label: '생산 실적', icon: '✔' },
  { id: 'lots', label: 'LOT 추적', icon: '⛓' },
  { id: 'quality', label: '품질', icon: '◎' },
  { id: 'equipment', label: '설비 · 알람', icon: '⚙' },
  { id: 'maintenance', label: '정비 · 예지보전', icon: '🔧' },
  { id: 'master', label: '기준정보 · 가져오기', icon: '⇩' },
  { id: 'graph', label: 'ERP↔MES 연동', icon: '⇄' },
] as const;
type ModuleId = (typeof MODULES)[number]['id'];

export function MesPage() {
  const [params, setParams] = useSearchParams();
  const raw = params.get('m');
  const m: ModuleId = MODULES.some((x) => x.id === raw) ? (raw as ModuleId) : 'dispatch';
  const go = (id: string) =>
    setParams(
      (p) => {
        p.set('m', id);
        return p;
      },
      { replace: true },
    );
  const title = MODULES.find((x) => x.id === m)!.label;
  const embed = useEmbed();
  return (
    <div className="module-layout">
      <ModuleNav title="MES" modules={MODULES} value={m} onChange={go} />
      <div className="module-body">
        <div className="page-head">
          <h1>MES · {title}</h1>
          <Link className="btn-sm" to="/ai-plan">
            ✦ AI 로 생산계획 구성하기
          </Link>
        </div>
        {m === 'pro' && <MesOrdersModule />}
        {m === 'dispatch' && <DispatchBoard />}
        {m === 'master' && <MesMasterModule />}
        {m === 'wo' && <WorkOrdersTab />}
        {m === 'results' && <ResultsTab />}
        {m === 'lots' && <LotsTab />}
        {m === 'quality' && <QualityTab />}
        {m === 'equipment' && <EquipmentTab />}
        {m === 'maintenance' && <MaintenanceTab />}
        {m === 'graph' && <IntegrationGraph />}
      </div>
      {/* AI 도우미는 개별 창에서만(2분할 안에서는 숨김) */}
      {!embed && <AssistantDock channel="MES" />}
    </div>
  );
}
