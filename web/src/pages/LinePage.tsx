import { useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Badge, Card, ConfirmDialog, ErrorNote, Field, ToneBadge } from '../components/ui';
import { del, errorMessage, get, post } from '../lib/api';
import { fmtNum, fmtTime, label, statusMeta } from '../lib/format';
import { useAction, useEmbed, useFlag, usePageVisible } from '../lib/hooks';
import { DEFAULT_LINE_CONFIG, mergeLineConfig } from '../twin/config';
import { isWebglAvailable, TwinScene, VIEW_PRESETS, type EquipmentLabel } from '../twin/Scene';
import { equipmentLevel } from '../twin/sceneState';
import { CAM_H, CAM_W, drawCameraA, drawCameraB } from '../twin/syntheticCamera';
import type { LineConfig, LineSnapshot, PdmLevel, SensorValue } from '../twin/types';
import { useLineSnapshots, type ConnStatus } from '../twin/useLineSnapshots';

const EQUIPMENT_NAMES: Record<string, string> = {
  'CONV-01': '공급 컨베이어',
  'DELTA-01': '델타 로봇',
  'UR3-01': 'UR3 협동로봇',
  'CAM-A': '카메라 A (공작물 검출)',
  'CAM-B': '카메라 B (예지보전)',
  'AIR-01': '공압 유닛',
};

const sensorText = (s: SensorValue) =>
  `${label(s.metric)} ${fmtNum(s.value, Math.abs(s.value) < 10 ? 2 : 1)} ${s.unit}`;

function buildLabels(snap: LineSnapshot | null): Record<string, EquipmentLabel> {
  const out: Record<string, EquipmentLabel> = {};
  for (const code of Object.keys(EQUIPMENT_NAMES)) {
    const level: PdmLevel = snap ? equipmentLevel(snap, code) : 'NORMAL';
    const sensors = snap?.sensors.filter((s) => s.equipment_code === code) ?? [];
    const alert = snap?.pdm.alerts.find((a) => a.equipment_code === code);
    out[code] = {
      title: code,
      lines: sensors.slice(0, 3).map(sensorText),
      level,
      bubble: alert?.message,
    };
  }
  return out;
}

// ---------------------------------------------------------------- 연결 상태
function ConnBadge({ status, lagMs }: { status: ConnStatus; lagMs: number | null }) {
  const stale = lagMs !== null && lagMs > 3000;
  if (status === 'mock')
    return (
      <ToneBadge tone="info" icon="◆">
        목(mock) 데이터
      </ToneBadge>
    );
  if (status === 'open' && !stale)
    return (
      <ToneBadge tone="ok" icon="●">
        실시간 연결
      </ToneBadge>
    );
  if (status === 'open')
    return (
      <ToneBadge tone="warn" icon="▲">
        수신 지연
      </ToneBadge>
    );
  if (status === 'connecting')
    return (
      <ToneBadge tone="warn" icon="…">
        연결 중
      </ToneBadge>
    );
  return (
    <ToneBadge tone="bad" icon="✖">
      연결 끊김 · 재연결 시도 중
    </ToneBadge>
  );
}

// ---------------------------------------------------------------- 명령
const COMMANDS = [
  { id: 'start', label: '기동', text: '라인 자동운전을 시작합니다.' },
  { id: 'pause', label: '일시정지', text: '라인을 일시정지합니다.' },
  { id: 'resume', label: '재개', text: '일시정지된 라인을 다시 운전합니다.' },
  { id: 'stop', label: '정지', text: '라인 자동운전을 정지합니다.', danger: true },
  {
    id: 'reset',
    label: '리셋',
    text: '이상 상태를 리셋합니다. 원인이 남아 있으면 리셋되지 않습니다.',
  },
] as const;
type CommandId = (typeof COMMANDS)[number]['id'];

