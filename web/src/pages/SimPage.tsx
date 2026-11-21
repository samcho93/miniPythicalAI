// 가상 고장 시뮬레이터(실습용): 설비별 무작위(블라인드) 고장 · 수동 고장 · 가상 하드웨어 스위치 · 이력.
// 무작위 고장은 서버가 시드 없는 난수로 유형 · 강도 · 진행 속도 · 발생 시각을 정해 예측할 수 없습니다.
// 실제 장비 모드(HW_MODE=real)에는 이 화면의 기능이 없습니다.
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { Card, ErrorNote, Field, QueryState, ToneBadge } from '../components/ui';
import { del, errorMessage, get, post } from '../lib/api';
import { fmtTime, label } from '../lib/format';
import { useAction } from '../lib/hooks';
import { equipmentName, parseCode } from '../twin/cells';
import type { CellBrief } from '../twin/types';

interface Fault {
  id: number;
  equipment_code: string;
  fault_type: string | null;
  severity: number | null;
  started_at: string;
  ended_at: string | null;
  source?: string;
  ramp_s?: number | null;
  blind?: boolean;
}
const FAULT_TYPES = ['imbalance', 'bearing', 'belt', 'vacuum_leak', 'pad_contamination'];
const IO_SIGNALS = [
  { id: 'estop', okText: '비상정지 버튼: 정상', badText: '비상정지 버튼: 눌림' },
  { id: 'door', okText: '안전 도어: 닫힘', badText: '안전 도어: 열림' },
  { id: 'air', okText: '에어 공급: 정상', badText: '에어 공급: 차단' },
  { id: 'ur_protective', okText: 'UR 보호정지: 없음', badText: 'UR 보호정지: 발생' },
];
const SOURCE_KO: Record<string, string> = {
  manual: '수동',
  random: '무작위',
  scheduled: '무작위 열화',
};

function CellSwitches({ cell }: { cell: number }) {
  const io = useQuery({
    queryKey: ['sim-io', cell],
    queryFn: () => get<Record<string, boolean>>(`/sim/io?cell=${cell}`),
    refetchInterval: 3000,
  });
  const plan = useQuery({
    queryKey: ['sim-maintenance-plan', cell],
    queryFn: () =>
      get<{ enabled: boolean; next_in_s: number | null; generated: number }>(
        `/sim/maintenance-plan?cell=${cell}`,
      ),
    refetchInterval: 5000,
  });
  const setIo = useAction(
    (a: { signal: string; value: boolean }) => post('/sim/io', { ...a, cell }),
    ['sim-io'],
  );
  // ur_protective 만 true 가 "발생"이고, 나머지는 true 가 "정상"입니다.
  const isOk = (id: string, v: boolean) => (id === 'ur_protective' ? !v : v);
  return (
    <>
      <div className="cmd-row">
        {IO_SIGNALS.map((sig) => {
          const v = io.data?.[sig.id];
          if (v === undefined) return null;
          const ok = isOk(sig.id, v);
          return (
            <button
              key={sig.id}
              type="button"
              className="btn-sm"
              aria-pressed={!ok}
              disabled={setIo.pending}
              onClick={() => setIo.run({ signal: sig.id, value: !v })}
            >
              {ok ? `✔ ${sig.okText}` : `✖ ${sig.badText}`}
            </button>
          );
        })}
      </div>
      <ErrorNote message={setIo.error ?? (io.isError ? errorMessage(io.error) : null)} />
      {plan.data && (
        <p className="muted small" data-testid="maintenance-plan">
          무작위 열화(유지보수 포인트):{' '}
          {plan.data.enabled
            ? `켜짐 · 지금까지 ${plan.data.generated}건 (정비 오더를 완료하면 해소)`
            : '꺼짐'}
        </p>
      )}
    </>
  );
}

