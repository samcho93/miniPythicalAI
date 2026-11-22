export type Tone = 'ok' | 'warn' | 'bad' | 'info' | 'idle';

export interface StatusMeta {
  label: string;
  icon: string;
  tone: Tone;
}

// 상태는 색만으로 구분하지 않도록 아이콘·텍스트를 함께 씁니다.
const STATUS: Record<string, StatusMeta> = {
  // 라인·설비
  IDLE: { label: '대기', icon: '○', tone: 'idle' },
  READY: { label: '준비', icon: '◔', tone: 'info' },
  RUNNING: { label: '운전', icon: '▶', tone: 'ok' },
  PAUSED: { label: '일시정지', icon: '⏸', tone: 'warn' },
  ERROR: { label: '이상', icon: '✖', tone: 'bad' },
  MAINTENANCE: { label: '정비', icon: '🔧', tone: 'warn' },
  // 예지보전
  NORMAL: { label: '정상', icon: '✔', tone: 'ok' },
  WARNING: { label: '주의', icon: '▲', tone: 'warn' },
  CRITICAL: { label: '위험', icon: '✖', tone: 'bad' },
  INFO: { label: '정보', icon: 'ℹ', tone: 'info' },
  // 수주·계획·출고
  OPEN: { label: '접수', icon: '○', tone: 'info' },
  IN_PRODUCTION: { label: '생산 중', icon: '▶', tone: 'ok' },
  PARTIALLY_SHIPPED: { label: '부분 출고', icon: '◑', tone: 'warn' },
  SHIPPED: { label: '출고 완료', icon: '✔', tone: 'ok' },
  DRAFT: { label: '작성', icon: '✎', tone: 'idle' },
  RELEASED: { label: '생산 지시됨', icon: '➜', tone: 'info' },
  COMPLETED: { label: '완료', icon: '✔', tone: 'ok' },
  PENDING: { label: '출고 대기', icon: '◔', tone: 'warn' },
  CONFIRMED: { label: '확정', icon: '✔', tone: 'ok' },
  // 작업오더
  WAITING: { label: '대기', icon: '○', tone: 'idle' },
  ABORTED: { label: '중단', icon: '■', tone: 'bad' },
  // 정비·알람
  IN_PROGRESS: { label: '진행 중', icon: '▶', tone: 'info' },
  CLOSED: { label: '종료', icon: '✔', tone: 'idle' },
  ACK: { label: '확인됨', icon: '👁', tone: 'info' },
  // UR
  STOPPED: { label: '정지', icon: '■', tone: 'idle' },
  PLAYING: { label: '실행 중', icon: '▶', tone: 'ok' },
  PROTECTIVE_STOP: { label: '보호정지', icon: '✖', tone: 'bad' },
  EMERGENCY_STOP: { label: '비상정지', icon: '✖', tone: 'bad' },
  UNKNOWN: { label: '알 수 없음', icon: '?', tone: 'idle' },
  // 박스·적재함
  ABSENT: { label: '없음', icon: '○', tone: 'idle' },
  ARRIVING: { label: '진입 중', icon: '➜', tone: 'info' },
  FILLING: { label: '적재 중', icon: '▶', tone: 'ok' },
  FULL: { label: '만재', icon: '■', tone: 'warn' },
  LEAVING: { label: '이송 중', icon: '➜', tone: 'info' },
  EMPTY: { label: '비어 있음', icon: '○', tone: 'idle' },
  LOADING: { label: '적재 중', icon: '▶', tone: 'ok' },
  SHIPPING: { label: '출고 중', icon: '➜', tone: 'info' },
  // 설비
  CHANGEOVER: { label: '품목 전환', icon: '⇄', tone: 'warn' },
  OFF: { label: '사용 안 함', icon: '⏻', tone: 'idle' },
  // 구매 · 계획서
  PARTIAL: { label: '부분 입고', icon: '◑', tone: 'warn' },
  RECEIVED: { label: '입고 완료', icon: '✔', tone: 'ok' },
  CANCELLED: { label: '취소', icon: '■', tone: 'idle' },
  // 생산오더 · 공정 · 검사
  CREATED: { label: '생성', icon: '✎', tone: 'idle' },
  IN_PROCESS: { label: '생산 중', icon: '▶', tone: 'ok' },
  TECO: { label: '기술적 완료', icon: '✔', tone: 'ok' },
  DONE: { label: '완료', icon: '✔', tone: 'ok' },
  ACCEPT: { label: '합격', icon: '✔', tone: 'ok' },
  REJECT: { label: '불합격', icon: '✖', tone: 'bad' },
};

export function statusMeta(code: string | null | undefined): StatusMeta {
  if (!code) return { label: '-', icon: '·', tone: 'idle' };
  return STATUS[code] ?? { label: code, icon: '·', tone: 'idle' };
}

const LABELS: Record<string, string> = {
  RAW: '원자재',
  PACKAGING: '포장재',
  FINISHED: '완제품',
  RECEIPT: '입고',
  ISSUE: '자재 출고',
  SHIPMENT: '고객 출고',
  ADJUST: '재고 조정',
  WORKPIECE: '공작물',
  BOX: '박스',
  CRATE: '적재함',
  // 센서 항목
  vib_rms: '진동 RMS',
  current: '전류',
  temp: '온도',
  belt_offset: '벨트 사행',
  belt_wear: '벨트 마모',
  motor_hotspot: '모터 핫스팟',
  vacuum: '진공압',
  pick_fail_rate: '픽 실패율',
  pad_contamination: '패드 오염',
  pressure: '에어압',
  current_max: '관절 전류(최대)',
  temp_max: '관절 온도(최대)',
  // 고장 유형
  imbalance: '불균형',
  bearing: '베어링 결함',
  belt: '벨트 이상',
  vacuum_leak: '진공 누설',
};

export const label = (code: string): string => LABELS[code] ?? code;

/** 서버 시각 파싱. 시간대 표기가 없는 값(SQLite)은 UTC 로 봅니다. */
export function parseTs(iso: string): Date {
  const hasZone = /(Z|[+-]\d{2}:?\d{2})$/.test(iso);
  return new Date(hasZone || !iso.includes('T') ? iso : `${iso}Z`);
}

export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return '-';
  const d = parseTs(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString('ko-KR', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });
}

export function fmtNum(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '-';
  return value.toLocaleString('ko-KR', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export const fmtPct = (ratio: number | null | undefined, digits = 1): string =>
  ratio === null || ratio === undefined || Number.isNaN(ratio)
    ? '-'
    : `${(ratio * 100).toFixed(digits)}%`;