function CommandPanel({ snap, disabled }: { snap: LineSnapshot | null; disabled: boolean }) {
  const [pending, setPending] = useState<CommandId | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const send = useAction(
    (command: CommandId) =>
      post<{ accepted: boolean; command: string; audit_id: number }>('/api/line/commands', {
        command,
        confirm: true,
      }),
    [],
    (r) => setDone(`명령 접수: ${r.command} (감사 로그 #${r.audit_id})`),
  );
  const cmd = COMMANDS.find((c) => c.id === pending);
  const real = snap?.hw_mode === 'real';
  return (
    <Card title="상위 명령">
      <div className="cmd-row">
        {COMMANDS.map((c) => (
          <button
            key={c.id}
            type="button"
            disabled={disabled || send.pending}
            className={'danger' in c ? 'btn-danger' : c.id === 'start' ? 'btn-primary' : undefined}
            onClick={() => {
              setDone(null);
              send.reset();
              setPending(c.id);
            }}
          >
            {c.label}
          </button>
        ))}
      </div>
      <p className="muted small">
        명령은 확인 후 전송되며 감사 로그에 남습니다. 비상정지·인터락은 현장 하드웨어가 담당하고,
        로봇 조깅·티칭은 팬던트에서만 합니다.
      </p>
      {disabled && <p className="state small">목(mock) 모드에서는 명령을 보내지 않습니다.</p>}
      {done && !send.error && <p className="state small">✔ {done}</p>}
      <ErrorNote message={send.error} />
      <ConfirmDialog
        open={pending !== null}
        title={`${cmd?.label ?? ''} 명령을 보낼까요?`}
        confirmLabel={`${cmd?.label ?? ''} 전송`}
        danger={cmd !== undefined && 'danger' in cmd}
        onCancel={() => setPending(null)}
        onConfirm={() => {
          if (pending) send.run(pending);
          setPending(null);
        }}
      >
        <p>{cmd?.text}</p>
        {real && (
          <p className="state-error">
            ⚠ 실제 장비 모드입니다. 장비 주변에 사람이 없는지 확인한 뒤 전송하세요.
          </p>
        )}
      </ConfirmDialog>
    </Card>
  );
}

// ---------------------------------------------------------------- 상태 패널
function Lamp({ on, color, text }: { on: boolean; color: string; text: string }) {
  return (
    <span className={on ? `lamp on ${color}` : 'lamp'}>
      <i aria-hidden="true" />
      {text} {on ? '켜짐' : '꺼짐'}
    </span>
  );
}

function OkBadge({ ok, okText, badText }: { ok: boolean; okText: string; badText: string }) {
  return ok ? (
    <ToneBadge tone="ok" icon="✔">
      {okText}
    </ToneBadge>
  ) : (
    <ToneBadge tone="bad" icon="✖">
      {badText}
    </ToneBadge>
  );
}

function StatusPanel({ snap, cfg }: { snap: LineSnapshot; cfg: LineConfig }) {
  const c = snap.line.counters;
  const il = snap.line.interlocks;
  return (
    <>
      <Card title="PLC 상태 · 카운터">
        <div className="lamps" style={{ marginBottom: 8 }}>
          <Badge code={snap.line.state} />
          <span className="muted small">{snap.line.auto_mode ? '자동' : '수동'} 모드</span>
          {snap.line.error_code !== 0 && (
            <span className="state-error">
              ⚠ E{snap.line.error_code} {snap.line.error_text}
            </span>
          )}
        </div>
        <div className="lamps" style={{ marginBottom: 8 }} aria-label="스택라이트">
          <Lamp on={snap.line.lamps.green} color="green" text="녹" />
          <Lamp on={snap.line.lamps.yellow} color="yellow" text="황" />
          <Lamp on={snap.line.lamps.red} color="red" text="적" />
          <span className={snap.line.lamps.buzzer ? 'lamp on' : 'lamp'}>
            {snap.line.lamps.buzzer ? '🔔 부저 울림' : '부저 꺼짐'}
          </span>
        </div>
        <dl className="kv">
          <dt>투입</dt>
          <dd>{fmtNum(c.infeed)}</dd>
          <dt>양품</dt>
          <dd>{fmtNum(c.good)}</dd>
          <dt>불량·미픽</dt>
          <dd>{fmtNum(c.defect)}</dd>
          <dt>박스 내 수량</dt>
          <dd>
            {c.box_count} / {cfg.BOX_CAPACITY} <Badge code={snap.box.station_state} />
          </dd>
          <dt>적재함 박스 수</dt>
          <dd>
            {c.crate_count} / {c.crate_target} <Badge code={snap.crate.state} />
          </dd>
          <dt>출고된 적재함</dt>
          <dd>{fmtNum(c.crates_shipped)}</dd>
          <dt>컨베이어</dt>
          <dd>
            {snap.conveyor.running ? '▶ 운전' : '■ 정지'} · {fmtNum(snap.conveyor.speed_mps * 1000)}{' '}
            mm/s
          </dd>
          <dt>엔코더</dt>
          <dd>{fmtNum(snap.conveyor.encoder)}</dd>
        </dl>
      </Card>
      <Card title="안전 · 인터락 (읽기 전용)">
        <div className="lamps">
          <OkBadge ok={il.estop_ok} okText="비상정지 정상" badText="비상정지 눌림" />
          <OkBadge ok={il.door_ok} okText="안전 도어 닫힘" badText="안전 도어 열림" />
          <OkBadge ok={il.air_ok} okText="에어압 정상" badText="에어압 저하" />
          <OkBadge ok={!il.ur_protective_stop} okText="UR 정상" badText="UR 보호정지" />
        </div>
      </Card>
    </>
  );
}

