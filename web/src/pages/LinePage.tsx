import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Badge, Card, ConfirmDialog, ErrorNote, ToneBadge } from '../components/ui';
import { get, post, put } from '../lib/api';
import { fmtNum, fmtTime, label, statusMeta } from '../lib/format';
import { DEMO } from '../lib/demo';
import { useAction, useEmbed, useFlag, usePageVisible } from '../lib/hooks';
import {
  cellConfig,
  cellLayout,
  eqCode,
  equipmentName,
  MAX_CELLS,
  parseCode,
  type Role,
} from '../twin/cells';
import { DEFAULT_LINE_CONFIG, mergeLineConfig } from '../twin/config';
import {
  isWebglAvailable,
  TwinScene,
  VIEW_PRESETS,
  type EquipmentLabel,
  type SceneCell,
} from '../twin/Scene';
import type { PanelAction } from '../twin/sceneKit';
import { equipmentLevel } from '../twin/sceneState';
import { CAM_H, CAM_W, drawCameraA, drawCameraB, PDM_PURPOSE_LABEL } from '../twin/syntheticCamera';
import type { LineConfig, LineSnapshot, PdmLevel, SensorValue } from '../twin/types';
import { useFactorySnapshots, type ConnStatus } from '../twin/useLineSnapshots';

/** 라벨을 보여 줄 설비 역할(셀마다) */
const LABEL_ROLES: Role[] = ['CONV', 'DELTA', 'UR3', 'CAMA', 'CAMB', 'AIR'];

const sensorText = (s: SensorValue) =>
  `${label(s.metric)} ${fmtNum(s.value, Math.abs(s.value) < 10 ? 2 : 1)} ${s.unit}`;

function buildLabels(cells: LineSnapshot[]): Record<string, EquipmentLabel> {
  const out: Record<string, EquipmentLabel> = {};
  for (const snap of cells) {
    for (const role of LABEL_ROLES) {
      const code = eqCode(role, snap.cell_no ?? 1);
      const level: PdmLevel = equipmentLevel(snap, code);
      const sensors = snap.sensors.filter((s) => s.equipment_code === code);
      const alert = snap.pdm.alerts.find((a) => a.equipment_code === code);
      out[code] = {
        title: code,
        lines: sensors.slice(0, 3).map(sensorText),
        level,
        bubble: alert?.message,
      };
    }
  }
  return out;
}

const roleOf = (code: string): Role | null => parseCode(code)?.role ?? null;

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