export function SimPage() {
  const cells = useQuery({
    queryKey: ['line-cells'],
    queryFn: () => get<CellBrief[]>('/api/line/cells'),
    refetchInterval: 5000,
  });
  const faults = useQuery({
    queryKey: ['sim-faults'],
    queryFn: () => get<Fault[]>('/sim/faults?limit=100'),
    refetchInterval: 3000,
  });
  const pending = useQuery({
    queryKey: ['sim-pending'],
    queryFn: () => get<{ count: number }>('/sim/faults/pending'),
    refetchInterval: 3000,
  });
  const active = (cells.data ?? []).filter((c) => c.active);

  const [rnd, setRnd] = useState({ cell: '', target: '', min: 10, max: 180, blind: true });
  const [rndMsg, setRndMsg] = useState<string | null>(null);
  const random = useAction(
    () =>
      post<{ message: string }>('/sim/faults/random', {
        cell: rnd.cell ? Number(rnd.cell) : null,
        target: rnd.target || null,
        blind: rnd.blind,
        window_s: [rnd.min, rnd.max],
      }),
    ['sim-pending', 'sim-faults'],
    (r) => setRndMsg(r.message),
  );
  const [man, setMan] = useState({
    cell: 1,
    fault_type: 'bearing',
    severity: 0.6,
    duration_s: 120,
  });
  const inject = useAction(
    () =>
      post('/sim/faults', {
        ...man,
        duration_s: man.duration_s > 0 ? man.duration_s : null,
      }),
    ['sim-faults'],
  );
  const end = useAction((id: number) => del(`/sim/faults/${id}`), ['sim-faults']);
  const reveal = useAction((id: number) => post(`/sim/faults/${id}/reveal`), ['sim-faults']);

  const list = faults.data ?? [];
  const openBy = (cell: number) =>
    list.filter((f) => !f.ended_at && parseCode(f.equipment_code)?.cell === cell);

  return (
    <div>
      <div className="page-head">
        <h1>가상 고장 시뮬레이터</h1>
      </div>
      <p className="muted small">
        실습용 가상 고장 · 가상 하드웨어 스위치입니다. 무작위 고장은 설비 · 대상만 고르면 유형 ·
        강도 · 진행 속도 · 발생 시각을 서버가 시드 없는 난수로 정하고, 블라인드면 정비로 해소하거나
        공개하기 전까지 내용이 숨겨집니다 — 예지보전 대시보드와 'AI 로 분석하기'로 찾아내 보세요.
      </p>
      <QueryState
        loading={cells.isLoading}
        error={cells.isError ? errorMessage(cells.error) : null}
      >
        <Card title="무작위 고장 만들기">
          <div className="form-row">
            <Field label="설비">
              <select value={rnd.cell} onChange={(e) => setRnd({ ...rnd, cell: e.target.value })}>
                <option value="">무작위</option>
                {active.map((c) => (
                  <option key={c.cell_no} value={c.cell_no}>
                    설비 #{c.cell_no}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="대상">
              <select
                value={rnd.target}
                onChange={(e) => setRnd({ ...rnd, target: e.target.value })}
              >
                <option value="">무작위</option>
                <option value="CONV">컨베이어</option>
                <option value="DELTA">델타 로봇</option>
              </select>
            </Field>
            <Field label="발생 시각(지금부터 초)">
              <span className="inline">
                <input
                  type="number"
                  min={0}
                  max={3600}
                  style={{ width: 70 }}
                  value={rnd.min}
                  onChange={(e) => setRnd({ ...rnd, min: Number(e.target.value) })}
                />
                ~
                <input
                  type="number"
                  min={0}
                  max={3600}
                  style={{ width: 70 }}
                  value={rnd.max}
                  onChange={(e) => setRnd({ ...rnd, max: Number(e.target.value) })}
                />
              </span>
            </Field>
            <label className="check">
              <input
                type="checkbox"
                checked={rnd.blind}
                onChange={(e) => setRnd({ ...rnd, blind: e.target.checked })}
              />{' '}
              블라인드(내용 숨김)
            </label>
            <button
              type="button"
              className="btn-primary"
              disabled={random.pending || active.length === 0}
              onClick={() => random.run(undefined)}
            >
              🎲 무작위 고장 예약
            </button>
          </div>
          <ErrorNote message={random.error} />
          {rndMsg && <p className="small">{rndMsg}</p>}
          <p className="small muted">
            예약 대기 {pending.data?.count ?? 0}건 (어느 설비인지는 알려 주지 않습니다)
          </p>
        </Card>

        <div className="grid cols-2">
          {active.map((c) => {
            const open = openBy(c.cell_no);
            const hidden = open.filter((f) => f.fault_type === null).length;
            return (
              <Card key={c.cell_no} title={`설비 #${c.cell_no} · ${label(c.state)}`}>
                <p className="small">
                  {open.length === 0 ? (
                    <ToneBadge tone="ok" icon="●">
                      진행 중인 고장 없음
                    </ToneBadge>
                  ) : (
                    <ToneBadge tone="warn" icon="▲">
                      진행 중 {open.length}건{hidden ? ` (비공개 ${hidden})` : ''}
                    </ToneBadge>
                  )}
                </p>
                <h3 className="small">가상 하드웨어 스위치</h3>
                <CellSwitches cell={c.cell_no} />
              </Card>
            );
          })}
        </div>

        <Card title="고장 · 열화 이력 (라벨의 출처)">
          <QueryState
            loading={faults.isLoading}
            error={faults.isError ? errorMessage(faults.error) : null}
            empty={list.length === 0}
            emptyText="아직 고장 이력이 없습니다."
          >
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>#</th>
                    <th>설비</th>
                    <th>출처</th>
                    <th>유형</th>
                    <th className="num">강도</th>
                    <th>시작</th>
                    <th>종료</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {list.map((f) => (
                    <tr key={f.id}>
                      <td>{f.id}</td>
                      <td>{equipmentName(f.equipment_code)}</td>
                      <td>{SOURCE_KO[f.source ?? 'manual'] ?? f.source}</td>
                      <td>{f.fault_type ? label(f.fault_type) : '🔒 비공개'}</td>
                      <td className="num">
                        {f.severity === null ? '?' : f.severity.toFixed(2)}
                        {f.ramp_s ? ` (${Math.round(f.ramp_s / 60)}분 진행)` : ''}
                      </td>
                      <td>{fmtTime(f.started_at)}</td>
                      <td>{f.ended_at ? fmtTime(f.ended_at) : '진행 중'}</td>
                      <td className="cmd-row">
                        {f.fault_type === null && (
                          <button
                            type="button"
                            className="btn-sm"
                            onClick={() => {
                              if (window.confirm('블라인드 고장 내용을 공개할까요? (감사 기록)'))
                                reveal.run(f.id);
                            }}
                          >
                            공개
                          </button>
                        )}
                        {!f.ended_at && (
                          <button type="button" className="btn-sm" onClick={() => end.run(f.id)}>
                            종료
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </QueryState>
          <ErrorNote message={end.error ?? reveal.error} />
        </Card>

        <details className="card">
          <summary>
            <strong>수동 고장 주입 (교수자 · 시연용)</strong>
          </summary>
          <form
            className="form-row"
            onSubmit={(e) => {
              e.preventDefault();
              inject.run(undefined);
            }}
          >
            <Field label="설비">
              <select
                value={man.cell}
                onChange={(e) => setMan({ ...man, cell: Number(e.target.value) })}
              >
                {active.map((c) => (
                  <option key={c.cell_no} value={c.cell_no}>
                    설비 #{c.cell_no}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="고장 유형">
              <select
                value={man.fault_type}
                onChange={(e) => setMan({ ...man, fault_type: e.target.value })}
              >
                {FAULT_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {label(t)}
                  </option>
                ))}
              </select>
            </Field>
            <Field label={`강도 ${man.severity.toFixed(1)}`}>
              <input
                type="range"
                min={0.1}
                max={1}
                step={0.1}
                value={man.severity}
                onChange={(e) => setMan({ ...man, severity: Number(e.target.value) })}
              />
            </Field>
            <Field label="지속(초, 0=계속)">
              <input
                type="number"
                min={0}
                style={{ width: 80 }}
                value={man.duration_s}
                onChange={(e) => setMan({ ...man, duration_s: Number(e.target.value) })}
              />
            </Field>
            <button className="btn-primary" disabled={inject.pending}>
              고장 주입
            </button>
          </form>
          <ErrorNote message={inject.error} />
        </details>
      </QueryState>
    </div>
  );
}