function SensorPanel({ snap }: { snap: LineSnapshot }) {
  const groups = new Map<string, SensorValue[]>();
  for (const s of snap.sensors)
    groups.set(s.equipment_code, [...(groups.get(s.equipment_code) ?? []), s]);
  return (
    <Card title="센서 실시간 값">
      {groups.size === 0 && <p className="state">데이터 없음</p>}
      {[...groups.entries()].map(([code, list]) => (
        <div key={code} style={{ marginBottom: 6 }}>
          <strong className="small">
            {EQUIPMENT_NAMES[code] ?? code} <Badge code={equipmentLevel(snap, code)} />
          </strong>
          <dl className="kv">
            {list.map((s) => (
              <SensorRow key={s.metric} s={s} />
            ))}
          </dl>
        </div>
      ))}
    </Card>
  );
}

function SensorRow({ s }: { s: SensorValue }) {
  const m = statusMeta(s.status);
  return (
    <>
      <dt>{label(s.metric)}</dt>
      <dd>
        {s.status !== 'NORMAL' && (
          <span className={`badge tone-${m.tone}`}>
            {m.icon} {m.label}
          </span>
        )}{' '}
        {fmtNum(s.value, Math.abs(s.value) < 10 ? 3 : 1)} {s.unit}
      </dd>
    </>
  );
}

function PendantPanel({ snap }: { snap: LineSnapshot }) {
  const ur = snap.ur;
  return (
    <Card title="UR 가상 팬던트 (읽기 전용)">
      <div className="lamps" style={{ marginBottom: 6 }}>
        <Badge code={ur.program_state} />
        <Badge code={ur.safety} />
        {ur.busy && (
          <ToneBadge tone="info" icon="⟳">
            적재 동작 중
          </ToneBadge>
        )}
      </div>
      <dl className="kv">
        <dt>프로그램</dt>
        <dd>{ur.program_name || '-'}</dd>
        {ur.joints.map((q, i) => (
          <JointRow key={i} i={i} q={q} cur={ur.joint_currents[i]} temp={ur.joint_temps[i]} />
        ))}
      </dl>
      <p className="muted small">티칭·조깅은 물리 팬던트에서만 할 수 있습니다.</p>
    </Card>
  );
}

const JOINT_NAMES = ['베이스', '숄더', '엘보', '손목 1', '손목 2', '손목 3'];

function JointRow(props: { i: number; q: number; cur?: number; temp?: number }) {
  return (
    <>
      <dt>
        J{props.i + 1} {JOINT_NAMES[props.i]}
      </dt>
      <dd>
        {((props.q * 180) / Math.PI).toFixed(1)}° · {fmtNum(props.cur, 2)} A ·{' '}
        {fmtNum(props.temp, 1)} °C
      </dd>
    </>
  );
}

// ---------------------------------------------------------------- 시뮬레이터
interface Fault {
  id: number;
  equipment_code: string;
  fault_type: string;
  severity: number;
  started_at: string;
  ended_at: string | null;
  source?: string;
  ramp_s?: number | null;
}
const FAULT_TYPES = ['imbalance', 'bearing', 'belt', 'vacuum_leak', 'pad_contamination'];
const IO_SIGNALS = [
  { id: 'estop', okText: '비상정지 버튼: 정상', badText: '비상정지 버튼: 눌림' },
  { id: 'door', okText: '안전 도어: 닫힘', badText: '안전 도어: 열림' },
  { id: 'air', okText: '에어 공급: 정상', badText: '에어 공급: 차단' },
  { id: 'ur_protective', okText: 'UR 보호정지: 없음', badText: 'UR 보호정지: 발생' },
];