function CommandPanel(props: {
  snap: LineSnapshot | null;
  disabled: boolean;
  cell: number;
  cellCount: number;
  onEstop: () => void;
}) {
  const { snap, disabled, cell } = props;
  const estopPressed = snap ? !snap.line.interlocks.estop_ok : false;
  const [pending, setPending] = useState<CommandId | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [all, setAll] = useState(false);
  const target = all ? 0 : cell;
  const send = useAction(
    (command: CommandId) =>
      post<{ accepted: boolean; command: string; cells: number[]; audit_id: number }>(
        '/api/line/commands',
        { command, confirm: true, cell: target },
      ),
    [],
    (r) =>
      setDone(`명령 접수: ${r.command} → 설비 #${r.cells.join(', #')} (감사 로그 #${r.audit_id})`),
  );
  const cmd = COMMANDS.find((c) => c.id === pending);
  const real = snap?.hw_mode === 'real';
  return (
    <Card title="상위 명령">
      {props.cellCount > 1 && (
        <div className="seg" role="radiogroup" aria-label="명령 대상" style={{ marginBottom: 8 }}>
          <button type="button" aria-pressed={!all} onClick={() => setAll(false)}>
            설비 #{cell}
          </button>
          <button type="button" aria-pressed={all} onClick={() => setAll(true)}>
            전체 설비 ({props.cellCount}대)
          </button>
        </div>
      )}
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
        <button
          type="button"
          className="btn-estop"
          disabled={disabled}
          aria-pressed={estopPressed}
          onClick={props.onEstop}
          title={`설비 #${cell} 비상정지 (시뮬레이터: 가상 입력 X0 · 실장비는 현장 버튼)`}
        >
          {estopPressed ? '⟲ 비상정지 해제' : '■ 비상정지'}
        </button>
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
        title={`${all ? '전체 설비' : `설비 #${cell}`}에 ${cmd?.label ?? ''} 명령을 보낼까요?`}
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
            {equipmentName(code)} <Badge code={equipmentLevel(snap, code)} />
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

// ---------------------------------------------------------------- 카메라 PiP
interface CameraInfo {
  id: string;
  name: string;
  equipment_code: string;
  stream_url: string;
  snapshot_url: string;
}
function defaultCameras(cell: number): CameraInfo[] {
  return (['a', 'b'] as const).map((id) => ({
    id,
    name: `${id === 'a' ? '카메라 A · 검출' : '카메라 B · 예지보전'} #${cell}`,
    equipment_code: eqCode(id === 'a' ? 'CAMA' : 'CAMB', cell),
    stream_url: `/api/line/cameras/${id}/stream?cell=${cell}`,
    snapshot_url: `/api/line/cameras/${id}/snapshot?cell=${cell}`,
  }));
}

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

/** 서버 카메라 영상: 스냅샷(JPEG)을 짧은 요청으로 주기적으로 받습니다.
 * 끝나지 않는 MJPEG 스트림은 브라우저의 서버당 연결(6개)을 붙잡아, 라인 · 현장 화면을 여러 탭에 열면
 * 다른 화면(ERP · MES)의 요청과 명령이 멈추던 문제가 있어 쓰지 않습니다. 탭이 안 보이면 멈춥니다. */
function SnapshotFeed(props: { url: string; alt: string; periodMs?: number }) {
  const visible = usePageVisible();
  const [src, setSrc] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!visible) return;
    let stop = false;
    let timer = 0;
    let current: string | null = null;
    const tick = async () => {
      try {
        const r = await fetch(props.url, { cache: 'no-store' });
        if (!r.ok) throw new Error(String(r.status));
        const next = URL.createObjectURL(await r.blob());
        if (stop) return URL.revokeObjectURL(next);
        setSrc(next);
        setFailed(false);
        if (current) URL.revokeObjectURL(current);
        current = next;
      } catch {
        if (!stop) setFailed(true);
      }
      if (!stop) timer = window.setTimeout(() => void tick(), props.periodMs ?? 500);
    };
    void tick();
    return () => {
      stop = true;
      window.clearTimeout(timer);
      if (current) URL.revokeObjectURL(current);
    };
  }, [props.url, props.periodMs, visible]);
  if (failed && !src) return <span className="pip-empty">영상 연결 끊김</span>;
  if (!src) return <span className="pip-empty">영상 대기 중</span>;
  return <img src={src} alt={props.alt} />;
}

/** 카메라가 무엇을 보는지: 설비 · 위치 · 용도 */
function cameraCaption(id: string, cfg: LineConfig): string {
  if (id === 'a') return '공급 컨베이어 위(위에서 본 모습) · 공작물 위치 · 각도 검출';
  const purposes = (cfg.camera_b.purposes ?? ['belt_tracking', 'pad_inspection']).map(
    (p) => PDM_PURPOSE_LABEL[p] ?? p,
  );
  return `예지보전 · ${purposes.join(' · ')} (왼쪽부터)`;
}

function CameraPip(props: {
  cam: CameraInfo;
  cell: number;
  mock: boolean;
  snap: LineSnapshot | null;
  cfg: LineConfig;
  active: boolean;
  onSelect: () => void;
}) {
  const label = props.cam.id === 'a' ? '카메라 A · 공작물 검출' : '카메라 B · 예지보전';
  return (
    <button
      type="button"
      className={props.active ? 'pip active' : 'pip'}
      onClick={props.onSelect}
      title="3D 장면에서 이 카메라 위치를 강조합니다"
    >
      <span className="pip-title">
        <span>
          <strong>설비 #{props.cell}</strong> {label}
        </span>
        <span>{props.active ? '◉ 3D 위치' : props.cam.equipment_code}</span>
      </span>
      {props.mock ? (
        <SyntheticCamera
          id={props.cam.id}
          snap={props.snap}
          cfg={props.cfg}
          name={props.cam.name}
        />
      ) : (
        <SnapshotFeed url={props.cam.snapshot_url} alt={`설비 #${props.cell} ${label} 영상`} />
      )}
      <span className="pip-caption">{cameraCaption(props.cam.id, props.cfg)}</span>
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
  const cellNo = parseCode(code)?.cell ?? 1;
  const role = roleOf(code);
  const events = useQuery({
    queryKey: ['line-events', cellNo],
    queryFn: () => get<LineEvent[]>(`/api/line/events?limit=50&cell=${cellNo}`),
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
          {equipmentName(code)} <span className="muted small">{code}</span>{' '}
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
              {role === 'CONV' && (
                <>
                  <dt>운전</dt>
                  <dd>{snap.conveyor.running ? '▶ 운전' : '■ 정지'}</dd>
                  <dt>속도</dt>
                  <dd>{fmtNum(snap.conveyor.speed_mps * 1000)} mm/s</dd>
                  <dt>추적 중 공작물</dt>
                  <dd>{snap.workpieces.length}</dd>
                </>
              )}
              {role === 'DELTA' && (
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
              {role === 'UR3' && (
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
              {sensors.length === 0 && !['CONV', 'DELTA', 'UR3'].includes(role ?? '') && (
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

// ---------------------------------------------------------------- 설비 선택 · 대수
function CellBar(props: {
  cells: LineSnapshot[];
  focus: number;
  onFocus: (n: number) => void;
  count: number;
  mock: boolean;
  onMockCount: (n: number) => void;
}) {
  const qc = useQueryClient();
  const [want, setWant] = useState<number | null>(null);
  const change = useAction(
    (count: number) => put('/api/line/cells', { count, confirm: true }),
    ['line-cells'],
    () => void qc.invalidateQueries({ queryKey: ['line-cameras'] }),
  );
  return (
    <div className="cell-bar" role="group" aria-label="설비 선택">
      <div className="cell-tabs" role="tablist">
        {props.cells.map((c) => {
          const no = c.cell_no ?? 1;
          const st = statusMeta(c.line.state);
          return (
            <button
              key={no}
              type="button"
              role="tab"
              aria-selected={no === props.focus}
              className={no === props.focus ? 'cell-tab active' : 'cell-tab'}
              onClick={() => props.onFocus(no)}
              title={c.product ? `${c.product.item_code} 생산 중` : '생산 품목 없음'}
            >
              <i
                className="swatch"
                style={{ background: c.product?.hex ?? 'transparent' }}
                aria-hidden="true"
              />
              <span>설비 #{no}</span>
              <span className={`badge tone-${st.tone}`}>
                {st.icon} {st.label}
              </span>
              {c.product && <span className="muted small">{c.product.color_name}</span>}
            </button>
          );
        })}
      </div>
      <div className="cell-count">
        <span className="muted small">설비 대수</span>
        <div className="seg" role="radiogroup" aria-label="설비 대수">
          {Array.from({ length: MAX_CELLS }, (_, i) => i + 1).map((n) => (
            <button
              key={n}
              type="button"
              aria-pressed={n === props.count}
              disabled={change.pending}
              onClick={() => (props.mock ? props.onMockCount(n) : setWant(n))}
            >
              {n}대
            </button>
          ))}
        </div>
      </div>
      <ErrorNote message={change.error} />
      <ConfirmDialog
        open={want !== null}
        title={`사용할 설비를 ${want ?? ''}대로 바꿀까요?`}
        confirmLabel="변경"
        onCancel={() => setWant(null)}
        onConfirm={() => {
          if (want) change.run(want);
          setWant(null);
        }}
      >
        <p>
          설비 수에 맞춰 3D 화면이 자동으로 다시 배치되고, MES 작업지시는 사용 중인 설비에만
          배정됩니다.
        </p>
        {want !== null && want < props.count && (
          <p className="state-error">
            ⚠ 줄일 설비(#{want + 1} 이후)가 운전 중이면 변경되지 않습니다. 먼저 정지하세요.
          </p>
        )}
      </ConfirmDialog>
    </div>
  );
}

// ---------------------------------------------------------------- 3D 조작반
const PANEL_TEXT: Record<Exclude<PanelAction, 'estop'>, { label: string; text: string }> = {
  start: { label: '기동', text: '조작반 기동 버튼: 라인 자동운전을 시작합니다.' },
  stop: { label: '정지', text: '조작반 정지 버튼: 라인 자동운전을 정지합니다.' },
  reset: { label: '리셋', text: '조작반 리셋 버튼: 이상 상태를 리셋합니다.' },
};

/** 3D 조작반 버튼 클릭 → 확인 → 상위 명령(감사 로그). 비상정지는 시뮬레이터 가상 입력만. */
function PanelDialog(props: {
  req: { cell: number; action: PanelAction } | null;
  snap: LineSnapshot | null;
  mock: boolean;
  onClose: () => void;
}) {
  const { req, snap } = props;
  const [done, setDone] = useState<string | null>(null);
  const cmd = useAction(
    (a: { command: string; cell: number }) =>
      post<{ command: string; cells: number[]; audit_id: number }>('/api/line/commands', {
        command: a.command,
        confirm: true,
        cell: a.cell,
      }),
    [],
    (r) =>
      setDone(`설비 #${r.cells.join(', #')} ${r.command} 명령 접수 (감사 로그 #${r.audit_id})`),
  );
  const io = useAction(
    (a: { value: boolean; cell: number }) =>
      post('/sim/io', { signal: 'estop', value: a.value, cell: a.cell }),
    ['sim-io'],
    () => setDone('비상정지 입력을 바꿨습니다(시뮬레이터 · 감사 로그).'),
  );
  if (!req) {
    return done || cmd.error || io.error ? (
      <div className="twin-toast" role="status">
        {done && !cmd.error && !io.error ? `✔ ${done}` : null}
        <ErrorNote message={cmd.error ?? io.error} />
        <button
          type="button"
          className="btn-sm"
          onClick={() => {
            setDone(null);
            cmd.reset();
            io.reset();
          }}
        >
          닫기
        </button>
      </div>
    ) : null;
  }
  const real = snap?.hw_mode === 'real';
  const close = props.onClose;
  if (props.mock) {
    return (
      <ConfirmDialog open title="조작반" confirmLabel="확인" onCancel={close} onConfirm={close}>
        <p>목(mock) 모드에서는 명령을 보내지 않습니다.</p>
      </ConfirmDialog>
    );
  }
  if (req.action === 'estop') {
    const pressed = snap ? !snap.line.interlocks.estop_ok : false;
    if (real) {
      return (
        <ConfirmDialog
          open
          danger
          title={`설비 #${req.cell} 비상정지`}
          confirmLabel="정지 명령 전송"
          onCancel={close}
          onConfirm={() => {
            cmd.run({ command: 'stop', cell: req.cell });
            close();
          }}
        >
          <p>
            실제 장비의 비상정지는 현장 버튼(하드와이어 안전 회로)으로만 누르고 해제합니다. 웹은
            안전 회로를 대신하거나 해제할 수 없습니다.
          </p>
          <p>
            대신 소프트웨어 정지 명령을 보낼 수 있습니다. 위급하면 현장 비상정지 버튼을 누르세요.
          </p>
        </ConfirmDialog>
      );
    }
    return (
      <ConfirmDialog
        open
        danger={!pressed}
        title={`설비 #${req.cell} 비상정지 ${pressed ? '해제' : '누름'} (시뮬레이터)`}
        confirmLabel={pressed ? '당겨서 해제' : '비상정지'}
        onCancel={close}
        onConfirm={() => {
          io.run({ value: pressed, cell: req.cell });
          close();
        }}
      >
        <p>
          {pressed
            ? '눌린 비상정지 버튼을 당겨서 복귀합니다. 라인은 이상(ERROR) 상태로 남으며, 원인을 확인한 뒤 리셋 · 기동해야 합니다.'
            : '시뮬레이터의 비상정지 입력(X0)을 끊습니다. PLC 로직이 라인 · 로봇을 즉시 정지합니다.'}
        </p>
      </ConfirmDialog>
    );
  }
  const t = PANEL_TEXT[req.action];
  return (
    <ConfirmDialog
      open
      danger={req.action === 'stop'}
      title={`설비 #${req.cell} 조작반: ${t.label} 명령을 보낼까요?`}
      confirmLabel={`${t.label} 전송`}
      onCancel={close}
      onConfirm={() => {
        cmd.run({ command: req.action, cell: req.cell });
        close();
      }}
    >
      <p>{t.text}</p>
      {real && (
        <p className="state-error">
          ⚠ 실제 장비 모드입니다. 장비 주변에 사람이 없는지 확인한 뒤 전송하세요.
        </p>
      )}
    </ConfirmDialog>
  );
}

// ---------------------------------------------------------------- 페이지
export default function LinePage() {
  const embed = useEmbed();
  const mock = useFlag('mock');
  const low = useFlag('quality', 'low');
  const noWebgl = useFlag('nowebgl');
  const visible = usePageVisible();
  const frozen = useFlag('freeze');
  const cadMode = useFlag('cad');
  const [mockCells, setMockCells] = useState(() => {
    if (cadMode) return 1;
    const n = Number(new URLSearchParams(window.location.search).get('cells'));
    return n >= 1 && n <= 4 ? Math.round(n) : 2; // ?cells=1~4 (목 모드 설비 대수)
  });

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

  const feed = useFactorySnapshots(cfg, mock, mockCells, frozen);
  const factory = feed.latest;
  const cellSnaps = useMemo(() => factory?.cells ?? [], [factory]);
  const count = factory?.cell_count ?? (mock ? mockCells : 1);
  const [focus, setFocus] = useState(1);
  const focusNo = cellSnaps.some((c) => (c.cell_no ?? 1) === focus) ? focus : 1;
  const snap = cellSnaps.find((c) => (c.cell_no ?? 1) === focusNo) ?? null;
  const [panel, setPanel] = useState<{ cell: number; action: PanelAction } | null>(null);
  const onPanel = useCallback((cell: number, action: PanelAction) => {
    setPanel({ cell, action });
  }, []);

  // 설비 수 → 자동 배치(설비 번호 순)
  const cellNos = useMemo(
    () =>
      cellSnaps.length
        ? cellSnaps.map((c) => c.cell_no ?? 1).sort((a, b) => a - b)
        : Array.from({ length: count }, (_, i) => i + 1),
    [cellSnaps, count],
  );
  const cellKey = cellNos.join(',');
  const urSafety = cellSnaps.map((c) => c.ur.safety).join(',');
  const sceneCells: SceneCell[] = useMemo(() => {
    const places = cellLayout(cellNos.length, cfg);
    return cellNos.map((no, i) => ({
      no,
      cfg: cellConfig(cfg, no),
      place: places[i]!,
      urSafety: cellSnaps.find((c) => c.cell_no === no)?.ur.safety ?? 'UNKNOWN',
    }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cellKey, cfg, urSafety]);
  const focusCfg = useMemo(() => cellConfig(cfg, focusNo), [cfg, focusNo]);

  const cameras = useQuery({
    queryKey: ['line-cameras', focusNo],
    queryFn: () => get<CameraInfo[]>(`/api/line/cameras?cell=${focusNo}`),
    enabled: !mock,
    staleTime: 60_000,
  });
  const cameraList = cameras.data?.length ? cameras.data : defaultCameras(focusNo);

  const [selected, setSelected] = useState<string | null>(null);
  const [preset, setPreset] = useState(VIEW_PRESETS[cellNos.length > 1 ? 0 : 1]!);
  const [token, setToken] = useState(0);
  const labels = useMemo(() => buildLabels(cellSnaps), [cellSnaps]);
  const webgl = useMemo(() => !noWebgl && isWebglAvailable(), [noWebgl]);
  const focusOn = (n: number) => {
    setFocus(n);
    setSelected(null);
    if (preset.scope !== 'factory') setToken((t) => t + 1);
  };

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
        <CellBar
          cells={cellSnaps}
          focus={focusNo}
          onFocus={focusOn}
          count={count}
          mock={mock}
          onMockCount={setMockCells}
        />
        {webgl ? (
          <div className="twin" data-testid="twin">
            <TwinScene
              cfg={cfg}
              cells={sceneCells}
              focus={focusNo}
              buffersRef={feed.buffersRef}
              labels={labels}
              selected={selected}
              onSelect={(code) => {
                setSelected(code);
                const c = code ? parseCode(code)?.cell : undefined;
                if (c && c !== focusNo) setFocus(c);
              }}
              preset={preset}
              presetToken={token}
              low={low}
              active={visible}
              cameraMode={mock || DEMO ? 'synthetic' : 'stream'}
              onPanel={onPanel}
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
                  {p.scope === 'factory' ? p.label : `${p.label} #${focusNo}`}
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
                <span className="chip">데이터 없음 — 설비 상태를 기다리는 중</span>
              </div>
            )}
            <div className="pip-row">
              {cameraList.map((cam) => (
                <CameraPip
                  key={`${focusNo}-${cam.id}`}
                  cam={cam}
                  cell={focusNo}
                  mock={mock}
                  snap={snap}
                  cfg={focusCfg}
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
          <DetailPanel
            code={selected}
            snap={cellSnaps.find((c) => c.cell_no === parseCode(selected)?.cell) ?? snap}
            mock={mock}
            onClose={() => setSelected(null)}
          />
        )}
        {!selected && !embed && (
          <p className="muted small" style={{ margin: 0 }}>
            3D 화면은 읽기 전용입니다. 장비를 클릭하면 상세 정보가 열리고, 드래그는 시점만 바꿉니다.
          </p>
        )}
      </div>

      <aside className="side">
        {!webgl && <ConnBadge status={feed.status} lagMs={feed.lagMs} />}
        <CommandPanel
          snap={snap}
          disabled={mock}
          cell={focusNo}
          cellCount={cellNos.length}
          onEstop={() => setPanel({ cell: focusNo, action: 'estop' })}
        />
        <PanelDialog
          req={panel}
          snap={panel ? (cellSnaps.find((c) => c.cell_no === panel.cell) ?? null) : null}
          mock={mock}
          onClose={() => setPanel(null)}
        />
        {snap ? (
          <>
            <ProductPanel snap={snap} />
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
        {snap?.hw_mode === 'sim' && !mock && (
          <p className="small muted">
            가상 고장 · 가상 하드웨어 스위치는 <Link to="/fault-sim">가상 고장 시뮬레이터</Link>{' '}
            메뉴에서 설비별로 지정합니다.
          </p>
        )}
      </aside>
    </div>
  );
}

/** 지금 생산 중인 품목(색) · 작업지시 */
function ProductPanel({ snap }: { snap: LineSnapshot }) {
  const p = snap.product;
  return (
    <Card title={`생산 · 설비 #${snap.cell_no ?? 1}`}>
      <dl className="kv">
        <dt>품목</dt>
        <dd>
          {p ? (
            <>
              <i className="swatch" style={{ background: p.hex }} aria-hidden="true" />{' '}
              {p.item_code} ({p.color_name})
            </>
          ) : (
            '배정된 품목 없음'
          )}
        </dd>
        <dt>작업지시</dt>
        <dd>{snap.work_order_no ?? '없음(대기)'}</dd>
      </dl>
    </Card>
  );
}