function SimPanel() {
  const faults = useQuery({
    queryKey: ['sim-faults'],
    queryFn: () => get<Fault[]>('/sim/faults'),
    refetchInterval: 3000,
  });
  const io = useQuery({
    queryKey: ['sim-io'],
    queryFn: () => get<Record<string, boolean>>('/sim/io'),
    refetchInterval: 3000,
  });
  const plan = useQuery({
    queryKey: ['sim-maintenance-plan'],
    queryFn: () =>
      get<{ enabled: boolean; next_in_s: number | null; generated: number }>(
        '/sim/maintenance-plan',
      ),
    refetchInterval: 5000,
  });
  const [form, setForm] = useState({ fault_type: 'bearing', severity: 0.6, duration_s: 120 });
  const inject = useAction(
    (f: typeof form) =>
      post('/sim/faults', { ...f, duration_s: f.duration_s > 0 ? f.duration_s : null }),
    ['sim-faults'],
  );
  const end = useAction((id: number) => del(`/sim/faults/${id}`), ['sim-faults']);
  const setIo = useAction(
    (a: { signal: string; value: boolean }) => post('/sim/io', a),
    ['sim-io'],
  );
  const active = (faults.data ?? []).filter((f) => !f.ended_at);
  // ur_protective 만 true 가 "발생"이고, 나머지는 true 가 "정상"입니다.
  const isOk = (id: string, v: boolean) => (id === 'ur_protective' ? !v : v);

  return (
    <Card title="시뮬레이터 (실습용)">
      {faults.isError && !faults.data ? (
        <p className="state state-error">⚠ 연결 끊김 — {errorMessage(faults.error)}</p>
      ) : (
        <>
          <form
            className="form-row"
            onSubmit={(e) => {
              e.preventDefault();
              inject.run(form);
            }}
          >
            <Field label="고장 유형">
              <select
                value={form.fault_type}
                onChange={(e) => setForm({ ...form, fault_type: e.target.value })}
              >
                {FAULT_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {label(t)}
                  </option>
                ))}
              </select>
            </Field>
            <Field label={`강도 ${form.severity.toFixed(1)}`}>
              <input
                type="range"
                min={0.1}
                max={1}
                step={0.1}
                value={form.severity}
                onChange={(e) => setForm({ ...form, severity: Number(e.target.value) })}
              />
            </Field>
            <Field label="지속(초, 0=계속)">
              <input
                type="number"
                min={0}
                style={{ width: 80 }}
                value={form.duration_s}
                onChange={(e) => setForm({ ...form, duration_s: Number(e.target.value) })}
              />
            </Field>
            <button className="btn-primary" disabled={inject.pending}>
              고장 주입
            </button>
          </form>
          <ErrorNote message={inject.error ?? end.error ?? setIo.error} />
          {plan.data && (
            <p className="muted small" data-testid="maintenance-plan">
              무작위 유지보수 포인트:{' '}
              {plan.data.enabled
                ? `켜짐 · 지금까지 ${plan.data.generated}건 · 다음 발생 ${
                    plan.data.next_in_s === null
                      ? '-'
                      : `약 ${Math.ceil(plan.data.next_in_s / 60)}분 후`
                  } (정비 오더를 완료하면 해당 설비 열화가 해소됩니다)`
                : '꺼짐 (config/line.yaml maintenance_sim.enabled)'}
            </p>
          )}
          {active.length === 0 ? (
            <p className="state small">주입 중인 고장 없음</p>
          ) : (
            <ul className="list">
              {active.map((f) => (
                <li key={f.id}>
                  <ToneBadge tone="warn" icon="▲">
                    {label(f.fault_type)}
                  </ToneBadge>
                  <span className="grow small">
                    {f.source === 'scheduled' ? '무작위 열화 · ' : ''}
                    {f.equipment_code} · 강도 {f.severity.toFixed(1)}
                    {f.ramp_s ? `(${Math.round(f.ramp_s / 60)}분에 걸쳐)` : ''} ·{' '}
                    {fmtTime(f.started_at)}
                  </span>
                  <button type="button" className="btn-sm" onClick={() => end.run(f.id)}>
                    종료
                  </button>
                </li>
              ))}
            </ul>
          )}
          <h3 style={{ margin: '10px 0 6px' }}>가상 스위치</h3>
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
          <p className="muted small">
            시뮬레이터 안의 가상 하드웨어 스위치입니다. 실제 장비 모드에는 이 패널이 없습니다.
          </p>
        </>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------- 카메라 PiP
interface CameraInfo {
  id: string;
  name: string;
  equipment_code: string;
  stream_url: string;
  snapshot_url: string;
}
const DEFAULT_CAMERAS: CameraInfo[] = [
  {
    id: 'a',
    name: '카메라 A · 검출',
    equipment_code: 'CAM-A',
    stream_url: '/api/line/cameras/a/stream',
    snapshot_url: '/api/line/cameras/a/snapshot',
  },
  {
    id: 'b',
    name: '카메라 B · 예지보전',
    equipment_code: 'CAM-B',
    stream_url: '/api/line/cameras/b/stream',
    snapshot_url: '/api/line/cameras/b/snapshot',
  },
];

/** 목 모드 · 정적 데모: 라인 스냅샷으로 그린 합성 카메라 영상. */
function SyntheticCamera(props: {
  id: string;
  snap: LineSnapshot | null;
  cfg: LineConfig;
  name: string;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const ctx = ref.current?.getContext('2d');
    if (!ctx || !props.snap) return;
    if (props.id === 'a') drawCameraA(ctx, props.snap, props.cfg);
    else drawCameraB(ctx, props.snap, props.cfg);
  }, [props.id, props.snap, props.cfg]);
  if (!props.snap) return <span className="pip-empty">영상 대기 중</span>;
  return (
    <canvas
      ref={ref}
      width={CAM_W}
      height={CAM_H}
      role="img"
      aria-label={`${props.name} 합성 영상`}
    />
  );
}

function CameraPip(props: {
  cam: CameraInfo;
  mock: boolean;
  snap: LineSnapshot | null;
  cfg: LineConfig;
  active: boolean;
  onSelect: () => void;
}) {
  const [failed, setFailed] = useState(false);
  return (
    <button
      type="button"
      className={props.active ? 'pip active' : 'pip'}
      onClick={props.onSelect}
      title="3D 장면에서 이 카메라 위치를 강조합니다"
    >
      <span className="pip-title">
        <span>{props.cam.name}</span>
        <span>{props.active ? '◉ 3D 연결' : '○'}</span>
      </span>
      {props.mock ? (
        <SyntheticCamera
          id={props.cam.id}
          snap={props.snap}
          cfg={props.cfg}
          name={props.cam.name}
        />
      ) : failed ? (
        <span className="pip-empty">영상 연결 끊김</span>
      ) : (
        <img
          src={props.cam.stream_url}
          alt={`${props.cam.name} 영상`}
          onError={() => setFailed(true)}
        />
      )}
    </button>
  );
}

// ---------------------------------------------------------------- 상세 패널
interface LineEvent {
  ts: string;
  type: string;
  equipment_code: string | null;
  message: string;
}

function DetailPanel(props: {
  code: string;
  snap: LineSnapshot | null;
  mock: boolean;
  onClose: () => void;
}) {
  const { code, snap } = props;
  const events = useQuery({
    queryKey: ['line-events'],
    queryFn: () => get<LineEvent[]>('/api/line/events?limit=50'),
    refetchInterval: 5000,
    enabled: !props.mock,
  });
  const sensors = snap?.sensors.filter((s) => s.equipment_code === code) ?? [];
  const alerts = snap?.pdm.alerts.filter((a) => a.equipment_code === code) ?? [];
  const history = (events.data ?? []).filter((e) => e.equipment_code === code).slice(0, 8);
  return (
    <Card
      title={
        <>
          {EQUIPMENT_NAMES[code] ?? code} <span className="muted small">{code}</span>{' '}
          {snap && <Badge code={equipmentLevel(snap, code)} />}
        </>
      }
      actions={
        <button type="button" className="btn-sm" onClick={props.onClose}>
          닫기
        </button>
      }
    >
      <div className="grid cols-3">
        <div>
          <h3>상태</h3>
          {!snap ? (
            <p className="state">데이터 없음</p>
          ) : (
            <dl className="kv">
              {code === 'CONV-01' && (
                <>
                  <dt>운전</dt>
                  <dd>{snap.conveyor.running ? '▶ 운전' : '■ 정지'}</dd>
                  <dt>속도</dt>
                  <dd>{fmtNum(snap.conveyor.speed_mps * 1000)} mm/s</dd>
                  <dt>추적 중 공작물</dt>
                  <dd>{snap.workpieces.length}</dd>
                </>
              )}
              {code === 'DELTA-01' && (
                <>
                  <dt>동작</dt>
                  <dd>{snap.delta.state}</dd>
                  <dt>진공</dt>
                  <dd>{snap.delta.vacuum_on ? '● 켜짐' : '○ 꺼짐'}</dd>
                  <dt>엔드이펙터</dt>
                  <dd>
                    {[snap.delta.x, snap.delta.y, snap.delta.z]
                      .map((v) => (v * 1000).toFixed(0))
                      .join(', ')}{' '}
                    mm
                  </dd>
                </>
              )}
              {code === 'UR3-01' && (
                <>
                  <dt>프로그램</dt>
                  <dd>
                    <Badge code={snap.ur.program_state} />
                  </dd>
                  <dt>안전 상태</dt>
                  <dd>
                    <Badge code={snap.ur.safety} />
                  </dd>
                  <dt>박스 파지</dt>
                  <dd>{snap.ur.holding_box ? '● 들고 있음' : '○ 없음'}</dd>
                </>
              )}
              {sensors.map((s) => (
                <SensorRow key={s.metric} s={s} />
              ))}
              {sensors.length === 0 && !['CONV-01', 'DELTA-01', 'UR3-01'].includes(code) && (
                <>
                  <dt>센서</dt>
                  <dd>없음</dd>
                </>
              )}
            </dl>
          )}
        </div>
        <div>
          <h3>알람</h3>
          {alerts.length === 0 ? (
            <p className="state">열린 알람 없음</p>
          ) : (
            <ul className="list">
              {alerts.map((a) => (
                <li key={a.id}>
                  <Badge code={a.level} /> <span className="grow">{a.message}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div>
          <h3>최근 이력</h3>
          {props.mock ? (
            <p className="state">목 모드: 이력 없음</p>
          ) : events.isError && !events.data ? (
            <p className="state state-error">⚠ 연결 끊김</p>
          ) : history.length === 0 ? (
            <p className="state">이력 없음</p>
          ) : (
            <ul className="list">
              {history.map((e, i) => (
                <li key={i} className="small">
                  <span className="muted">{fmtTime(e.ts)}</span>
                  <span className="grow">
                    [{e.type}] {e.message}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </Card>
  );
}

/** WebGL 을 쓸 수 없는 환경: 안내 문구 + 상태 수치 표 */
function NoWebglFallback({ snap, cfg }: { snap: LineSnapshot | null; cfg: LineConfig }) {
  return (
    <Card title="3D 화면을 표시할 수 없습니다">
      <p className="state state-error">
        ⚠ 이 브라우저·장치에서 WebGL 을 사용할 수 없습니다. 아래 수치 표로 상태를 확인하세요.
      </p>
      {!snap ? (
        <p className="state">데이터 없음</p>
      ) : (
        <dl className="kv" data-testid="fallback-table">
          <dt>라인 상태</dt>
          <dd>{statusMeta(snap.line.state).label}</dd>
          <dt>추적 중 공작물</dt>
          <dd>{snap.workpieces.length}</dd>
          <dt>델타</dt>
          <dd>{snap.delta.state}</dd>
          <dt>박스 내 수량</dt>
          <dd>
            {snap.box.station_count} / {cfg.BOX_CAPACITY}
          </dd>
          <dt>UR3</dt>
          <dd>{statusMeta(snap.ur.program_state).label}</dd>
          <dt>적재함</dt>
          <dd>
            {snap.crate.count} / {snap.crate.capacity} ({statusMeta(snap.crate.state).label})
          </dd>
        </dl>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------- 페이지
export default function LinePage() {
  const embed = useEmbed();
  const mock = useFlag('mock');
  const low = useFlag('quality', 'low');
  const noWebgl = useFlag('nowebgl');
  const visible = usePageVisible();

  const cfgQuery = useQuery({
    queryKey: ['line-config'],
    queryFn: () => get<unknown>('/api/line/config'),
    enabled: !mock,
    staleTime: Infinity,
  });
  const cfg = useMemo(
    () => (cfgQuery.data ? mergeLineConfig(cfgQuery.data) : DEFAULT_LINE_CONFIG),
    [cfgQuery.data],
  );
  const cameras = useQuery({
    queryKey: ['line-cameras'],
    queryFn: () => get<CameraInfo[]>('/api/line/cameras'),
    enabled: !mock,
    staleTime: 60_000,
  });
  const cameraList = cameras.data?.length ? cameras.data : DEFAULT_CAMERAS;

  const feed = useLineSnapshots(cfg, mock);
  const snap = feed.latest;
  const [selected, setSelected] = useState<string | null>(null);
  const [preset, setPreset] = useState(VIEW_PRESETS[0]!);
  const [token, setToken] = useState(0);
  const labels = useMemo(() => buildLabels(snap), [snap]);
  const webgl = useMemo(() => !noWebgl && isWebglAvailable(), [noWebgl]);

  return (
    <div className={embed ? 'line-layout embed' : 'line-layout'}>
      <div className="line-main">
        {!embed && (
          <div className="page-head" style={{ marginBottom: 0 }}>
            <h1>미니공장 라인</h1>
            {snap && <Badge code={snap.line.state} />}
            {snap && (
              <span className="muted small">
                모드: {snap.hw_mode === 'sim' ? '시뮬레이션' : '실장비'}
              </span>
            )}
          </div>
        )}
        {webgl ? (
          <div className="twin" data-testid="twin">
            <TwinScene
              cfg={cfg}
              bufferRef={feed.bufferRef}
              labels={labels}
              urSafety={snap?.ur.safety ?? 'UNKNOWN'}
              selected={selected}
              onSelect={setSelected}
              preset={preset}
              presetToken={token}
              low={low}
              active={visible}
            />
            <div className="twin-overlay top-left" role="group" aria-label="시점 프리셋">
              {VIEW_PRESETS.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  className={preset.id === p.id ? 'active' : undefined}
                  onClick={() => {
                    setPreset(p);
                    setToken((t) => t + 1);
                  }}
                >
                  {p.label}
                </button>
              ))}
            </div>
            <div className="twin-overlay top-right">
              {embed && snap && <Badge code={snap.line.state} />}
              <ConnBadge status={feed.status} lagMs={feed.lagMs} />
              <span className="chip" title="스냅샷 타임스탬프 기준 지연">
                지연 {feed.lagMs === null ? '-' : `${Math.round(feed.lagMs)} ms`}
              </span>
              {low && <span className="chip">저품질 모드</span>}
            </div>
            {!snap && (
              <div className="twin-overlay bottom-left">
                <span className="chip">데이터 없음 — 라인 상태를 기다리는 중</span>
              </div>
            )}
            <div className="pip-row">
              {cameraList.map((cam) => (
                <CameraPip
                  key={cam.id}
                  cam={cam}
                  mock={mock}
                  snap={snap}
                  cfg={cfg}
                  active={selected === cam.equipment_code}
                  onSelect={() =>
                    setSelected(selected === cam.equipment_code ? null : cam.equipment_code)
                  }
                />
              ))}
            </div>
          </div>
        ) : (
          <NoWebglFallback snap={snap} cfg={cfg} />
        )}
        {selected && (
          <DetailPanel code={selected} snap={snap} mock={mock} onClose={() => setSelected(null)} />
        )}
        {!selected && !embed && (
          <p className="muted small" style={{ margin: 0 }}>
            3D 화면은 읽기 전용입니다. 장비를 클릭하면 상세 정보가 열리고, 드래그는 시점만 바꿉니다.
          </p>
        )}
      </div>

      <aside className="side">
        {!webgl && <ConnBadge status={feed.status} lagMs={feed.lagMs} />}
        <CommandPanel snap={snap} disabled={mock} />
        {snap ? (
          <>
            <StatusPanel snap={snap} cfg={cfg} />
            <SensorPanel snap={snap} />
            <PendantPanel snap={snap} />
          </>
        ) : (
          <Card title="PLC 상태 · 카운터">
            <p className="state">
              {feed.status === 'closed' ? '⚠ 연결 끊김 — 데이터 없음' : '데이터 없음'}
            </p>
          </Card>
        )}
        {snap?.hw_mode === 'sim' && !mock && <SimPanel />}
      </aside>
    </div>
  );
}
